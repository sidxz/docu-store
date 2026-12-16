"""Warnings and errors reach the Status page grouped, masked, and without blocking logging."""

from __future__ import annotations

import logging
import sys

import pytest
import structlog

from infrastructure.config import Settings
from infrastructure.health.status_log import (
    _MAX_GROUPS,
    StatusLogHandler,
    configured_secrets,
)


class Sink:
    def __init__(self) -> None:
        self.batches: list[dict] = []
        self.down = False

    def __call__(self, batch: dict) -> None:
        if self.down:
            raise ConnectionError
        self.batches.append(batch)


@pytest.fixture
def sink() -> Sink:
    return Sink()


@pytest.fixture
def handler(sink: Sink) -> StatusLogHandler:
    return StatusLogHandler(service="LLM", write=sink, secrets=["hunter2-hunter2"])


@pytest.fixture
def log(handler: StatusLogHandler):
    logger = logging.Logger("test", logging.DEBUG)
    logger.addHandler(handler)
    return logger


def _structlog(logger: logging.Logger):
    """The processor chain ``setup_logging`` installs."""
    return structlog.wrap_logger(
        logger,
        processors=[
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.format_exc_info,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
    )


def test_repeats_are_counted_and_info_is_ignored(log, handler, sink) -> None:
    slog = _structlog(log)
    slog.info("fine")
    for _ in range(3):
        slog.warning("structflo_ner_llm_provider_unsupported", provider="anthropic")
    handler.flush()
    (group,) = sink.batches[0].values()
    assert group["count"] == 3
    assert group["latest"]["level"] == "warning"
    assert group["latest"]["event"] == "structflo_ner_llm_provider_unsupported"
    assert group["latest"]["summary"] == "provider=anthropic"


def test_ids_do_not_split_a_problem_but_the_error_does(log, handler, sink) -> None:
    slog = _structlog(log)
    page = "0f8fad5b-d9cd-469f-a165-7086772895{}"
    for n in (10, 11):
        slog.error("extract_failed", error=f"page {page.format(n)} timed out after {n}s")
    slog.error("extract_failed", error="no such model")
    handler.flush()
    assert sorted(g["count"] for g in sink.batches[0].values()) == [1, 2]


def test_exception_keeps_its_traceback_and_names_the_error(log, handler, sink) -> None:
    try:
        raise ValueError("bad page")
    except ValueError:
        _structlog(log).exception("extract_failed")
    handler.flush()
    (group,) = sink.batches[0].values()
    assert group["latest"]["level"] == "error"
    assert group["latest"]["summary"] == "ValueError: bad page"
    assert "Traceback" in group["latest"]["details"]


def test_temporal_failures_group_by_activity_not_by_attempt(log, handler, sink) -> None:
    for attempt in (1, 2):
        info = {"activity_id": f"a{attempt}", "activity_type": "extract_entities"}
        log.warning(
            f"Completing activity as failed ({info})",  # noqa: G004 — temporalio's own format
            extra={"temporal_activity": info},
        )
    handler.flush()
    (group,) = sink.batches[0].values()
    assert group["count"] == 2
    assert group["latest"]["event"] == "Completing activity as failed"
    assert group["latest"]["summary"].startswith("extract_entities: ")


def test_credentials_are_masked(log, handler, sink) -> None:
    log.error(
        "hunter2-hunter2 mongodb://admin:p4ss@db:27017 Authorization: Bearer abc.def-1 "
        "https://x.blob.core.windows.net/c?sv=1&sig=AbC%2F1 sk-proj-1234567890",
    )
    handler.flush()
    text = str(sink.batches)
    for secret in ("hunter2", "p4ss", "abc.def-1", "AbC%2F1", "sk-proj"):
        assert secret not in text
    assert "@db:27017" in text


def test_search_text_is_left_out(log, handler, sink) -> None:
    """Also where the error repeats it: plain, or encoded in the URL that failed."""
    slog = _structlog(log)
    try:
        raise ValueError("GET https://x/search?q=my+secret%2Fgene: 500 for 'my secret/gene'")
    except ValueError as e:
        slog.exception("search_failed", query="my secret/gene", error=str(e))
    slog.error("search_failed", query_text="my secret/gene", url="/s?q=my%20secret/gene")
    handler.flush()
    assert "secret" not in str(sink.batches)
    assert "ValueError" in str(sink.batches)


def test_a_search_cannot_uncover_part_of_a_key(log, handler, sink) -> None:
    for search in ("sk-", "hunter2"):
        _structlog(log).error(
            "search_failed", query=search, error="bad key sk-proj-1234567890 hunter2-hunter2"
        )
    handler.flush()
    assert "1234567890" not in str(sink.batches)
    assert "-hunter2" not in str(sink.batches)


def test_a_search_that_looks_like_a_key_is_left_out(log, handler, sink) -> None:
    for search in ("SK-MEL-28-derived xenograft", "bearer of resistance gene"):
        _structlog(log).error("search_failed", query=search, error=f"rejected: {search}")
    handler.flush()
    for word in ("xenograft", "resistance"):
        assert word not in str(sink.batches)


def test_undecodable_text_can_be_stored(log, handler, sink) -> None:
    import bson

    _structlog(log).error("parse_failed", error="HTTP 500", text="bad \ud800")
    handler.flush()
    (group,) = sink.batches[0].values()
    bson.encode(group["latest"])


def test_every_database_call_has_a_time_limit(monkeypatch) -> None:
    """The handler also flushes while a process exits: a stuck write would keep it alive."""
    import pymongo

    from infrastructure.health.status_log import mongo_writer

    options: dict = {}

    def client(_uri, **kwargs):
        options.update(kwargs)
        raise ConnectionError

    monkeypatch.setattr(pymongo, "MongoClient", client)
    with pytest.raises(ConnectionError):
        mongo_writer("mongodb://db", "x")({})
    assert 0 < options["timeoutMS"] <= 5000


def test_configured_secrets_come_from_settings() -> None:
    settings = Settings(
        _env_file=None,
        LLM_API_KEY="llm-key-value",
        blob_storage_options={"account_key": "blob-key-value"},
    )
    assert {"llm-key-value", "blob-key-value"} <= set(configured_secrets(settings))


def test_failed_write_is_kept_for_the_next_one(log, handler, sink) -> None:
    sink.down = True
    log.warning("slow")
    handler.flush()
    log.warning("slow")
    sink.down = False
    handler.flush()
    (group,) = sink.batches[0].values()
    assert group["count"] == 2


def test_endless_distinct_errors_collapse(log, handler, sink) -> None:
    slog = _structlog(log)
    words = [f"{a}{b}" for a in "abcdefghijklmnopqrstuvwxyz" for b in "abcdefghijklmnopqrstuvwxyz"]
    for word in words:
        slog.error("parse_failed", error=f"unexpected {word}")
    handler.flush()
    assert len(sink.batches[0]) == _MAX_GROUPS + 1
    assert sum(g["count"] for g in sink.batches[0].values()) == len(words)


def test_crash_is_written_before_the_process_ends(handler, sink, monkeypatch) -> None:
    monkeypatch.setattr(sys, "excepthook", lambda *_: None)
    logging.getLogger().addHandler(handler)
    try:
        handler.start()
        error = RuntimeError("no Temporal")
        sys.excepthook(RuntimeError, error, None)
    finally:
        logging.getLogger().removeHandler(handler)
    (group,) = sink.batches[0].values()
    assert group["latest"]["summary"] == "RuntimeError: no Temporal"


_DEV = {"APP_ENV": "development"}


@pytest.mark.parametrize(
    ("env", "enabled"),
    [
        (_DEV, True),
        ({**_DEV, "STATUS_LOG_ENABLED": False}, False),
        ({**_DEV, "STATUS_LOG_ENABLED": True, "APP_SELF_SERVE_ENABLED": True}, False),
        ({**_DEV, "STATUS_LOG_ENABLED": True, "USER_LLM_KEYS_ENABLED": True}, False),
        # Asking for it does not help outside development.
        ({"APP_ENV": "production", "STATUS_LOG_ENABLED": True}, False),
        ({"APP_ENV": "staging", "STATUS_LOG_ENABLED": True}, False),
        # app_env reads "development" here too, but nobody said so.
        ({"STATUS_LOG_ENABLED": True}, False),
    ],
)
def test_only_on_in_a_declared_development_environment(
    env: dict, enabled: bool, monkeypatch
) -> None:
    from cryptography.fernet import Fernet

    for name in ("APP_ENV", "STATUS_LOG_ENABLED", "APP_SELF_SERVE_ENABLED", "USER_LLM_KEYS_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    # As a deployment sets them: through the environment.
    for name, value in env.items():
        monkeypatch.setenv(name, str(value))
    settings = Settings(_env_file=None, USER_LLM_KEYS_SECRET=Fernet.generate_key().decode())
    assert settings.status_log_enabled is enabled
