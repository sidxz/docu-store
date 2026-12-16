"""What people read when something fails: never the exception's own text, which can
name hosts, paths and keys. That goes to the log."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import structlog

from domain.exceptions import LLMBadRequestError, LLMNotConfiguredError, LLMRateLimitedError
from infrastructure.chat.tools.retrieval_tools import ToolRegistry
from infrastructure.health.health_checker import InfrastructureHealthChecker, _timed_check
from infrastructure.llm.errors import user_text

RAW = "cannot reach mongodb://db-7.internal:27017"


async def _fail(*_args: object, **_kwargs: object) -> None:
    raise ConnectionError(RAW)


async def test_failed_health_rows_show_the_kind_and_log_the_text() -> None:
    broken = SimpleNamespace(get_model_info=_fail)
    checker = InfrastructureHealthChecker(
        mongo_client=None, vector_store=None, compound_vector_store=None,
        summary_vector_store=None, embedding_generator=broken, chemberta_generator=broken,
        reranker=None, heartbeat_store=None,
        settings=SimpleNamespace(
            embedding_device="cpu", embedding_model_name="t",
            smiles_embedding_device="cpu", smiles_embedding_model_name="s",
        ),
    )
    with structlog.testing.capture_logs() as logs:
        rows = [
            await _timed_check("Qdrant", _fail()),
            await checker._check_text_embedding(),
            await checker._check_smiles_embedding(),
        ]
    assert [row.error for row in rows] == ["ConnectionError"] * 3
    assert [(log["row"], log["error"]) for log in logs] == [(row.name, RAW) for row in rows]


async def test_a_failed_tool_is_named_without_the_exception() -> None:
    registry = ToolRegistry(None, None, None)
    registry._tools["broken"] = SimpleNamespace(execute=_fail)
    assert await registry.execute("broken", {}, uuid4(), None) == (
        [], "Tool broken failed (ConnectionError)", [],
    )


def test_chat_keeps_the_messages_written_for_people() -> None:
    for error in (LLMNotConfiguredError("Add a key in Settings."), LLMRateLimitedError("Slow.")):
        assert user_text(error) == str(error)
    for error in (RuntimeError(RAW), LLMBadRequestError(f"rejected: {RAW}")):
        assert user_text(error) == "Something went wrong while answering. Please try again."
