"""Is an event subscriber up to date, catching up, or stalled?

2026-12-09..11: the read model and pipeline sat on dead connections for two days
with fresh heartbeats; uploads returned 201 and never appeared.
"""

import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from infrastructure.health.subscription_lag import (
    oldest_waiting_at,
    subscription_state,
    subscription_status,
)

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


def m(minutes: float) -> datetime:
    return NOW - timedelta(minutes=minutes)


def test_nothing_waiting_is_up_to_date_even_after_a_long_idle() -> None:
    assert subscription_state(None, m(60 * 48), NOW) == "up_to_date"


def test_fresh_event_is_catching_up() -> None:
    assert subscription_state(m(4), m(60 * 24), NOW) == "catching_up"


def test_old_backlog_that_is_moving_is_catching_up() -> None:
    assert subscription_state(m(60 * 24), m(1), NOW) == "catching_up"


def test_waiting_five_minutes_with_no_progress_is_stalled() -> None:
    assert subscription_state(m(5), m(5), NOW) == "stalled"


def test_waiting_with_no_checkpoint_is_stalled() -> None:
    assert subscription_state(m(6), None, NOW) == "stalled"


def test_naive_timestamps_are_treated_as_utc() -> None:
    # The motor client is not tz_aware: checkpoints come back naive.
    assert subscription_state(m(6).replace(tzinfo=None), m(6).replace(tzinfo=None), NOW) == "stalled"


class Client:
    def __init__(self, events: list) -> None:
        self.events, self.kw = events, None

    def read_all(self, **kw):
        self.kw = kw
        return iter(self.events)


def ev(position: int, recorded_at: datetime) -> SimpleNamespace:
    return SimpleNamespace(commit_position=position, recorded_at=recorded_at)


def test_oldest_waiting_skips_the_checkpoint_event_and_filters_topics() -> None:
    client = Client([ev(100, m(30)), ev(150, m(20))])
    assert oldest_waiting_at(client, 100, ["a.b:C.D"]) == m(20)
    assert client.kw["commit_position"] == 100
    assert client.kw["limit"] == 2
    assert client.kw["timeout"] == 3
    assert client.kw["filter_include"] == [re.escape("a.b:C.D")]
    assert ".*Snapshot" in client.kw["filter_exclude"]


def test_nothing_after_the_checkpoint() -> None:
    assert oldest_waiting_at(Client([ev(100, m(30))]), 100, ["t"]) is None


def test_no_checkpoint_reads_from_the_start() -> None:
    assert oldest_waiting_at(Client([ev(5, m(90))]), None, ["t"]) == m(90)


def test_stalled_row() -> None:
    status = subscription_status(
        "Event processing: pipeline",
        position=100,
        last_progress_at=datetime(2026, 12, 9, 3, 26, tzinfo=UTC),
        oldest_waiting_at=datetime(2026, 12, 10, 20, 32, tzinfo=UTC),
        now=NOW,
    )
    assert status.name == "Event processing: pipeline"
    assert status.status == "unhealthy"
    assert status.error == (
        "Stalled: nothing processed since 2026-12-09 03:26 UTC; "
        "an event has been waiting since 2026-12-10 20:32 UTC."
    )
    assert status.details == {
        "state": "stalled",
        "position": 100,
        "last_processed_at": "2026-12-09T03:26:00+00:00",
        "oldest_waiting_at": "2026-12-10T20:32:00+00:00",
    }


def test_stalled_row_without_checkpoint() -> None:
    status = subscription_status(
        "x", position=None, last_progress_at=None, oldest_waiting_at=m(10), now=NOW
    )
    assert status.error == (
        "Stalled: nothing processed yet; an event has been waiting since 2026-12-11 11:50 UTC."
    )


def test_catching_up_row_is_healthy_without_error() -> None:
    status = subscription_status(
        "x", position=1, last_progress_at=m(1), oldest_waiting_at=m(2), now=NOW
    )
    assert (status.status, status.error, status.details["state"]) == ("healthy", None, "catching_up")
