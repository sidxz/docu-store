from uuid import UUID

import structlog
from duar_auth import RequestAuth
from fastapi import HTTPException, status
from lagom import Container
from returns.result import Failure

from application.dtos.artifact_dtos import ArtifactResponse
from application.dtos.errors import AppError
from application.dtos.page_dtos import PageResponse
from application.ports.repositories.artifact_read_models import ArtifactReadModel
from application.ports.repositories.page_read_models import PageReadModel

logger = structlog.get_logger()


def _map_app_error_to_http_exception(error: AppError) -> HTTPException:  # noqa: PLR0911 — one branch per error category, a dispatch table would be less readable
    """Map application layer errors to appropriate HTTP exceptions."""
    if error.category == "validation":
        return HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error.message,
        )
    if error.category == "not_found":
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=error.message,
        )
    if error.category == "forbidden":
        return HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=error.message,
        )
    if error.category == "unauthorized":
        return HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=error.message,
        )
    if error.category == "not_configured":
        # No key can serve this workspace's embedding model (self-serve).
        return HTTPException(
            status_code=status.HTTP_428_PRECONDITION_REQUIRED,
            detail=error.message,
        )
    if error.category == "conflict":
        # Distinct from "concurrency": nothing raced, the thing simply already
        # exists. Same status, but the two should not be read as one another.
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=error.message,
        )
    if error.category == "concurrency":
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=error.message,
        )
    if error.category == "rate_limited":
        return HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=error.message,
        )
    if error.category == "unavailable":
        # A service we depend on did not answer; the same request may work later.
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=error.message,
        )
    if error.category == "storage_full":
        # A plain 413, as the body-size middleware sends: the portal's uploader
        # shows `detail` for 4xx and retries 5xx.
        return HTTPException(status_code=413, detail=error.message)
    # Unknown error category
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Internal server error",
    )


def require_literature_enabled() -> None:
    """404 when LITERATURE_ENABLED is off, on every route that reaches the feature.

    404 rather than 403: a deployment that has not turned this on should look
    like one that never had it, so the flag is a deployment decision and not a
    permission the UI can ask about. Lives here because the chat surface reaches
    literature too -- gating only /literature left `mode="literature"` open.
    """
    from infrastructure.config import settings

    if not settings.literature_enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Literature search is not enabled on this deployment",
        )


async def get_allowed_artifact_ids(auth: RequestAuth) -> list[UUID] | None:
    """Get artifact IDs the user can access, or None for full access.

    None is only ever an explicit grant. An empty list means "no documents", and
    a lookup Duar did not answer is a 503: there is no safe list to fall back to.
    """
    try:
        ids, has_full_access = await auth.accessible("artifact", "view")
    except Exception as exc:
        logger.warning("permission_accessible_failed", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not check your document permissions. Try again in a moment.",
        ) from exc
    return None if has_full_access else ids


async def require_workspace_artifact(
    artifact_id: UUID,
    auth: RequestAuth,
    container: Container,
) -> ArtifactResponse:
    """Load artifact from read model, raise 404 if missing or wrong workspace."""
    repo = container[ArtifactReadModel]
    # Scope the query itself: a doc in another workspace (or with no workspace_id)
    # simply won't match, so it can't leak by knowing the id.
    artifact = await repo.get_artifact_by_id(artifact_id, workspace_id=auth.workspace_id)
    if artifact is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Artifact not found")
    return artifact


async def require_action(auth: RequestAuth, action: str) -> None:
    """Check workspace RBAC action, raise 403 if the user's roles don't grant it.

    Workspace admins/owners bypass, mirroring entity-level resolution (see
    Duar check_permission); without this, a fresh workspace has no role
    granting any action and every member would be locked out.
    """
    if auth.is_admin:
        return
    if not await auth.check_action(action):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"You do not have permission to perform this action ({action})",
        )


async def require_artifact_permission(
    artifact_id: UUID,
    auth: RequestAuth,
    action: str = "view",
) -> None:
    """Check entity-level permission on an artifact, raise 403 if denied."""
    allowed = await auth.can("artifact", artifact_id, action)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this artifact",
        )


async def require_page_permission(
    page: PageResponse,
    auth: RequestAuth,
    action: str = "view",
) -> None:
    """Check page permission via its parent artifact."""
    await require_artifact_permission(page.artifact_id, auth, action)


async def require_workspace_page(
    page_id: UUID,
    auth: RequestAuth,
    container: Container,
) -> PageResponse:
    """Load page from read model, raise 404 if missing or wrong workspace."""
    repo = container[PageReadModel]
    page = await repo.get_page_by_id(page_id, workspace_id=auth.workspace_id)
    if page is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Page not found")
    return page


async def ensure_within_quota(auth: RequestAuth, container: Container) -> None:
    """Pre-flight monthly token quota gate (chat send + upload/create).

    Admins are exempt. Raises 429 with a human-readable detail when the
    caller is over their effective monthly limit; the check itself fails
    open on infrastructure errors (see CheckTokenQuotaUseCase).
    """
    if auth.is_admin:
        return
    from application.use_cases.token_limit_use_cases import CheckTokenQuotaUseCase

    result = await container[CheckTokenQuotaUseCase].execute(auth.workspace_id, auth.user_id)
    if isinstance(result, Failure):
        raise _map_app_error_to_http_exception(result.failure())


LLM_NOT_CONFIGURED_DETAIL = (
    "Add an LLM provider in Settings → AI Provider before uploading or chatting."
)
LLM_NOT_CONFIGURED_MEMBER_DETAIL = (
    "This workspace has no AI provider yet. Ask a workspace admin to connect one."
)


async def ensure_llm_configured(auth: RequestAuth, container: Container) -> None:
    """Pre-flight BYO-key gate (chat send + upload/create).

    Raises 428 before any blob write or event when the workspace has no LLM to
    bill, or no key for its embedding model. No-op when USER_LLM_KEYS_ENABLED is
    off; the LLM half is skipped when the env defaults can serve the call. 428, not 409 — the chat client treats 409 on send as "a run is
    already active → reattach".
    """
    from application.ports.user_llm_config import UserLLMConfigStore
    from application.services.llm_scope import UserLLMScope
    from infrastructure.config import Settings
    from infrastructure.llm.factory import server_llm_available

    settings = container[Settings]
    if not settings.user_llm_keys_enabled:
        return
    # A workspace that embeds over an API needs one of its keys to serve that
    # model — for its uploads and for every chat retrieval.
    embedding = await container[UserLLMScope].embedding_spec(auth.workspace_id)
    if embedding is not None and embedding.missing_key_message:
        raise HTTPException(
            status_code=status.HTTP_428_PRECONDITION_REQUIRED,
            detail=embedding.missing_key_message,
        )
    if server_llm_available(settings):
        return
    store = container[UserLLMConfigStore]
    if await store.get_entry(auth.workspace_id) is not None:
        return
    raise HTTPException(
        status_code=status.HTTP_428_PRECONDITION_REQUIRED,
        detail=LLM_NOT_CONFIGURED_DETAIL if auth.is_admin else LLM_NOT_CONFIGURED_MEMBER_DETAIL,
    )


TERMS_NOT_ACCEPTED_DETAIL = (
    "Review and accept the Terms of Use and Privacy Policy before uploading."
)


async def ensure_terms_accepted(auth: RequestAuth, container: Container) -> None:
    """Pre-flight Terms/Privacy gate for the public edition (upload/create).

    The portal gates this in the UI too, but the UI gate only stops honest
    callers — this is what actually holds, and it sits on upload because that
    is where the "you have the rights to this document" warranty bites.
    No-op when self-serve is off: internal and consortium deployments are
    covered by their own agreements.
    """
    from application.ports.repositories.terms_acceptance_store import TermsAcceptanceStore
    from infrastructure.config import Settings

    settings = container[Settings]
    if not settings.self_serve_enabled:
        return
    accepted = await container[TermsAcceptanceStore].get_acceptance(auth.user_id)
    if accepted is not None and accepted.version == settings.terms_version:
        return
    raise HTTPException(
        status_code=status.HTTP_451_UNAVAILABLE_FOR_LEGAL_REASONS,
        detail=TERMS_NOT_ACCEPTED_DETAIL,
    )
