"""Whether an event-store subscriber is up to date, catching up, or stalled.

A subscriber (read-model projector, pipeline worker) keeps a checkpoint in Mongo.
If an event it subscribes to has been waiting past that checkpoint for a while,
and the checkpoint has not moved in that time, it has stalled — even when its
heartbeat looks fine (the heartbeat runs on its own thread).

Rows show only a state and timestamps: every self-serve workspace admin sees them.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Literal

from kurrentdbclient import DEFAULT_EXCLUDE_FILTER

from application.dtos.health_dtos import ServiceStatus

STALL_AFTER = timedelta(minutes=5)

SubscriptionState = Literal["up_to_date", "catching_up", "stalled"]


def _utc(dt: datetime | None) -> datetime | None:
    # The motor client is not tz_aware: Mongo hands back naive UTC datetimes.
    return dt.replace(tzinfo=UTC) if dt is not None and dt.tzinfo is None else dt


def subscription_state(
    oldest_waiting_at: datetime | None,
    last_progress_at: datetime | None,
    now: datetime,
) -> SubscriptionState:
    """Stalled = an event has waited STALL_AFTER and the checkpoint has not moved in that time."""
    waiting, progress = _utc(oldest_waiting_at), _utc(last_progress_at)
    if waiting is None:
        return "up_to_date"
    if now - waiting < STALL_AFTER or (progress is not None and now - progress < STALL_AFTER):
        return "catching_up"
    return "stalled"


def oldest_waiting_at(
    client: object, position: int | None, topics: Sequence[str]
) -> datetime | None:
    """When the first event after ``position`` matching ``topics`` was recorded, or None.

    Same filters as eventsourcing-kurrentdb's subscription. ``read_all`` starts at
    ``position`` inclusive, so the checkpoint's own event is skipped.
    """
    events = client.read_all(  # type: ignore[attr-defined]
        commit_position=position,
        filter_include=[re.escape(t) for t in topics],
        filter_exclude=(*DEFAULT_EXCLUDE_FILTER, ".*Snapshot"),
        limit=2,
        timeout=3,
    )
    for event in events:
        if event.commit_position != position:
            return event.recorded_at
    return None


def _fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M UTC")


def subscription_status(
    name: str,
    *,
    position: int | None,
    last_progress_at: datetime | None,
    oldest_waiting_at: datetime | None,
    now: datetime,
) -> ServiceStatus:
    """The health-page row for one subscriber."""
    waiting, progress = _utc(oldest_waiting_at), _utc(last_progress_at)
    state = subscription_state(waiting, progress, now)
    error = None
    if state == "stalled":
        since = f"since {_fmt(progress)}" if progress else "yet"
        error = (
            f"Stalled: nothing processed {since}; an event has been waiting since {_fmt(waiting)}."
        )
    return ServiceStatus(
        name=name,
        status="unhealthy" if state == "stalled" else "healthy",
        error=error,
        details={
            "state": state,
            "position": position,
            "last_processed_at": progress.isoformat() if progress else None,
            "oldest_waiting_at": waiting.isoformat() if waiting else None,
        },
    )
