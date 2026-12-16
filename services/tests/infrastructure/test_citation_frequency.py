"""Citation frequency counts the workspace's own documents only.

Literature answers cite external papers (``source_type="literature"``); those are
not documents in the workspace and must not show up as cited or skew the
never-cited count. Talks to a real Mongo (docker-compose locally, CI's mongodb
service).
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from motor.motor_asyncio import AsyncIOMotorClient

from infrastructure.read_repositories.mongo_analytics_store import MongoAnalyticsStore

pytestmark = pytest.mark.integration

WS = uuid4()
CITED, UNCITED, PAPER = str(uuid4()), str(uuid4()), str(uuid4())


@pytest.fixture
async def store():
    client = AsyncIOMotorClient("mongodb://localhost:27017", serverSelectionTimeoutMS=3000)
    db_name = f"docu_store_test_{uuid4().hex[:8]}"
    try:
        await client.admin.command("ping")
    except Exception as exc:  # pragma: no cover - only hit with no local/CI Mongo
        pytest.skip(f"no Mongo reachable at localhost:27017: {exc}")
    db = client[db_name]
    await db["artifacts"].insert_many(
        [
            {"artifact_id": CITED, "workspace_id": str(WS), "source_filename": "mine.pdf"},
            {"artifact_id": UNCITED, "workspace_id": str(WS), "source_filename": "unread.pdf"},
        ]
    )
    await db["conversations"].insert_one({"conversation_id": "c1", "workspace_id": str(WS)})
    await db["chat_messages"].insert_one(
        {
            "conversation_id": "c1",
            "role": "assistant",
            "created_at": datetime.now(UTC),
            "sources": [
                {"artifact_id": CITED, "artifact_title": "Mine", "source_type": "document"},
                {"artifact_id": PAPER, "artifact_title": "Some paper", "source_type": "literature"},
            ],
        }
    )
    try:
        yield MongoAnalyticsStore(client, db_name, "artifacts")
    finally:
        await client.drop_database(db_name)
        client.close()


async def test_literature_citations_are_not_workspace_documents(store):
    result = await store.get_citation_frequency(7, workspace_id=WS)

    assert [e.artifact_id for e in result.most_cited] == [CITED]
    assert [e.artifact_id for e in result.never_cited] == [UNCITED]
    assert result.never_cited_count == 1
    assert result.total_artifacts == 2


async def test_chat_latency_reads_microsecond_timestamps(store):
    await store._db["chat_messages"].insert_one(
        {
            "conversation_id": "c1",
            "role": "assistant",
            "created_at": datetime.now(UTC),
            "agent_trace": {
                "steps": [
                    {
                        "step": "planning",
                        "started_at": "2026-12-16T19:43:12Z",
                        "completed_at": "2026-12-16T19:43:13.500420Z",
                    },
                    {"step": "synthesis", "started_at": "2026-12-16T19:43:14Z"},
                ]
            },
        }
    )
    result = await store.get_chat_latency(7, workspace_id=WS)

    assert [(s.step_name, s.count, s.max_ms) for s in result.steps] == [("planning", 1, 1500.4)]
    assert result.overall_avg_ms == 1500.4
