import logging
import logging.handlers
import sys

import structlog

from infrastructure.config import settings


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

    # Intercept Uvicorn/FastAPI logs
    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access", "fastapi"):
        logging_logger = logging.getLogger(logger_name)
        logging_logger.handlers = list(handlers)
        logging_logger.propagate = False
