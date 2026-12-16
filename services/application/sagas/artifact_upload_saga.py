from __future__ import annotations

import asyncio
import os
from typing import TYPE_CHECKING, BinaryIO

import structlog
from returns.result import Failure, Result, Success

from application.dtos.artifact_dtos import CreateArtifactRequest
from application.dtos.errors import AppError
from domain.value_objects.mime_type import MimeType

if TYPE_CHECKING:
    from uuid import UUID

    from application.dtos.artifact_dtos import ArtifactResponse
    from application.dtos.blob_dtos import UploadBlobRequest, UploadBlobResponse
    from application.ports.auth import AuthContext
    from application.ports.permission_registrar import PermissionRegistrar
    from application.use_cases.artifact_use_cases import CreateArtifactUseCase
    from application.use_cases.blob_use_cases import UploadBlobUseCase
    from application.use_cases.storage_limit_use_cases import CheckStorageQuotaUseCase

log = structlog.get_logger(__name__)


class ArtifactUploadSaga:
    """Orchestrates blob upload → artifact creation flow (async parse via Temporal)."""

    def __init__(
        self,
        upload_blob_use_case: UploadBlobUseCase,
        create_artifact_use_case: CreateArtifactUseCase,
        permission_registrar: PermissionRegistrar,
        storage_quota: CheckStorageQuotaUseCase | None = None,
    ) -> None:
        self.upload_blob = upload_blob_use_case
        self.create_artifact = create_artifact_use_case
        self.permission_registrar = permission_registrar
        self.storage_quota = storage_quota

    async def execute(
        self,
        stream: BinaryIO,
        upload_req: UploadBlobRequest,
        auth: AuthContext | None = None,
    ) -> Result[ArtifactResponse, AppError]:
        # Files live in their workspace's folder, so there is nowhere to put one
        # without a workspace.
        if auth is None or not auth.workspace_id:
            return Failure(AppError("validation", "Uploads need a workspace."))

        # Every caller hands over a seekable stream (Starlette's spooled upload,
        # BytesIO), so the size is known before anything is written.
        if self.storage_quota is not None:
            size = stream.seek(0, os.SEEK_END)
            stream.seek(0)
            quota = await self.storage_quota.execute(auth.workspace_id, size)
            if isinstance(quota, Failure):
                return quota

        # Step 1: Upload blob. Type detection and the blob write are blocking I/O,
        # so they run off the event loop.
        blob_result = await asyncio.to_thread(
            self.upload_blob.execute, stream, upload_req, auth.workspace_id
        )
        if isinstance(blob_result, Failure):
            return blob_result

        blob_response: UploadBlobResponse = blob_result.unwrap()

        artifact_id = blob_response.artifact_id

        # Step 2: Record who can see it, before the document exists. Duar denies
        # everyone a document it has no record of, the uploader included, so a
        # failure here fails the upload rather than leaving one nobody can open.
        try:
            await self.permission_registrar.register_resource(
                resource_type="artifact",
                resource_id=artifact_id,
                workspace_id=auth.workspace_id,
                owner_id=auth.user_id,
                visibility=upload_req.visibility,
            )
        except Exception:
            log.warning(
                "saga.permission_registration_failed",
                artifact_id=str(artifact_id),
                exc_info=True,
            )
            await self._discard(auth.workspace_id, artifact_id)
            return Failure(
                AppError(
                    "unavailable",
                    "Could not record who can see this document, so it was not uploaded. "
                    "Try again in a moment.",
                ),
            )

        # Step 3: Create artifact (parse triggered asynchronously via Artifact.Created event)
        create_artifact_request = CreateArtifactRequest(
            artifact_id=artifact_id,
            source_uri=blob_response.source_uri,
            source_filename=blob_response.filename,
            artifact_type=upload_req.artifact_type,
            mime_type=MimeType(blob_response.mime_type),
            storage_location=blob_response.storage_key,
        )

        artifact_result = await self.create_artifact.execute(
            create_artifact_request,
            auth=auth,
            source_class=upload_req.source_class,
            licence=upload_req.licence,
            source_size_bytes=blob_response.size_bytes,
        )
        if isinstance(artifact_result, Failure):
            await self._discard(auth.workspace_id, artifact_id)
            return artifact_result

        artifact_response = artifact_result.unwrap()

        # ponytail: pages intentionally empty — parse workflow fires on Artifact.Created
        return Success(artifact_response)

    async def _discard(self, workspace_id: UUID, artifact_id: UUID) -> None:
        """Undo the steps before the document existed. Best effort: nothing refers to them."""
        try:
            await self.permission_registrar.deregister_resource("artifact", artifact_id)
        except Exception:
            log.warning("saga.discard_permission_failed", artifact_id=str(artifact_id), exc_info=True)
        try:
            await asyncio.to_thread(self.upload_blob.discard, workspace_id, artifact_id)
        except Exception:
            log.warning("saga.discard_blob_failed", artifact_id=str(artifact_id), exc_info=True)
