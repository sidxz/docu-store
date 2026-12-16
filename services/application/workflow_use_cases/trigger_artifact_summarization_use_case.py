from __future__ import annotations

from typing import TYPE_CHECKING

import structlog

from application.dtos.workflow_dtos import WorkflowStartedResponse
from domain.exceptions import AggregateNotFoundError

if TYPE_CHECKING:
    from uuid import UUID

    from application.ports.repositories.artifact_repository import ArtifactRepository
    from application.ports.repositories.page_read_models import PageReadModel
    from application.ports.repositories.page_repository import PageRepository
    from application.ports.workflow_orchestrator import WorkflowOrchestrator

log = structlog.get_logger(__name__)


class TriggerArtifactSummarizationUseCase:
    """Trigger the artifact summarization workflow when all pages are summarized.

    Called for every page that gets a summary. While two or more other pages have
    none this is a no-op and returns None — the next Page.SummaryCandidateUpdated
    event will re-check. With one missing the workflow starts but waits for it
    first: that page may have failed for good, and then no event would follow.
    """

    def __init__(
        self,
        artifact_repository: ArtifactRepository,
        page_repository: PageRepository,
        page_read_model: PageReadModel,
        workflow_orchestrator: WorkflowOrchestrator,
    ) -> None:
        self.artifact_repository = artifact_repository
        self.page_repository = page_repository
        self.page_read_model = page_read_model
        self.workflow_orchestrator = workflow_orchestrator

    async def execute(self, artifact_id: UUID, page_id: UUID) -> WorkflowStartedResponse | None:
        artifact = self.artifact_repository.get_by_id(artifact_id)

        total_pages = len(artifact.pages) if artifact.pages else 0
        if total_pages == 0:
            log.info(
                "trigger_artifact_summarization.no_pages",
                artifact_id=str(artifact_id),
            )
            return None

        # One read model query instead of N aggregate loads. The projector is a separate
        # process and may lag, so a page it shows without a summary is looked up in the
        # event store; two that really have none settle it, which keeps the loads few.
        # ``page_id`` has one: we are handling its SummaryCandidateUpdated event.
        summarized = await self.page_read_model.pages_with_summaries(artifact_id) | {page_id}
        missing = 0
        for pid in artifact.pages:
            if pid in summarized or self._has_summary(pid):
                continue
            missing += 1
            if missing > 1:
                log.debug(
                    "trigger_artifact_summarization.pages_not_ready",
                    artifact_id=str(artifact_id),
                    need=total_pages,
                )
                return None

        log.info(
            "trigger_artifact_summarization.ready",
            artifact_id=str(artifact_id),
            page_count=total_pages,
            missing=missing,
        )

        workflow_id = f"artifact-summarization-{artifact_id}"
        await self.workflow_orchestrator.start_artifact_summarization_workflow(
            artifact_id=artifact_id,
            wait_for_last_page=missing == 1,
        )
        return WorkflowStartedResponse(workflow_id=workflow_id)

    def _has_summary(self, page_id: UUID) -> bool:
        try:
            candidate = self.page_repository.get_by_id(page_id).summary_candidate
        except AggregateNotFoundError:
            return True  # deleted: there is nothing to wait for
        return bool(candidate and candidate.summary)
