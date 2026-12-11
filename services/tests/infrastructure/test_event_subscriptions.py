"""Each event subscriber's event types live in one place, shared with the health check."""

from unittest.mock import Mock

from domain.aggregates.artifact import Artifact
from infrastructure.event_projectors.event_projector import EventProjector
from infrastructure.event_subscriptions import PIPELINE_EVENTS, READ_MODEL_EVENTS, topic_names
from infrastructure.lib.pipeline_worker_tracking import pipeline_worker_name


def test_read_model_events_match_the_projector_handlers() -> None:
    assert set(EventProjector(materializer=Mock()).topics) == set(READ_MODEL_EVENTS)


def test_pipeline_events_are_the_ten_the_worker_handles() -> None:
    assert len(PIPELINE_EVENTS) == 10
    assert Artifact.Created in PIPELINE_EVENTS


def test_topic_name_uses_qualname() -> None:
    assert topic_names([Artifact.Created]) == ["domain.aggregates.artifact:Artifact.Created"]


def test_pipeline_worker_name_default_and_env(monkeypatch) -> None:
    monkeypatch.delenv("PIPELINE_WORKER_NAME", raising=False)
    assert pipeline_worker_name() == "pipeline_worker"
    monkeypatch.setenv("PIPELINE_WORKER_NAME", "pw2")
    assert pipeline_worker_name() == "pw2"
