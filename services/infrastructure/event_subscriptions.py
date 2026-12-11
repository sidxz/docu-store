"""The event types each event-store subscriber consumes.

One list per subscriber, read by the worker (to subscribe) and by the health
check (to see whether anything is waiting for it). Imports only domain classes.
"""

from __future__ import annotations

from collections.abc import Iterable

from domain.aggregates.artifact import Artifact
from domain.aggregates.page import Page

# Must equal EventProjector's handlers (tests/infrastructure/test_event_subscriptions.py).
READ_MODEL_EVENTS: tuple[type, ...] = (
    Page.Created,
    Page.CompoundMentionsUpdated,
    Page.TagMentionsUpdated,
    Page.TextMentionUpdated,
    Page.SummaryCandidateUpdated,
    Page.HumanCorrectionRecorded,
    Page.Deleted,
    Artifact.Created,
    Artifact.PagesAdded,
    Artifact.PagesRemoved,
    Artifact.TitleMentionUpdated,
    Artifact.TagMentionsUpdated,
    Artifact.AuthorMentionsUpdated,
    Artifact.PresentationDateUpdated,
    Artifact.SummaryCandidateUpdated,
    Artifact.HumanCorrectionRecorded,
    Artifact.Deleted,
)

PIPELINE_EVENTS: tuple[type, ...] = (
    Artifact.Created,
    Artifact.SummaryCandidateUpdated,
    Page.Created,
    Page.TextMentionUpdated,
    Page.CompoundMentionsUpdated,
    Page.SummaryCandidateUpdated,
    Page.TagMentionsUpdated,
    Artifact.TagMentionsUpdated,
    Artifact.AuthorMentionsUpdated,
    Artifact.PresentationDateUpdated,
)


def topic_names(events: Iterable[type]) -> list[str]:
    """Event-store topics for event classes; ``__qualname__`` keeps the aggregate prefix."""
    return [f"{e.__module__}:{e.__qualname__}" for e in events]
