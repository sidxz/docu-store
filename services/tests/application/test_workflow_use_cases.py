"""Tests for workflow trigger use cases."""

from __future__ import annotations

from uuid import uuid4

import pytest

from application.dtos.workflow_dtos import WorkflowStartedResponse
from application.workflow_use_cases.trigger_artifact_summarization_use_case import (
    TriggerArtifactSummarizationUseCase,
)
from application.workflow_use_cases.trigger_artifact_tag_aggregation_use_case import (
    TriggerArtifactTagAggregationUseCase,
)
from application.workflow_use_cases.trigger_compound_extraction_use_case import (
    TriggerCompoundExtractionUseCase,
)
from application.workflow_use_cases.trigger_doc_metadata_extraction_use_case import (
    TriggerDocMetadataExtractionUseCase,
)
from application.workflow_use_cases.trigger_embedding_use_case import TriggerEmbeddingUseCase
from application.workflow_use_cases.trigger_page_summarization_use_case import (
    TriggerPageSummarizationUseCase,
)
from application.workflow_use_cases.trigger_artifact_parse_use_case import (
    TriggerArtifactParseUseCase,
)
from application.workflow_use_cases.trigger_smiles_embedding_use_case import (
    TriggerSmilesEmbeddingUseCase,
)
from domain.aggregates.artifact import Artifact
from domain.aggregates.page import Page
from domain.value_objects.artifact_type import ArtifactType
from domain.value_objects.mime_type import MimeType
from domain.value_objects.summary_candidate import SummaryCandidate
from tests.mocks import (
    MockArtifactRepository,
    MockPageReadModel,
    MockPageRepository,
    MockWorkflowOrchestrator,
)


class TestTriggerEmbeddingUseCase:
    @pytest.mark.asyncio
    async def test_starts_workflow_and_returns_response(self) -> None:
        orchestrator = MockWorkflowOrchestrator()
        use_case = TriggerEmbeddingUseCase(orchestrator)
        page_id = uuid4()

        result = await use_case.execute(page_id=page_id, text_mention="some text")

        assert isinstance(result, WorkflowStartedResponse)
        assert result.status == "started"
        assert f"embedding-{page_id}" == result.workflow_id
        assert orchestrator.embedding_calls == [page_id]

    @pytest.mark.asyncio
    async def test_workflow_id_contains_page_id(self) -> None:
        page_id = uuid4()
        use_case = TriggerEmbeddingUseCase(MockWorkflowOrchestrator())
        result = await use_case.execute(page_id=page_id, text_mention="some text")
        assert str(page_id) in result.workflow_id

    @pytest.mark.asyncio
    async def test_skips_when_no_text_mention(self) -> None:
        use_case = TriggerEmbeddingUseCase(MockWorkflowOrchestrator())
        result = await use_case.execute(page_id=uuid4(), text_mention=None)
        assert result is None

    @pytest.mark.asyncio
    async def test_propagates_orchestrator_exception(self) -> None:
        orchestrator = MockWorkflowOrchestrator(raise_on_call=RuntimeError("Temporal down"))
        use_case = TriggerEmbeddingUseCase(orchestrator)

        with pytest.raises(RuntimeError, match="Temporal down"):
            await use_case.execute(page_id=uuid4(), text_mention="some text")


class TestTriggerCompoundExtractionUseCase:
    @pytest.mark.asyncio
    async def test_starts_workflow_and_returns_response(self) -> None:
        orchestrator = MockWorkflowOrchestrator()
        use_case = TriggerCompoundExtractionUseCase(orchestrator)
        page_id = uuid4()

        result = await use_case.execute(page_id=page_id)

        assert isinstance(result, WorkflowStartedResponse)
        assert result.status == "started"
        assert f"compound-extraction-{page_id}" == result.workflow_id
        assert orchestrator.compound_extraction_calls == [page_id]

    @pytest.mark.asyncio
    async def test_propagates_orchestrator_exception(self) -> None:
        orchestrator = MockWorkflowOrchestrator(raise_on_call=RuntimeError("connection refused"))
        use_case = TriggerCompoundExtractionUseCase(orchestrator)

        with pytest.raises(RuntimeError):
            await use_case.execute(page_id=uuid4())


class TestTriggerArtifactParseUseCase:
    @pytest.mark.asyncio
    async def test_trigger_artifact_parse_starts_workflow(self) -> None:
        orchestrator = MockWorkflowOrchestrator()
        uc = TriggerArtifactParseUseCase(orchestrator)
        artifact_id = uuid4()

        result = await uc.execute(artifact_id=artifact_id)

        assert isinstance(result, WorkflowStartedResponse)
        assert result.workflow_id == f"artifact-parse-{artifact_id}"
        assert orchestrator.artifact_parse_calls == [artifact_id]


class TestTriggerSmilesEmbeddingUseCase:
    @pytest.mark.asyncio
    async def test_starts_workflow_and_returns_response(self) -> None:
        orchestrator = MockWorkflowOrchestrator()
        use_case = TriggerSmilesEmbeddingUseCase(orchestrator)
        page_id = uuid4()

        result = await use_case.execute(page_id=page_id)

        assert isinstance(result, WorkflowStartedResponse)
        assert result.status == "started"
        assert f"smiles-embedding-{page_id}" == result.workflow_id
        assert orchestrator.smiles_embedding_calls == [page_id]

    @pytest.mark.asyncio
    async def test_propagates_orchestrator_exception(self) -> None:
        orchestrator = MockWorkflowOrchestrator(raise_on_call=RuntimeError("timeout"))
        use_case = TriggerSmilesEmbeddingUseCase(orchestrator)

        with pytest.raises(RuntimeError):
            await use_case.execute(page_id=uuid4())


class TestTriggerPageSummarizationUseCase:
    @pytest.mark.asyncio
    async def test_starts_workflow_and_returns_response(self) -> None:
        orchestrator = MockWorkflowOrchestrator()
        use_case = TriggerPageSummarizationUseCase(orchestrator)
        page_id = uuid4()

        result = await use_case.execute(page_id=page_id)

        assert isinstance(result, WorkflowStartedResponse)
        assert result.status == "started"
        assert f"page-summarization-{page_id}" == result.workflow_id
        assert orchestrator.page_summarization_calls == [page_id]

    @pytest.mark.asyncio
    async def test_propagates_orchestrator_exception(self) -> None:
        orchestrator = MockWorkflowOrchestrator(raise_on_call=RuntimeError("timeout"))
        use_case = TriggerPageSummarizationUseCase(orchestrator)

        with pytest.raises(RuntimeError):
            await use_case.execute(page_id=uuid4())


# ============================================================================
# New trigger use case tests (for refactored use cases)
# ============================================================================


def _make_artifact_with_pages(n_pages: int = 3) -> tuple[Artifact, list[Page]]:
    """Create an artifact with N pages for trigger use case tests."""
    artifact = Artifact.create(
        source_uri=None,
        source_filename="test.pdf",
        artifact_type=ArtifactType.RESEARCH_ARTICLE,
        mime_type=MimeType.PDF,
        storage_location="/storage/test.pdf",
    )
    pages = []
    page_ids = []
    for i in range(n_pages):
        page = Page.create(name=f"Page {i}", artifact_id=artifact.id, index=i)
        pages.append(page)
        page_ids.append(page.id)
    if page_ids:
        artifact.add_pages(page_ids)
    return artifact, pages


class TestTriggerArtifactTagAggregationUseCase:
    @pytest.mark.asyncio
    async def test_starts_workflow_with_artifact_id(self) -> None:
        orchestrator = MockWorkflowOrchestrator()
        use_case = TriggerArtifactTagAggregationUseCase(
            workflow_orchestrator=orchestrator,
        )
        artifact_id = uuid4()

        result = await use_case.execute(artifact_id=artifact_id)

        assert isinstance(result, WorkflowStartedResponse)
        assert orchestrator.artifact_tag_aggregation_calls == [artifact_id]

    @pytest.mark.asyncio
    async def test_workflow_id_contains_artifact_id(self) -> None:
        orchestrator = MockWorkflowOrchestrator()
        use_case = TriggerArtifactTagAggregationUseCase(
            workflow_orchestrator=orchestrator,
        )
        artifact_id = uuid4()

        result = await use_case.execute(artifact_id=artifact_id)

        assert str(artifact_id) in result.workflow_id

    @pytest.mark.asyncio
    async def test_propagates_orchestrator_exception(self) -> None:
        orchestrator = MockWorkflowOrchestrator(raise_on_call=RuntimeError("down"))
        use_case = TriggerArtifactTagAggregationUseCase(
            workflow_orchestrator=orchestrator,
        )

        with pytest.raises(RuntimeError, match="down"):
            await use_case.execute(artifact_id=uuid4())


class TestTriggerArtifactSummarizationUseCase:
    """Pages are named by index; the event is always about the last one in ``have``."""

    async def _run(
        self,
        n_pages: int,
        have: list[int],
        projected: list[int],
        deleted: list[int] = [],  # noqa: B006
        error: Exception | None = None,
    ) -> list[bool]:
        artifact, pages = _make_artifact_with_pages(n_pages)
        artifact_repo, page_repo = MockArtifactRepository(), MockPageRepository()
        artifact_repo.save(artifact)
        for i, page in enumerate(pages):
            if i in have:
                page.update_summary_candidate(SummaryCandidate(summary=f"page {i}"))
            if i not in deleted:
                page_repo.save(page)
        orchestrator = MockWorkflowOrchestrator(raise_on_call=error)
        result = await TriggerArtifactSummarizationUseCase(
            artifact_repository=artifact_repo,
            page_repository=page_repo,
            page_read_model=MockPageReadModel(summarized={pages[i].id for i in projected}),
            workflow_orchestrator=orchestrator,
        ).execute(artifact_id=artifact.id, page_id=pages[have[-1]].id if have else uuid4())
        calls = orchestrator.artifact_summarization_calls
        assert (result is None) == (calls == [])
        assert all(called == artifact.id for called, _ in calls)
        return [wait for _, wait in calls]

    async def test_starts_at_once_when_every_page_has_a_summary(self) -> None:
        assert await self._run(3, have=[0, 1, 2], projected=[0, 1, 2]) == [False]

    async def test_waits_for_the_one_page_that_is_missing(self) -> None:
        """Not without it, but a page that failed for good must not block the summary."""
        assert await self._run(3, have=[0, 1], projected=[0, 1]) == [True]
        assert await self._run(3, have=[0, 1], projected=[0]) == [True]

    async def test_a_read_model_that_lags_does_not_hide_finished_pages(self) -> None:
        assert await self._run(4, have=[0, 1, 2, 3], projected=[]) == [False]
        assert await self._run(4, have=[0, 1, 2], projected=[0]) == [True]

    async def test_skips_when_pages_not_ready(self) -> None:
        assert await self._run(5, have=[0, 1], projected=[0, 1]) == []

    async def test_a_deleted_page_is_not_waited_for(self) -> None:
        assert await self._run(3, have=[0, 1], projected=[0, 1], deleted=[2]) == [False]

    async def test_skips_when_no_pages(self) -> None:
        assert await self._run(0, have=[], projected=[]) == []

    async def test_propagates_orchestrator_exception(self) -> None:
        with pytest.raises(RuntimeError, match="timeout"):
            await self._run(1, have=[0], projected=[], error=RuntimeError("timeout"))


class TestTriggerDocMetadataExtractionUseCase:
    @pytest.mark.asyncio
    async def test_starts_workflow_for_page_zero(self) -> None:
        artifact_id = uuid4()
        page = Page.create(name="Cover", artifact_id=artifact_id, index=0)
        page_repo = MockPageRepository()
        page_repo.save(page)
        orchestrator = MockWorkflowOrchestrator()

        use_case = TriggerDocMetadataExtractionUseCase(
            page_repository=page_repo,
            workflow_orchestrator=orchestrator,
        )

        result = await use_case.execute(page_id=page.id)

        assert result is not None
        assert isinstance(result, WorkflowStartedResponse)
        assert len(orchestrator.doc_metadata_calls) == 1
        assert orchestrator.doc_metadata_calls[0]["page_id"] == page.id

    @pytest.mark.asyncio
    async def test_skips_non_first_page(self) -> None:
        artifact_id = uuid4()
        page = Page.create(name="Page 2", artifact_id=artifact_id, index=1)
        page_repo = MockPageRepository()
        page_repo.save(page)
        orchestrator = MockWorkflowOrchestrator()

        use_case = TriggerDocMetadataExtractionUseCase(
            page_repository=page_repo,
            workflow_orchestrator=orchestrator,
        )

        result = await use_case.execute(page_id=page.id)

        assert result is None
        assert orchestrator.doc_metadata_calls == []

    @pytest.mark.asyncio
    async def test_uses_provided_artifact_id(self) -> None:
        page_artifact_id = uuid4()
        override_artifact_id = uuid4()
        page = Page.create(name="Cover", artifact_id=page_artifact_id, index=0)
        page_repo = MockPageRepository()
        page_repo.save(page)
        orchestrator = MockWorkflowOrchestrator()

        use_case = TriggerDocMetadataExtractionUseCase(
            page_repository=page_repo,
            workflow_orchestrator=orchestrator,
        )

        result = await use_case.execute(
            page_id=page.id,
            artifact_id=override_artifact_id,
        )

        assert result is not None
        assert orchestrator.doc_metadata_calls[0]["artifact_id"] == override_artifact_id

    @pytest.mark.asyncio
    async def test_falls_back_to_page_artifact_id(self) -> None:
        artifact_id = uuid4()
        page = Page.create(name="Cover", artifact_id=artifact_id, index=0)
        page_repo = MockPageRepository()
        page_repo.save(page)
        orchestrator = MockWorkflowOrchestrator()

        use_case = TriggerDocMetadataExtractionUseCase(
            page_repository=page_repo,
            workflow_orchestrator=orchestrator,
        )

        result = await use_case.execute(page_id=page.id)

        assert orchestrator.doc_metadata_calls[0]["artifact_id"] == artifact_id
