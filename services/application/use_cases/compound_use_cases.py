from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING, NoReturn

import structlog
from returns.result import Failure, Result, Success

from application.dtos.errors import AppError
from application.mappers.page_mappers import PageMapper
from application.services.aggregate_commit import commit
from application.use_cases.storage_keys import cser_render_key, render_pdf_key
from domain.exceptions import AggregateNotFoundError, ConcurrencyError, ValidationError

if TYPE_CHECKING:
    from uuid import UUID

    from application.dtos.cser_dtos import CserCompoundResult
    from application.dtos.page_dtos import PageResponse
    from application.ports.cser_service import CserService
    from application.ports.external_event_publisher import ExternalEventPublisher
    from application.ports.repositories.artifact_repository import ArtifactRepository
    from application.ports.repositories.page_repository import PageRepository
    from application.ports.smiles_validator import SmilesValidator
    from domain.aggregates.page import Page

from domain.value_objects.compound_mention import CompoundMention

logger = structlog.get_logger()

_MODEL_NAME = "structflo-cser"


def _raise_deleted(page_id: UUID) -> NoReturn:
    msg = f"Page {page_id} is deleted"
    raise AggregateNotFoundError(msg)


class ExtractCompoundMentionsUseCase:
    """Run the CSER pipeline on a page image and persist extracted compounds.

    This use case:
    1. Loads the Page aggregate (to get artifact_id and page index)
    2. Loads the Artifact aggregate (to get the PDF storage key)
    3. Calls CserService to render the page and extract compound pairs
    4. Maps raw results to CompoundMention value objects (skipping any without SMILES)
    5. Updates the Page aggregate and persists it
    """

    def __init__(
        self,
        page_repository: PageRepository,
        artifact_repository: ArtifactRepository,
        cser_service: CserService,
        smiles_validator: SmilesValidator,
        external_event_publisher: ExternalEventPublisher | None = None,
    ) -> None:
        self.page_repository = page_repository
        self.artifact_repository = artifact_repository
        self.cser_service = cser_service
        self.smiles_validator = smiles_validator
        self.external_event_publisher = external_event_publisher

    def _map_to_compound_mention(self, result: CserCompoundResult) -> CompoundMention | None:
        """Map a raw CserCompoundResult to a CompoundMention value object.

        Returns None if the result has no SMILES (cannot construct a valid CompoundMention).
        Validates and canonicalizes the SMILES using the configured validator.
        """
        if not result.smiles or not result.smiles.strip():
            return None
        is_valid = self.smiles_validator.validate(result.smiles)
        canonical = self.smiles_validator.canonicalize(result.smiles) if is_valid else None
        return CompoundMention(
            smiles=result.smiles,
            canonical_smiles=canonical,
            is_smiles_valid=is_valid,
            extracted_id=result.label_text,
            confidence=result.match_confidence,
            date_extracted=datetime.now(UTC),
            model_name=_MODEL_NAME,
            structure_bbox=result.structure_bbox,
            label_bbox=result.label_bbox,
            structure_confidence=result.structure_confidence,
            label_confidence=result.label_confidence,
        )

    async def execute(  # noqa: PLR0911
        self, page_id: UUID
    ) -> Result[PageResponse, AppError]:
        try:
            logger.info("extract_compound_mentions_start", page_id=str(page_id))

            page = self.page_repository.get_by_id(page_id)
            if page.is_deleted:
                _raise_deleted(page_id)
            artifact = self.artifact_repository.get_by_id(page.artifact_id)

            render_key = cser_render_key(artifact.workspace_id, page.artifact_id, page.index)

            # The aggregate silently drops machine updates on a human-corrected
            # page (page.py:118). Check here too, so we don't pay for inference
            # whose result is discarded — and so a machine run can never
            # disturb coordinates a human owns. The render is still written:
            # the overlay and the training export need the image regardless.
            if "compound_mentions" in page.human_corrections:
                # CSER is blocking (seconds per page): in a thread, or it freezes
                # every activity and poller sharing the Temporal worker's loop.
                await asyncio.to_thread(
                    self.cser_service.render_page_only,
                    storage_key=render_pdf_key(artifact),
                    page_index=page.index,
                    render_key=render_key,
                )
                logger.info(
                    "extract_compound_mentions_skipped_human_corrected",
                    page_id=str(page_id),
                    render_key=render_key,
                )
                return Success(PageMapper.to_page_response(page))

            logger.info(
                "extract_compound_mentions_running_cser",
                page_id=str(page_id),
                artifact_id=str(artifact.id),
                page_index=page.index,
            )

            try:
                raw_results: list[CserCompoundResult] = await asyncio.to_thread(
                    self.cser_service.extract_compounds_from_pdf_page,
                    storage_key=render_pdf_key(artifact),
                    page_index=page.index,
                    render_key=render_key,
                )
            except TimeoutError as e:
                logger.warning(
                    "extract_compound_mentions_timeout", page_id=str(page_id), error=str(e)
                )
                return Failure(AppError("cser_timeout", str(e)))

            compound_mentions = [
                mention
                for result in raw_results
                if (mention := self._map_to_compound_mention(result)) is not None
            ]

            logger.info(
                "extract_compound_mentions_mapped",
                page_id=str(page_id),
                total_raw=len(raw_results),
                valid=len(compound_mentions),
            )

            # Reload right before the write: CSER above can run for minutes while
            # other enrichments save to the page stream, which left our copy stale.
            def apply_mentions(fresh_page: Page) -> bool:
                if fresh_page.is_deleted:
                    return False
                fresh_page.update_compound_mentions(compound_mentions)
                return True

            saved_page = commit(self.page_repository, page_id, apply_mentions)
            if saved_page is None:
                _raise_deleted(page_id)
            page = saved_page

            result = PageMapper.to_page_response(page)

            if self.external_event_publisher:
                # Already saved: failing here would run CSER again for the same result.
                try:
                    await self.external_event_publisher.notify_page_updated(
                        result,
                        sub_type="CompoundMentionsUpdated",
                    )
                except Exception as e:
                    logger.exception(
                        "extract_compound_mentions_publish_failed",
                        page_id=str(page_id),
                        error=str(e),
                    )

            logger.info("extract_compound_mentions_success", page_id=str(page_id))
            return Success(result)

        except AggregateNotFoundError as e:
            logger.warning(
                "extract_compound_mentions_not_found",
                page_id=str(page_id),
                error=str(e),
            )
            return Failure(AppError("not_found", str(e)))
        except ValidationError as e:
            logger.warning(
                "extract_compound_mentions_validation_error",
                page_id=str(page_id),
                error=str(e),
            )
            return Failure(AppError("validation", str(e)))
        except ConcurrencyError as e:
            logger.warning(
                "extract_compound_mentions_concurrency_error",
                page_id=str(page_id),
                error=str(e),
            )
            return Failure(AppError("concurrency", str(e)))
        except Exception as e:
            logger.exception(
                "extract_compound_mentions_unexpected_error",
                page_id=str(page_id),
                error=str(e),
            )
            return Failure(AppError("internal_error", f"Unexpected error: {e!s}"))
