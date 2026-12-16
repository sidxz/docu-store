import logging
import logging.handlers
import re
import sys
from collections.abc import MutableMapping
from typing import Any
from urllib.parse import quote

import structlog

from infrastructure.config import settings

# Log fields holding what people ask, write or upload, or text a model made from it.
_CONTENT_FIELDS = frozenset({
    "author", "authors", "canonical", "canonical_smiles", "canonicals", "changes", "compound",
    "detected", "dropped", "dropped_authors", "entities", "expanded", "extracted_id", "extracted_ids",
    "filename", "head", "injected_args", "injected_entities", "injected_ids", "matched_ids", "matches",
    "merged_authors", "merged_ner", "original", "original_args", "original_authors",
    "original_ner", "originals", "page_name", "query", "query_smiles", "reformulated_query",
    "resolved", "rewritten", "artifact_titles", "smiles", "summary", "target_name", "text",
    "title", "titles", "unresolved", "unsupported",
})  # fmt: skip

_URL_QUERY = re.compile(r"(https?://[^\s?'\"]+)\?[^\s'\"]+")


def hide_content(
    _logger: object, _method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """Log how much text there was, not the text.

    Errors keep their message, less what they repeat: a hidden field's own text,
    and the query string of a URL that failed.
    """
    hidden = []
    for key in _CONTENT_FIELDS & event_dict.keys():
        value = event_dict[key]
        if isinstance(value, (str, bytes, list, tuple, set, dict)):
            event_dict[key] = f"[{len(value)}]"
            if isinstance(value, str) and len(value) > 3:  # shorter would hit ordinary words
                hidden.append(value)
    for key in ("error", "exception"):
        if isinstance(text := event_dict.get(key), str):
            for value in hidden:
                for form in (value, quote(value, safe="")):
                    text = text.replace(form, f"[{len(value)}]")
            event_dict[key] = _URL_QUERY.sub(r"\1?[hidden]", text)
    return event_dict


def drop_query_string(record: logging.LogRecord) -> bool:
    """Uvicorn's access line without what the caller typed after the ``?``."""
    args = record.args
    if isinstance(args, tuple) and len(args) == 5:  # uvicorn's own format
        record.args = (*args[:2], str(args[2]).partition("?")[0], *args[3:])
    return True


def setup_logging(service: str) -> None:
    """Configure unified logging for structlog, uvicorn, and standard library.

    ``service`` names this process on the Status page.
    """
    # Ensure log directory exists
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    log_file = settings.log_dir / f"{settings.app_env}.log"

    common_processors = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    # CHAT_DEBUG is the operator asking to read the conversations. APP_ENV has to say
    # development itself, as for the Status page: unset may be a forgotten setting.
    declared_dev = settings.app_env == "development" and "app_env" in settings.model_fields_set
    show_content = declared_dev or settings.chat_debug
    if not show_content:
        common_processors.append(hide_content)

    if settings.app_env == "development":
        renderer = structlog.dev.ConsoleRenderer()
    else:
        renderer = structlog.processors.JSONRenderer()

    structlog.configure(
        processors=[
            *common_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=common_processors,
        processor=renderer,
    )

    # Handlers
    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)

    file_handler = logging.handlers.TimedRotatingFileHandler(
        log_file,
        when="midnight",
        interval=1,
        backupCount=7,
    )
    file_handler.setFormatter(formatter)

    handlers: list[logging.Handler] = [stream_handler, file_handler]
    if settings.status_log_enabled:
        from infrastructure.health.status_log import (
            StatusLogHandler,
            configured_secrets,
            mongo_writer,
        )

        status_handler = StatusLogHandler(
            service=service,
            write=mongo_writer(settings.mongo_uri, settings.mongo_db),
            secrets=configured_secrets(settings),
        )
        status_handler.start()
        handlers.append(status_handler)

    # Root Logger
    root_logger = logging.getLogger()
    for handler in handlers:
        root_logger.addHandler(handler)
    root_logger.setLevel(settings.log_level.upper())

    if not show_content:
        # httpx logs each outgoing URL, search terms included.
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("uvicorn.access").addFilter(drop_query_string)

    # Intercept Uvicorn/FastAPI logs
    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access", "fastapi"):
        logging_logger = logging.getLogger(logger_name)
        logging_logger.handlers = list(handlers)
        logging_logger.propagate = False
