from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import structlog
from returns.result import Failure, Result, Success

from application.dtos.errors import AppError
from application.mappers.artifact_mappers import ArtifactMapper
from application.use_cases._guards import (
    handle_domain_errors,
    require_artifact_workspace,
    require_editor,
    require_page_workspace,
)
from application.use_cases.storage_keys import artifact_prefix
from domain.aggregates.artifact import Artifact
from domain.services.artifact_deletion_service import ArtifactDeletionService
from domain.value_objects.source_class import SourceClass

if TYPE_CHECKING:
    from uuid import UUID

    from application.dtos.artifact_dtos import ArtifactResponse, CreateArtifactRequest
    from application.ports.auth import AuthContext
    from application.ports.blob_store import BlobStore
    from application.ports.compound_vector_store import CompoundVectorStore
    from application.ports.external_event_publisher import ExternalEventPublisher
    from application.ports.permission_registrar import PermissionRegistrar
    from application.ports.repositories.artifact_repository import ArtifactRepository
    from application.ports.repositories.page_repository import PageRepository
    from application.ports.summary_vector_store import SummaryVectorStore
    from application.ports.vector_store import VectorStore
    from domain.value_objects.summary_candidate import SummaryCandidate

logger = structlog.get_logger()


class CreateArtifactUseCase:
    """Create a new artifact."""

    def __init__(
        self,
        artifact_repository: ArtifactRepository,
        external_event_publisher: ExternalEventPublisher | None = None,
    ) -> None:
        self.artifact_repository = artifact_repository
        self.external_event_publisher = external_event_publisher

    @handle_domain_errors
    async def execute(
        self,
        request: CreateArtifactRequest,
        auth: AuthContext | None = None,
        *,
        source_class: SourceClass = SourceClass.INTERNAL,
        licence: str | None = None,
        source_size_bytes: int | None = None,
    ) -> Result[ArtifactResponse, AppError]:
        """``source_class``/``licence`` are set by the ingest path, not the caller.

        They come from the saga, which got them from the fetch that established
        them. Defaulting to INTERNAL means an artifact created any other way is
        labelled as this workspace's own, which is the safe reading.
        ``source_size_bytes`` is the stored size the saga measured; it counts
        toward the workspace's storage limit, so it is never taken from a request.
        """
        require_editor(auth)

        artifact = Artifact.create(
            source_uri=request.source_uri,
            source_filename=request.source_filename,
            artifact_type=request.artifact_type,
            mime_type=request.mime_type,
            storage_location=request.storage_location,
            artifact_id=request.artifact_id,
            workspace_id=auth.workspace_id if auth else None,
            owner_id=auth.user_id if auth else None,
            source_class=source_class,
            licence=licence,
            source_size_bytes=source_size_bytes,
        )

        self.artifact_repository.save(artifact)

        result = ArtifactMapper.to_artifact_response(artifact)

        if self.external_event_publisher:
            await self.external_event_publisher.notify_artifact_created(result)

        return Success(result)


class AddPagesUseCase:
    """Add pages to an artifact."""

    def __init__(
        self,
        artifact_repository: ArtifactRepository,
        page_repository: PageRepository,
        external_event_publisher: ExternalEventPublisher | None = None,
    ) -> None:
        self.artifact_repository = artifact_repository
        self.page_repository = page_repository
        self.external_event_publisher = external_event_publisher

    @handle_domain_errors
    async def execute(
        self,
        artifact_id: UUID,
        page_ids: list[UUID],
        auth: AuthContext | None = None,
    ) -> Result[ArtifactResponse, AppError]:
        require_editor(auth)

        artifact = self.artifact_repository.get_by_id(artifact_id)
        require_artifact_workspace(auth, artifact)

        # Validate that all page IDs exist and their artifact_id matches
        for page_id in page_ids:
            page = self.page_repository.get_by_id(page_id)
            require_page_workspace(auth, page)
            if page.artifact_id != artifact_id:
                return Failure(
                    AppError(
                        "validation",
                        f"Page {page_id} does not belong to Artifact {artifact_id}",
                    ),
                )

        artifact.add_pages(page_ids)
        self.artifact_repository.save(artifact)

        result = ArtifactMapper.to_artifact_response(artifact)

        if self.external_event_publisher:
            await self.external_event_publisher.notify_artifact_updated(
                result,
                sub_type="PagesAdded",
            )

        return Success(result)


class RemovePagesUseCase:
    """Remove pages from an artifact."""

    def __init__(
        self,
        artifact_repository: ArtifactRepository,
        external_event_publisher: ExternalEventPublisher | None = None,
    ) -> None:
        self.artifact_repository = artifact_repository
        self.external_event_publisher = external_event_publisher

    @handle_domain_errors
    async def execute(
        self,
        artifact_id: UUID,
        page_ids: list[UUID],
        auth: AuthContext | None = None,
    ) -> Result[ArtifactResponse, AppError]:
        require_editor(auth)

        artifact = self.artifact_repository.get_by_id(artifact_id)
        require_artifact_workspace(auth, artifact)

        artifact.remove_pages(page_ids)
        self.artifact_repository.save(artifact)

        result = ArtifactMapper.to_artifact_response(artifact)

        if self.external_event_publisher:
            await self.external_event_publisher.notify_artifact_updated(
                result,
                sub_type="PagesRemoved",
            )

        return Success(result)


class UpdateSummaryCandidateUseCase:
    """Update summary candidate for an artifact."""

    def __init__(
        self,
        artifact_repository: ArtifactRepository,
        external_event_publisher: ExternalEventPublisher | None = None,
    ) -> None:
        self.artifact_repository = artifact_repository
        self.external_event_publisher = external_event_publisher

    @handle_domain_errors
    async def execute(
        self,
        artifact_id: UUID,
        summary_candidate: SummaryCandidate | None,
        auth: AuthContext | None = None,
    ) -> Result[ArtifactResponse, AppError]:
        require_editor(auth)

        artifact = self.artifact_repository.get_by_id(artifact_id)
        require_artifact_workspace(auth, artifact)

        artifact.update_summary_candidate(summary_candidate)
        self.artifact_repository.save(artifact)

        result = ArtifactMapper.to_artifact_response(artifact)

        if self.external_event_publisher:
            await self.external_event_publisher.notify_artifact_updated(
                result,
                sub_type="SummaryCandidateUpdated",
            )

        return Success(result)


class DeleteArtifactUseCase:
    """Delete an artifact and all its associated pages.

    After the event-sourced deletion, performs best-effort cleanup of
    secondary stores (vector DBs, blob storage).  Cleanup failures are
    logged but never fail the overall operation.
    """

    def __init__(
        self,
        artifact_repository: ArtifactRepository,
        page_repository: PageRepository,
        external_event_publisher: ExternalEventPublisher | None = None,
        vector_store: VectorStore | None = None,
        compound_vector_store: CompoundVectorStore | None = None,
        summary_vector_store: SummaryVectorStore | None = None,
        blob_store: BlobStore | None = None,
        permission_registrar: PermissionRegistrar | None = None,
    ) -> None:
        self.artifact_repository = artifact_repository
        self.page_repository = page_repository
        self.external_event_publisher = external_event_publisher
        self._vector_store = vector_store
        self._compound_vector_store = compound_vector_store
        self._summary_vector_store = summary_vector_store
        self._blob_store = blob_store
        self._permission_registrar = permission_registrar

    @handle_domain_errors
    async def execute(
        self,
        artifact_id: UUID,
        auth: AuthContext | None = None,
    ) -> Result[None, AppError]:
        require_editor(auth)

        artifact = self.artifact_repository.get_by_id(artifact_id)
        require_artifact_workspace(auth, artifact)

        page_ids = list(artifact.pages)
        workspace_id = artifact.workspace_id
        pages = [self.page_repository.get_by_id(pid) for pid in page_ids]

        ArtifactDeletionService.delete_artifact_with_pages(artifact, pages)

        for page in pages:
            self.page_repository.save(page)
        self.artifact_repository.save(artifact)

        if self.external_event_publisher:
            await self.external_event_publisher.notify_artifact_deleted(artifact_id)

        await self._cleanup_secondary_stores(artifact_id, page_ids, workspace_id)

        return Success(None)

    async def _cleanup_secondary_stores(
        self,
        artifact_id: UUID,
        page_ids: list[UUID],
        workspace_id: UUID | None,
    ) -> None:
        """Best-effort cleanup — errors are logged, never raised."""
        for page_id in page_ids:
            await cleanup_page_stores(
                page_id,
                self._vector_store,
                self._compound_vector_store,
                self._summary_vector_store,
            )
        await self._cleanup_artifact_stores(artifact_id, workspace_id)

        logger.info(
            "secondary_store_cleanup_complete",
            artifact_id=str(artifact_id),
            pages_cleaned=len(page_ids),
        )

    async def _cleanup_artifact_stores(
        self,
        artifact_id: UUID,
        workspace_id: UUID | None,
    ) -> None:
        """Best-effort cleanup of artifact-level stores."""
        await _safe_cleanup(
            self._summary_vector_store,
            "delete_artifact_summary",
            "artifact_summary_embedding",
            artifact_id=str(artifact_id),
            args=(artifact_id,),
        )
        # The whole folder: the upload plus every page image, render and parse
        # result made from it. Built inside the guard — artifact_prefix raises
        # without a workspace, and the delete events are already saved here.
        if self._blob_store and workspace_id:
            prefix = artifact_prefix(workspace_id, artifact_id)
            try:
                # A recursive delete on S3/Azure is many requests; keep it off the loop.
                await asyncio.to_thread(self._blob_store.delete_prefix, prefix)
            except Exception:
                logger.warning("cleanup_blob_failed", exc_info=True, prefix=prefix)
        await _safe_cleanup(
            self._permission_registrar,
            "deregister_resource",
            "permission",
            artifact_id=str(artifact_id),
            args=("artifact", artifact_id),
        )


async def cleanup_page_stores(
    page_id: UUID,
    vector_store: VectorStore | None,
    compound_vector_store: CompoundVectorStore | None,
    summary_vector_store: SummaryVectorStore | None,
) -> None:
    """Best-effort removal of everything search holds for one page."""
    for store, method_name, label in (
        (vector_store, "delete_page_embedding", "page_embedding"),
        (compound_vector_store, "delete_compound_embeddings_for_page", "compound_embedding"),
        (summary_vector_store, "delete_page_summary", "page_summary_embedding"),
    ):
        await _safe_cleanup(store, method_name, label, page_id=str(page_id), args=(page_id,))


async def _safe_cleanup(
    store: object | None,
    method_name: str,
    label: str,
    *,
    args: tuple = (),
    is_sync: bool = False,
    **log_kwargs: str,
) -> None:
    """Call *store.method_name(*args)* and swallow any exception."""
    if store is None:
        return
    try:
        result = getattr(store, method_name)(*args)
        if not is_sync:
            await result
    except Exception:
        logger.warning("cleanup_%s_failed", label, exc_info=True, **log_kwargs)
