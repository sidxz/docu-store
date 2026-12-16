"""The Status page shows when the read model or the pipeline has stopped processing events."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from infrastructure.health.health_checker import InfrastructureHealthChecker, _timed_check

NOW = datetime.now(tz=UTC)


class Collection:
    def __init__(self, doc: dict | None) -> None:
        self.doc, self.calls = doc, []

    async def find_one(self, filter, sort=None):  # noqa: A002 - mirrors motor
        self.calls.append((filter, sort))
        return self.doc


class Mongo:
    """motor-like: client[db][collection]."""

    def __init__(self, docs: dict[str, dict | None]) -> None:
        self.collections = {name: Collection(doc) for name, doc in docs.items()}

    def __getitem__(self, db: str):
        assert db == "db"
        return self.collections


class Client:
    def __init__(self, events: list | Exception) -> None:
        self.events = events

    def read_all(self, **_kw):
        if isinstance(self.events, Exception):
            raise self.events
        return iter(self.events)


def ev(position: int, recorded_at: datetime) -> SimpleNamespace:
    return SimpleNamespace(commit_position=position, recorded_at=recorded_at)


def store(events: list | Exception) -> SimpleNamespace:
    return SimpleNamespace(name="DocuStoreApplication", recorder=SimpleNamespace(client=Client(events)))


SETTINGS = SimpleNamespace(
    mongo_db="db", mongo_tracking_collection="tracking", enable_external_event_streaming=False,
    user_llm_keys_enabled=True,
)


def _checker(mongo: Mongo | None, event_store: SimpleNamespace | None) -> InfrastructureHealthChecker:
    return InfrastructureHealthChecker(
        mongo_client=mongo, vector_store=None, compound_vector_store=None,
        summary_vector_store=None, embedding_generator=None, chemberta_generator=None,
        reranker=None, heartbeat_store=None, settings=SETTINGS, event_store=event_store,
    )


async def test_stalled_pipeline_row(monkeypatch) -> None:
    monkeypatch.delenv("PIPELINE_WORKER_NAME", raising=False)
    two_days_ago = (NOW - timedelta(days=2)).replace(tzinfo=None)  # motor: naive
    mongo = Mongo({"pipeline_worker_tracking": {"position": 100, "updated_at": two_days_ago}})
    checker = _checker(mongo, store([ev(100, NOW - timedelta(days=3)), ev(150, NOW - timedelta(days=1))]))

    status = await checker._check_pipeline_subscription()

    assert status.name == "Event processing: pipeline"
    assert status.status == "unhealthy"
    assert status.error.startswith("Stalled: nothing processed since ")
    assert mongo.collections["pipeline_worker_tracking"].calls == [({"worker_name": "pipeline_worker"}, None)]


async def test_read_model_row_uses_the_newest_tracking_record() -> None:
    mongo = Mongo({"tracking": {"notification_id": 100, "recorded_at": NOW - timedelta(minutes=1)}})
    checker = _checker(mongo, store([ev(100, NOW - timedelta(minutes=1))]))

    status = await checker._check_read_model_subscription()

    assert status.name == "Event processing: read models"
    assert status.status == "healthy"
    assert status.details["state"] == "up_to_date"
    assert "position" not in status.details
    assert mongo.collections["tracking"].calls == [
        ({"application_name": "DocuStoreApplication"}, [("notification_id", -1)])
    ]


async def test_fresh_install_is_up_to_date() -> None:
    checker = _checker(Mongo({"tracking": None, "pipeline_worker_tracking": None}), store([]))

    for status in (
        await checker._check_read_model_subscription(),
        await checker._check_pipeline_subscription(),
    ):
        assert (status.status, status.details["state"]) == ("healthy", "up_to_date")


async def test_store_error_surfaces_as_unhealthy_row_without_internal_addresses() -> None:
    # Every self-serve workspace admin sees this row: log the error, show only its type.
    mongo = Mongo({"pipeline_worker_tracking": {"position": 1, "updated_at": NOW}})
    error = RuntimeError("failed to connect to all addresses; ipv4:10.0.9.12:2113")
    checker = _checker(mongo, store(error))

    status = await _timed_check("Event processing: pipeline", checker._check_pipeline_subscription())

    assert status.status == "unhealthy"
    assert status.error == "RuntimeError"
    assert "10.0.9.12" not in str(status)


async def test_rows_are_only_added_with_an_event_store() -> None:
    names = {s.name for s in await _checker(None, None)._check_all_services(None)}
    assert not names & {"Event processing: read models", "Event processing: pipeline"}


async def test_rows_are_added_with_an_event_store() -> None:
    checker = _checker(Mongo({"tracking": None, "pipeline_worker_tracking": None}), store([]))
    names = {s.name for s in await checker._check_all_services(None)}
    assert {"Event processing: read models", "Event processing: pipeline"} <= names
