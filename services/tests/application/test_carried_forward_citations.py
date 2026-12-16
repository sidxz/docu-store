"""Sources carried into the next turn are re-checked against current access."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from application.dtos.chat_dtos import ChatMessageDTO, QueryContextDTO, SourceCitationDTO
from application.use_cases.chat_use_cases import carried_forward_citations

KEPT, REVOKED, PAPER = uuid4(), uuid4(), uuid4()


def _history():
    sources = [
        SourceCitationDTO(artifact_id=KEPT, citation_index=1, text_excerpt="kept"),
        SourceCitationDTO(artifact_id=REVOKED, citation_index=2, text_excerpt="revoked"),
        # A paper's id is derived from its DOI; no permission record exists for it.
        SourceCitationDTO(artifact_id=PAPER, citation_index=3, source_type="literature"),
    ]
    return [
        ChatMessageDTO(
            conversation_id=uuid4(),
            message_id=uuid4(),
            role="assistant",
            content="a",
            sources=sources,
            query_context=QueryContextDTO(
                ner_entities=[], authors=[], query_type="factual", reformulated_query="", grounded=True
            ),
            created_at=datetime.now(UTC),
        )
    ]


@pytest.mark.parametrize(
    ("allowed", "expected"),
    [(None, [KEPT, REVOKED, PAPER]), ([KEPT], [KEPT, PAPER]), ([], [PAPER])],
)
def test_documents_the_caller_lost_are_dropped(allowed, expected) -> None:
    got = carried_forward_citations(_history(), allowed)
    assert [c.artifact_id for c in got] == expected


def test_nothing_left_to_carry_is_none() -> None:
    history = _history()
    history[0].sources = history[0].sources[:2]
    assert carried_forward_citations(history, []) is None
