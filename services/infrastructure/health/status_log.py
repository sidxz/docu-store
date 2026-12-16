"""Warnings and errors for the Status page (``STATUS_LOG_ENABLED``).

Every process attaches a ``StatusLogHandler``. Repeats of one problem become one
MongoDB document with a count, so an admin without access to the container logs
can see what went wrong. The console and file logs are unaffected.
"""

from __future__ import annotations

import hashlib
import logging
import re
import socket
import sys
import threading
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, quote_plus

import structlog

from application.dtos.health_dtos import LogProblem

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import TracebackType

    from motor.motor_asyncio import AsyncIOMotorClient

    from infrastructure.config import Settings

logger = structlog.get_logger()

_COLLECTION = "status_log"
_TTL_SECONDS = 7 * 24 * 60 * 60
_FLUSH_SECONDS = 5.0
_MONGO_TIMEOUT_MS = 3000
_MAX_PROBLEMS = 100  # rows on the Status page
_MAX_GROUPS = 500  # per process; past this, new errors group by event name alone
_MAX_SUMMARY = 300
_MAX_DETAILS = 4000
_MIN_SECRET = 8  # shorter values would blank out ordinary words

# temporalio appends its context to the message: "Completing activity as failed ({...})".
_TEMPORAL_SUFFIX = re.compile(r" \((\{.*\})\)$", re.DOTALL)
# Ids, addresses and counts differ between repeats of one problem.
_VARIABLE = re.compile(r"[0-9a-f]{8}-[0-9a-f-]{27}|0x[0-9a-f]+|[0-9a-f]{16,}|\d+", re.IGNORECASE)
# What people searched for: in the container logs, but not for other workspaces' admins.
_USER_TEXT_FIELDS = ("query", "query_text", "query_smiles")
_SECRET_FIELD = re.compile(r"(key|secret|password|token)$", re.IGNORECASE)
_CREDENTIALS = re.compile(
    r"(?<=://)[^/\s@]+(?=@)"  # user:password@ in a URL
    r"|(?<=bearer )[\w.~+/=-]+"
    r"|(?<=[?&]sig=)[^&\s'\"]+"  # Azure SAS signature
    r"|\beyJ[\w-]+\.[\w-]+\.[\w-]*"  # JWT
    r"|\bsk-[\w-]{8,}",
    re.IGNORECASE,
)


def configured_secrets(settings: Settings) -> list[str]:
    """Secret values this process was given, longest first so none is half-masked."""
    values = [v for k, v in settings.model_dump().items() if _SECRET_FIELD.search(k)]
    values += settings.blob_storage_options.values()
    found = {v for v in values if isinstance(v, str) and len(v) >= _MIN_SECRET}
    return sorted(found, key=len, reverse=True)


class StatusLogHandler(logging.Handler):
    """Groups WARNING+ records in memory; a daemon thread writes the groups.

    Logging never waits for MongoDB, and a failed write is kept for the next one.
    """

    def __init__(
        self, *, service: str, write: Callable[[dict[str, dict]], None], secrets: list[str]
    ) -> None:
        super().__init__(logging.WARNING)
        self._service = service
        self._write = write
        self._secrets = secrets
        self._host = socket.gethostname()
        self._pending: dict[str, dict[str, Any]] = {}
        self._known: set[str] = set()
        self._failing = False

    def emit(self, record: logging.LogRecord) -> None:
        if record.name.startswith("pymongo"):  # our own writer
            return
        try:
            self._add(record)
        except Exception:
            self.handleError(record)

    def _add(self, record: logging.LogRecord) -> None:
        event, summary, details = _describe(record, self._mask)
        level = "error" if record.levelno >= logging.ERROR else "warning"
        now = datetime.now(tz=UTC)

        parts = [self._service, level, event, summary[:_MAX_SUMMARY]]
        key = _group_id(parts)
        if key not in self._known and len(self._known) >= _MAX_GROUPS:
            key = _group_id(parts[:3])
        else:
            self._known.add(key)

        group = self._pending.setdefault(key, {"count": 0, "first_seen": now})
        group["count"] += 1
        group["latest"] = {
            "level": level,
            "service": self._service,
            "host": self._host,
            "event": event[:_MAX_SUMMARY],
            "summary": summary[:_MAX_SUMMARY],
            # The end of a traceback names the error.
            "details": details[-_MAX_DETAILS:],
            "last_seen": now,
        }

    def _mask(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, "***")
        text = _CREDENTIALS.sub("***", text)
        # A lone surrogate (badly decoded file text) cannot be stored and would fail the batch.
        return text.encode("utf-8", "replace").decode()

    def flush(self) -> None:
        """Write what is pending. ``logging.shutdown`` also calls this at exit."""
        with self.lock:
            batch, self._pending = self._pending, {}
        if not batch:
            return
        try:
            self._write(batch)
        except Exception as e:
            with self.lock:
                for key, old in batch.items():
                    new = self._pending.setdefault(key, old)
                    if new is not old:
                        new["count"] += old["count"]
                        new["first_seen"] = old["first_seen"]
            if not self._failing:  # once per outage
                self._failing = True
                logger.warning("status_log_write_failed", error=type(e).__name__)
        else:
            self._failing = False

    def start(self) -> None:
        """Flush every few seconds, and at once when the process dies of an exception."""
        stop = threading.Event()

        def loop() -> None:
            while not stop.wait(_FLUSH_SECONDS):
                self.flush()

        threading.Thread(target=loop, name="status-log", daemon=True).start()

        previous = sys.excepthook

        def on_crash(
            kind: type[BaseException], exc: BaseException, tb: TracebackType | None
        ) -> None:
            if issubclass(kind, Exception):
                logging.getLogger("process").critical("process_crashed", exc_info=(kind, exc, tb))
                self.flush()
            previous(kind, exc, tb)

        sys.excepthook = on_crash


def _group_id(parts: list[str]) -> str:
    return hashlib.sha256(_VARIABLE.sub("#", "\0".join(parts)).encode()).hexdigest()


def _describe(
    record: logging.LogRecord, mask: Callable[[str], str]
) -> tuple[str, str, str]:
    """``(event, one-line summary, full details)`` of a structlog or stdlib record, masked."""
    searched: list[str] = []
    if isinstance(record.msg, dict):  # structlog, see ProcessorFormatter.wrap_for_formatter
        fields = dict(record.msg)
        event = str(fields.pop("event", ""))
        trace = str(fields.pop("exception", "") or "")
        for noise in ("level", "timestamp"):
            fields.pop(noise, None)
        searched = [str(fields.pop(k)) for k in _USER_TEXT_FIELDS if fields.get(k)]
        # Masking one or two letters would garble the whole message.
        # Also as masking leaves it: "SK-MEL-28-derived line" looks like a key.
        searched = [v for s in searched for v in (s, mask(s)) if len(v.strip("* ")) > 2]
    else:
        event, fields, trace = record.getMessage(), {}, ""
        if context := _TEMPORAL_SUFFIX.search(event):
            event = event[: context.start()]
            fields = getattr(record, "temporal_activity", None) or {"context": context[1]}
        if record.exc_info and record.exc_info[0] is not None:
            trace = logging.Formatter().formatException(record.exc_info)

    def clean(text: str) -> str:
        # Credentials first: removing a search for "sk-" would leave the rest of a key.
        # An error can repeat the search, e.g. inside the URL that failed.
        return _without(searched, mask(text))

    event, trace = clean(event), clean(trace)
    fields = {k: clean(str(v)) for k, v in fields.items()}

    error = str(fields.get("error") or "") or (trace.strip().splitlines() or [""])[-1]
    others = " ".join(f"{k}={v}" for k, v in fields.items() if k != "error")
    # One problem per activity type, not one for every failed activity.
    activity = fields.get("activity_type")
    summary = (f"{activity}: {error}" if activity else error) or others
    details = "\n".join(
        [f"{k}: {v}" for k, v in fields.items()] + ([trace] if trace else []),
    )
    return event, summary, details


def _without(searched: list[str], text: str) -> str:
    for value in searched:
        for form in (value, repr(value)[1:-1], quote(value), quote(value, safe=""), quote_plus(value)):
            text = text.replace(form, "[search text]")
    return text


def mongo_writer(uri: str, db_name: str) -> Callable[[dict[str, dict]], None]:
    """Sync writer, because the read-model worker has no event loop."""
    collection = None

    def write(batch: dict[str, dict]) -> None:
        nonlocal collection
        import pymongo

        if collection is None:
            # timeoutMS bounds every operation: flush also runs while the process exits.
            client = pymongo.MongoClient(
                uri, serverSelectionTimeoutMS=_MONGO_TIMEOUT_MS, timeoutMS=_MONGO_TIMEOUT_MS
            )
            target = client[db_name][_COLLECTION]
            target.create_index("last_seen", expireAfterSeconds=_TTL_SECONDS)
            collection = target
        collection.bulk_write(
            [
                pymongo.UpdateOne(
                    {"_id": key},
                    {
                        "$inc": {"count": group["count"]},
                        "$set": group["latest"],
                        "$setOnInsert": {"first_seen": group["first_seen"]},
                    },
                    upsert=True,
                )
                for key, group in batch.items()
            ],
            ordered=False,
        )

    return write


async def recent_problems(client: AsyncIOMotorClient, db_name: str) -> list[LogProblem]:
    """The latest problems of every process, newest first."""
    cursor = client[db_name][_COLLECTION].find().sort("last_seen", -1).limit(_MAX_PROBLEMS)
    return [
        LogProblem(
            id=doc["_id"],
            level=doc["level"],
            service=doc["service"],
            host=doc["host"],
            event=doc["event"],
            summary=doc["summary"],
            details=doc["details"],
            count=doc["count"],
            first_seen=_iso(doc["first_seen"]),
            last_seen=_iso(doc["last_seen"]),
        )
        async for doc in cursor
    ]


def _iso(value: datetime) -> str:
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()
