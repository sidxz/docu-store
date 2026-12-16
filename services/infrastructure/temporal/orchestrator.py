"""Temporal implementation of the WorkflowOrchestrator port.

This is the infrastructure layer implementation that knows about Temporal.
The domain and application layers only depend on the WorkflowOrchestrator port.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import structlog
from temporalio.client import Client, WorkflowFailureError
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from uuid import UUID

from application.dtos.workflow_dtos import TemporalWorkflowInfo
from application.ports.workflow_orchestrator import WorkflowOrchestrator
from infrastructure.config import settings
from infrastructure.temporal.workflows.rerun import TRIGGERED_AGAIN

logger = structlog.get_logger()


# Every workflow the pipeline runs for one artifact, keyed by a stable name.
# Patterns mirror the workflow_id built by the start_* methods below.
ARTIFACT_WORKFLOW_IDS = {
    "parse": "artifact-parse-{id}",
    "doc_metadata": "doc-metadata-{id}",
    "tag_aggregation": "artifact-tag-aggregation-{id}",
    "artifact_summarization": "artifact-summarization-{id}",
    "artifact_summary_embedding": "artifact-summary-embedding-{id}",
    # Automatic once all page summaries exist (pipeline_worker); the
    # batch-reembed-smiles / -summaries variants are admin bulk tools, not pipeline.
    "batch_reembed": "batch-reembed-{id}",
}
PAGE_WORKFLOW_IDS = {
    "ner": "ner-extraction-{id}",
    "page_summarization": "page-summarization-{id}",
    "page_summary_embedding": "page-summary-embedding-{id}",
    "embedding": "embedding-{id}",
    "compound_extraction": "compound-extraction-{id}",
    "smiles_embedding": "smiles-embedding-{id}",
    "reconcile_compound_labels": "reconcile-compound-labels-{id}",
}


def pipeline_workflow_ids(artifact_id: UUID, page_ids: list[UUID]) -> dict[str, str]:
    """Name -> Temporal workflow id for everything the pipeline runs on an artifact."""
    ids = {name: pat.format(id=artifact_id) for name, pat in ARTIFACT_WORKFLOW_IDS.items()}
    for page_id in page_ids:
        ids.update(
            {
                f"{name}:{page_id}": pat.format(id=page_id)
                for name, pat in PAGE_WORKFLOW_IDS.items()
            },
        )
    return ids


class TemporalWorkflowOrchestrator(WorkflowOrchestrator):
    """Orchestrates artifact processing pipelines using Temporal.

    Responsibilities:
    - Connect to Temporal server
    - Start workflows with appropriate IDs
    - Handle workflow lifecycle
    """

    def __init__(self, client: Client | None = None) -> None:
        """Initialize the Temporal orchestrator.

        Args:
            client: Temporal client. If None, will be initialized on first use.

        """
        self._client = client
        # Set by CachingWorkflowOrchestrator: Temporal reuses workflow ids on re-run,
        # so the status cache must forget an id the moment it is started again.
        self.on_workflow_started: Callable[[str], Awaitable[None]] | None = None
        self._initialized = client is not None

    async def _ensure_client(self) -> None:
        """Lazy-initialize Temporal client on first use."""
        if not self._initialized:
            self._client = await Client.connect(settings.temporal_address)
            self._initialized = True

    async def start_embedding_workflow(
        self,
        page_id: UUID,
        *,
        skip_sparse: bool = False,
    ) -> None:
        """Start the embedding generation workflow for a page.

        Args:
            page_id: Unique identifier of the page to generate embeddings for
            skip_sparse: If True, skip sparse embedding regeneration

        """
        await self._ensure_client()

        workflow_id = f"embedding-{page_id}"
        input_data = {"page_id": str(page_id), "skip_sparse": skip_sparse}

        try:
            await self._start_workflow(
                "GeneratePageEmbeddingWorkflow",
                input_data,
                id=workflow_id,
                task_queue="artifact_processing",  # Same queue as other workflows
            )
            logger.info("embedding_workflow_started", page_id=str(page_id), skip_sparse=skip_sparse)
        except WorkflowAlreadyStartedError:
            logger.info("workflow_already_running", workflow_id=workflow_id)
        except Exception as e:
            logger.exception(
                "failed_to_start_embedding_workflow",
                page_id=str(page_id),
                error=str(e),
            )

    async def start_compound_extraction_workflow(
        self,
        page_id: UUID,
    ) -> None:
        """Start the compound extraction workflow for a page.

        Args:
            page_id: Unique identifier of the page to extract compounds from

        """
        await self._ensure_client()

        workflow_id = f"compound-extraction-{page_id}"

        try:
            await self._start_workflow(
                "ExtractCompoundMentionsWorkflow",
                str(page_id),
                id=workflow_id,
                task_queue="artifact_processing",
            )
            logger.info("compound_extraction_workflow_started", page_id=str(page_id))
        except WorkflowAlreadyStartedError:
            logger.info("workflow_already_running", workflow_id=workflow_id)
        except Exception as e:
            logger.exception(
                "failed_to_start_compound_extraction_workflow",
                page_id=str(page_id),
                error=str(e),
            )

    async def start_smiles_embedding_workflow(
        self,
        page_id: UUID,
    ) -> None:
        """Start the SMILES embedding workflow for a page."""
        await self._ensure_client()

        workflow_id = f"smiles-embedding-{page_id}"

        try:
            await self._start_workflow(
                "EmbedCompoundSmilesWorkflow",
                str(page_id),
                id=workflow_id,
                rerun_if_running=True,
                task_queue="artifact_processing",
            )
            logger.info("smiles_embedding_workflow_started", page_id=str(page_id))
        except Exception as e:
            logger.exception(
                "failed_to_start_smiles_embedding_workflow",
                page_id=str(page_id),
                error=str(e),
            )

    async def start_reconcile_compound_labels_workflow(
        self,
        page_id: UUID,
    ) -> None:
        """Start the compound-label reconciliation workflow for a page."""
        from temporalio.common import WorkflowIDReusePolicy

        await self._ensure_client()

        workflow_id = f"reconcile-compound-labels-{page_id}"

        try:
            await self._start_workflow(
                "ReconcileCompoundLabelsWorkflow",
                str(page_id),
                id=workflow_id,
                rerun_if_running=True,
                task_queue="artifact_processing",
                id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE,
            )
            logger.info("reconcile_compound_labels_workflow_started", page_id=str(page_id))
        except Exception as e:
            logger.exception(
                "failed_to_start_reconcile_compound_labels_workflow",
                page_id=str(page_id),
                error=str(e),
            )

    async def start_page_summarization_workflow(
        self,
        page_id: UUID,
    ) -> None:
        """Start the LLM summarization workflow for a page."""
        await self._ensure_client()

        workflow_id = f"page-summarization-{page_id}"

        try:
            await self._start_workflow(
                "PageSummarizationWorkflow",
                str(page_id),
                id=workflow_id,
                task_queue=settings.temporal_llm_task_queue,
            )
            logger.info("page_summarization_workflow_started", page_id=str(page_id))
        except WorkflowAlreadyStartedError:
            logger.info("workflow_already_running", workflow_id=workflow_id)
        except Exception as e:
            logger.exception(
                "failed_to_start_page_summarization_workflow",
                page_id=str(page_id),
                error=str(e),
            )

    async def start_artifact_summarization_workflow(
        self,
        artifact_id: UUID,
        *,
        wait_for_last_page: bool = False,
    ) -> None:
        """Start the artifact summarization workflow.

        Uses ALLOW_DUPLICATE id-reuse policy so re-triggering after a page
        re-summarization always produces a fresh run.
        """
        await self._ensure_client()

        from temporalio.common import WorkflowIDReusePolicy

        workflow_id = f"artifact-summarization-{artifact_id}"

        try:
            await self._start_workflow(
                "ArtifactSummarizationWorkflow",
                args=[str(artifact_id), wait_for_last_page],
                id=workflow_id,
                rerun_if_running=True,
                task_queue=settings.temporal_llm_task_queue,
                id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE,
            )
            logger.info("artifact_summarization_workflow_started", artifact_id=str(artifact_id))
        except Exception as e:
            logger.exception(
                "failed_to_start_artifact_summarization_workflow",
                artifact_id=str(artifact_id),
                error=str(e),
            )

    async def start_page_summary_embedding_workflow(
        self,
        page_id: UUID,
    ) -> None:
        """Start the page summary embedding workflow."""
        await self._ensure_client()

        workflow_id = f"page-summary-embedding-{page_id}"

        try:
            await self._start_workflow(
                "PageSummaryEmbeddingWorkflow",
                str(page_id),
                id=workflow_id,
                rerun_if_running=True,
                task_queue="artifact_processing",
            )
            logger.info("page_summary_embedding_workflow_started", page_id=str(page_id))
        except Exception as e:
            logger.exception(
                "failed_to_start_page_summary_embedding_workflow",
                page_id=str(page_id),
                error=str(e),
            )

    async def start_artifact_summary_embedding_workflow(
        self,
        artifact_id: UUID,
    ) -> None:
        """Start the artifact summary embedding workflow."""
        await self._ensure_client()

        from temporalio.common import WorkflowIDReusePolicy

        workflow_id = f"artifact-summary-embedding-{artifact_id}"

        try:
            await self._start_workflow(
                "ArtifactSummaryEmbeddingWorkflow",
                str(artifact_id),
                id=workflow_id,
                rerun_if_running=True,
                task_queue="artifact_processing",
                id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE,
            )
            logger.info("artifact_summary_embedding_workflow_started", artifact_id=str(artifact_id))
        except Exception as e:
            logger.exception(
                "failed_to_start_artifact_summary_embedding_workflow",
                artifact_id=str(artifact_id),
                error=str(e),
            )

    async def start_doc_metadata_extraction_workflow(
        self,
        artifact_id: UUID,
        page_id: UUID,
    ) -> None:
        """Start the document metadata extraction workflow."""
        await self._ensure_client()

        from temporalio.common import WorkflowIDReusePolicy

        workflow_id = f"doc-metadata-{artifact_id}"

        try:
            await self._start_workflow(
                "DocumentMetadataExtractionWorkflow",
                args=[str(artifact_id), str(page_id)],
                id=workflow_id,
                task_queue=settings.temporal_llm_task_queue,
                id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE,
            )
            logger.info(
                "doc_metadata_extraction_workflow_started",
                artifact_id=str(artifact_id),
                page_id=str(page_id),
            )
        except WorkflowAlreadyStartedError:
            logger.info("workflow_already_running", workflow_id=workflow_id)
        except Exception as e:
            logger.exception(
                "failed_to_start_doc_metadata_extraction_workflow",
                artifact_id=str(artifact_id),
                page_id=str(page_id),
                error=str(e),
            )

    async def start_ner_extraction_workflow(self, page_id: UUID) -> None:
        """Start the NER entity extraction workflow for a page."""
        await self._ensure_client()

        from temporalio.common import WorkflowIDReusePolicy

        workflow_id = f"ner-extraction-{page_id}"

        try:
            await self._start_workflow(
                "NERExtractionWorkflow",
                str(page_id),
                id=workflow_id,
                task_queue=settings.temporal_llm_task_queue,
                id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE,
            )
            logger.info("ner_extraction_workflow_started", page_id=str(page_id))
        except WorkflowAlreadyStartedError:
            logger.info("workflow_already_running", workflow_id=workflow_id)
        except Exception as e:
            logger.exception(
                "failed_to_start_ner_extraction_workflow",
                page_id=str(page_id),
                error=str(e),
            )

    async def start_artifact_tag_aggregation_workflow(self, artifact_id: UUID) -> None:
        """Aggregate NER tags from all pages of an artifact."""
        await self._ensure_client()

        from temporalio.common import WorkflowIDReusePolicy

        workflow_id = f"artifact-tag-aggregation-{artifact_id}"

        try:
            await self._start_workflow(
                "ArtifactTagAggregationWorkflow",
                str(artifact_id),
                id=workflow_id,
                rerun_if_running=True,
                task_queue="artifact_processing",
                id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE,
            )
            logger.info("artifact_tag_aggregation_workflow_started", artifact_id=str(artifact_id))
        except Exception as e:
            logger.exception(
                "failed_to_start_artifact_tag_aggregation_workflow",
                artifact_id=str(artifact_id),
                error=str(e),
            )

    async def start_batch_reembed_workflow(
        self,
        artifact_id: UUID,
    ) -> bool:
        """Start the batch re-embed workflow for an artifact."""
        await self._ensure_client()

        from temporalio.common import WorkflowIDReusePolicy

        workflow_id = f"batch-reembed-{artifact_id}"

        try:
            await self._start_workflow(
                "BatchReEmbedArtifactPagesWorkflow",
                str(artifact_id),
                id=workflow_id,
                rerun_if_running=True,
                task_queue="artifact_processing",
                id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE,
            )
            logger.info(
                "batch_reembed_workflow_started",
                artifact_id=str(artifact_id),
            )
            return True
        except Exception as e:
            logger.exception(
                "failed_to_start_batch_reembed_workflow",
                artifact_id=str(artifact_id),
                error=str(e),
            )
            return False

    async def start_artifact_parse_workflow(
        self,
        artifact_id: UUID,
    ) -> None:
        """Start the durable parse workflow for an artifact."""
        await self._ensure_client()

        workflow_id = f"artifact-parse-{artifact_id}"

        try:
            await self._start_workflow(
                "ParseArtifactWorkflow",
                str(artifact_id),
                id=workflow_id,
                task_queue="artifact_processing",
            )
            logger.info("artifact_parse_workflow_started", artifact_id=str(artifact_id))
        except WorkflowAlreadyStartedError:
            logger.info("workflow_already_running", workflow_id=workflow_id)
        except Exception as e:
            logger.exception(
                "failed_to_start_artifact_parse_workflow",
                artifact_id=str(artifact_id),
                error=str(e),
            )

    async def start_batch_reembed_smiles_workflow(
        self,
        artifact_id: UUID,
    ) -> bool:
        """Start the batch SMILES re-embed workflow for an artifact."""
        await self._ensure_client()

        from temporalio.common import WorkflowIDReusePolicy

        workflow_id = f"batch-reembed-smiles-{artifact_id}"

        try:
            await self._start_workflow(
                "BatchReEmbedSmilesWorkflow",
                str(artifact_id),
                id=workflow_id,
                task_queue="artifact_processing",
                id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE,
            )
            logger.info(
                "batch_reembed_smiles_workflow_started",
                artifact_id=str(artifact_id),
            )
            return True
        except WorkflowAlreadyStartedError:
            logger.info("workflow_already_running", workflow_id=workflow_id)
            return False
        except Exception as e:
            logger.exception(
                "failed_to_start_batch_reembed_smiles_workflow",
                artifact_id=str(artifact_id),
                error=str(e),
            )
            return False

    async def start_batch_reembed_summaries_workflow(
        self,
        artifact_id: UUID,
    ) -> bool:
        """Start the batch summaries re-embed workflow for an artifact."""
        await self._ensure_client()

        from temporalio.common import WorkflowIDReusePolicy

        workflow_id = f"batch-reembed-summaries-{artifact_id}"

        try:
            await self._start_workflow(
                "BatchReEmbedSummariesWorkflow",
                str(artifact_id),
                id=workflow_id,
                task_queue="artifact_processing",
                id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE,
            )
            logger.info(
                "batch_reembed_summaries_workflow_started",
                artifact_id=str(artifact_id),
            )
            return True
        except WorkflowAlreadyStartedError:
            logger.info("workflow_already_running", workflow_id=workflow_id)
            return False
        except Exception as e:
            logger.exception(
                "failed_to_start_batch_reembed_summaries_workflow",
                artifact_id=str(artifact_id),
                error=str(e),
            )
            return False

    async def get_page_workflow_statuses(
        self,
        page_id: UUID,
    ) -> dict[str, TemporalWorkflowInfo]:
        """Query Temporal for the status of all workflows associated with a page."""
        await self._ensure_client()
        workflow_ids = {
            "embedding": f"embedding-{page_id}",
            "compound_extraction": f"compound-extraction-{page_id}",
            "smiles_embedding": f"smiles-embedding-{page_id}",
            "page_summarization": f"page-summarization-{page_id}",
            "page_summary_embedding": f"page-summary-embedding-{page_id}",
            "ner_extraction": f"ner-extraction-{page_id}",
        }
        return await self._query_workflow_statuses(workflow_ids)

    async def get_artifact_workflow_statuses(
        self,
        artifact_id: UUID,
    ) -> dict[str, TemporalWorkflowInfo]:
        """Query Temporal for the status of all workflows associated with an artifact."""
        await self._ensure_client()
        workflow_ids = {
            "artifact_processing": str(artifact_id),
            "artifact_summarization": f"artifact-summarization-{artifact_id}",
            "artifact_summary_embedding": f"artifact-summary-embedding-{artifact_id}",
            "doc_metadata_extraction": f"doc-metadata-{artifact_id}",
        }
        return await self._query_workflow_statuses(workflow_ids)

    async def get_workflow_statuses(
        self,
        workflow_ids: dict[str, str],
    ) -> dict[str, TemporalWorkflowInfo]:
        """Describe arbitrary workflows (name -> id)."""
        await self._ensure_client()
        return await self._query_workflow_statuses(workflow_ids)

    async def get_workflow_failure(self, workflow_id: str, run_id: str | None = None) -> str | None:
        """Why a closed workflow run failed (its innermost error message), else None.

        Pass the ``run_id`` that was described as closed: ``result()`` waits on a
        running run, and without it a restart in between would be the one read.
        """
        await self._ensure_client()
        try:
            handle = self._client.get_workflow_handle(workflow_id, run_id=run_id)
            await handle.result(follow_runs=False)
        except WorkflowFailureError as e:
            error: BaseException = e
            while error.__cause__ is not None:
                error = error.__cause__
            return getattr(error, "message", None) or str(error)
        except Exception:
            logger.warning("failed_to_fetch_workflow_failure", workflow_id=workflow_id)
        return None

    async def get_artifact_pipeline_statuses(
        self,
        artifact_id: UUID,
        page_ids: list[UUID],
    ) -> dict[str, TemporalWorkflowInfo]:
        return await self.get_workflow_statuses(pipeline_workflow_ids(artifact_id, page_ids))

    async def _start_workflow(
        self,
        *args: Any,
        id: str,  # noqa: A002 — mirrors temporalio's kwarg
        rerun_if_running: bool = False,
        **kwargs: Any,
    ) -> None:
        """Every workflow start funnels through here so a subscriber (the status
        cache) learns which id was just (re)started.

        ``rerun_if_running`` is for workflows built on ``RerunIfTriggered``: one that
        is already running is told to go round again instead of raising.
        """
        while True:
            try:
                await self._client.start_workflow(*args, id=id, **kwargs)
                break
            except WorkflowAlreadyStartedError:
                if not rerun_if_running:
                    raise
            try:
                await self._client.get_workflow_handle(id).signal(TRIGGERED_AGAIN)
            except RPCError as e:
                if e.status != RPCStatusCode.NOT_FOUND:
                    raise
                continue  # it finished in between, so it can be started
            logger.info("workflow_rerun_requested", workflow_id=id)
            return
        if self.on_workflow_started is not None:
            await self.on_workflow_started(id)

    async def _query_workflow_statuses(
        self,
        workflow_ids: dict[str, str],
    ) -> dict[str, TemporalWorkflowInfo]:
        """Query Temporal handles for each workflow ID and return status info."""
        results: dict[str, TemporalWorkflowInfo] = {}
        for name, wf_id in workflow_ids.items():
            try:
                handle = self._client.get_workflow_handle(wf_id)
                desc = await handle.describe()
                results[name] = TemporalWorkflowInfo(
                    workflow_id=wf_id,
                    status=desc.status.name if desc.status else "UNKNOWN",
                    run_id=desc.run_id,
                    started_at=desc.start_time,
                    closed_at=desc.close_time,
                )
            except RPCError as e:
                if e.status == RPCStatusCode.NOT_FOUND:
                    results[name] = TemporalWorkflowInfo(workflow_id=wf_id, status="NOT_FOUND")
                    continue
                # An outage is not "never ran": callers read NOT_FOUND as finished.
                logger.warning("failed_to_query_workflow_status", workflow_id=wf_id, error=str(e))
                results[name] = TemporalWorkflowInfo(workflow_id=wf_id, status="UNKNOWN")
            except Exception as e:
                logger.warning(
                    "failed_to_query_workflow_status",
                    workflow_id=wf_id,
                    error=str(e),
                )
                results[name] = TemporalWorkflowInfo(
                    workflow_id=wf_id,
                    status="UNKNOWN",
                )
        return results
