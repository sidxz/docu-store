import asyncio
import contextlib
from uuid import UUID

import structlog
from returns.result import Failure, Result, Success

from application.dtos.embedding_dtos import (
    ArtifactDetailsDTO,
    EmbeddingDTO,
    RerankInfoDTO,
    SearchRequest,
    SearchResponse,
    SearchResultDTO,
)
from application.dtos.errors import AppError
from application.dtos.parsed_document import Block, ParsedDocument
from application.ports.blob_store import BlobStore
from application.ports.embedding_generator import EmbeddingGenerator
from application.ports.repositories.artifact_read_models import ArtifactReadModel
from application.ports.repositories.artifact_repository import ArtifactRepository
from application.ports.repositories.page_read_models import PageReadModel
from application.ports.repositories.page_repository import PageRepository
from application.ports.reranker import RerankDocument, Reranker
from application.ports.sparse_embedding_generator import SparseEmbeddingGenerator
from application.ports.text_chunker import TextChunker
from application.ports.vector_store import VectorStore
from application.services.llm_scope import UserLLMScope, workspace_scope
from application.use_cases.page_payload import build_page_payload, table_scope_candidates
from application.use_cases.storage_keys import parsed_document_key
from domain.exceptions import AggregateNotFoundError, LLMError, LLMNotConfiguredError
from domain.value_objects.embedding_metadata import EmbeddingMetadata, EmbeddingType
from domain.value_objects.source_class import SourceClass
from infrastructure.text_chunkers.block_aware_chunker import (
    chunk_blocks,
    chunk_payload,
    scope_table_entities,
)

logger = structlog.get_logger()

_PREVIEW_CHARS = 1000  # of page text returned per search hit


def build_chunk_context(
    artifact_title: str | None,
    page_index: int,
    tags: list[str] | None,
    page_summary: str | None,
) -> str:
    """Build a context prefix to prepend to a chunk.

    The prefix gives each chunk awareness of its parent document, improving
    retrieval for ambiguous passages like "IC50 was 2.3 uM".

    Module level, and shared with the rerankers rather than duplicated, because
    the two stages seeing the *same* passage is a correctness property and not
    merely DRY. While only the embedder used it, a chunk was indexed carrying its
    document identity and then rescored without it, so the reranker could not
    tell one deck's IC50 table from another deck's -- measured on the H8
    set-algebra questions with production sub-queries, that cost 87.8% against
    97.6% gold recall, and 4 against 9 of 10 questions fully answered. Any
    divergence here reintroduces the asymmetry silently.

    ``page_summary`` is supplied by the embedder and deliberately NOT by the
    rerankers: a cross-encoder's window is small enough that 200 characters of
    prose summary displaces table rows, and it measured slightly worse
    (128/129 gold against 127/129 across the 22 H8 questions).
    """
    parts = []
    if artifact_title:
        parts.append(f"Document: {artifact_title}")
    if tags:
        parts.append(f"Tags: {', '.join(tags[:10])}")
    parts.append(f"Page {page_index + 1}")
    if page_summary:
        parts.append(f"Summary: {page_summary[:200]}")
    return " | ".join(parts) + "\n\n" if parts else ""


def _rerank_doc_text(
    page_text: str, metadata: dict | None, artifact_title: str | None = None
) -> str:
    """Prepend document context, section breadcrumb and caption to a rerank doc.

    ``artifact_title`` is the identity :func:`build_chunk_context` put in front of
    the chunk at index time; without it the reranker scores a passage stripped of
    the document it belongs to. Applied only when a title is supplied, so a
    caller that cannot resolve one still gets exactly the old text.
    """
    prefix_parts: list[str] = []
    if metadata:
        section_path = metadata.get("section_path")
        if section_path:
            prefix_parts.append(" > ".join(section_path))
        caption = metadata.get("caption")
        if caption:
            prefix_parts.append(caption)
    body = " | ".join(prefix_parts) + "\n\n" + page_text if prefix_parts else page_text
    if not artifact_title:
        return body
    meta = metadata or {}
    return (
        build_chunk_context(artifact_title, meta.get("page_index") or 0, meta.get("tags"), None)
        + body
    )


class GeneratePageEmbeddingUseCase:
    """Use case for generating and storing page embeddings with chunking.

    This use case:
    1. Retrieves the page from the repository
    2. Chunks the page text into overlapping segments
    3. Generates embeddings for all chunks in a batch
    4. Stores all chunk embeddings in the vector store
    5. Updates the domain aggregate with embedding metadata
    """

    def __init__(
        self,
        page_repository: PageRepository,
        embedding_generator: EmbeddingGenerator,
        vector_store: VectorStore,
        text_chunker: TextChunker,
        sparse_embedding_generator: SparseEmbeddingGenerator | None = None,
        artifact_repository: ArtifactRepository | None = None,
        blob_store: BlobStore | None = None,
        llm_scope: UserLLMScope | None = None,
    ) -> None:
        self.page_repository = page_repository
        self.embedding_generator = embedding_generator
        self.vector_store = vector_store
        self.text_chunker = text_chunker
        self.sparse_embedding_generator = sparse_embedding_generator
        self.artifact_repository = artifact_repository
        self.blob_store = blob_store
        self.llm_scope = llm_scope

    def _load_page_blocks(
        self, workspace_id: UUID | None, artifact_id: UUID, page_index: int
    ) -> list[Block] | None:
        if self.blob_store is None:
            return None
        try:
            key = parsed_document_key(workspace_id, artifact_id)
            if not self.blob_store.exists(key):
                return None
            doc = ParsedDocument.model_validate_json(self.blob_store.get_bytes(key))
        except Exception:
            logger.warning("embedding.ir_read_failed", artifact_id=str(artifact_id))
            return None
        return [b for b in doc.blocks if b.source_page_index == page_index]

    async def execute(
        self,
        page_id: UUID,
        *,
        force_regenerate: bool = False,
        skip_sparse: bool = False,
    ) -> Result[EmbeddingDTO, AppError]:
        """Generate and store embeddings for a page (with chunking).

        Args:
            page_id: The ID of the page to generate embedding for
            force_regenerate: If True, regenerate even if embedding exists
            skip_sparse: If True, skip sparse embedding regeneration (useful when
                only the dense contextual prefix changed, e.g. after summarization)

        Returns:
            Result containing EmbeddingDTO on success or AppError on failure

        """
        try:
            logger.info("generate_page_embedding_start", page_id=str(page_id))

            # 1. Retrieve the page aggregate
            page = self.page_repository.get_by_id(page_id)

            # 2. Check if we should skip generation
            if not force_regenerate and page.text_embedding_metadata is not None:
                logger.info(
                    "embedding_already_exists",
                    page_id=str(page_id),
                    embedding_id=str(page.text_embedding_metadata.embedding_id),
                )
                return Success(
                    EmbeddingDTO(
                        embedding_id=page.text_embedding_metadata.embedding_id,
                        page_id=page_id,
                        artifact_id=page.artifact_id,
                        model_name=page.text_embedding_metadata.model_name,
                        dimensions=page.text_embedding_metadata.dimensions,
                        generated_at=page.text_embedding_metadata.generated_at.isoformat(),
                    ),
                )

            # 3. Ensure the page has text content
            if not page.text_mention or not page.text_mention.text:
                msg = f"Page {page_id} has no text content to embed"
                logger.warning("no_text_content", page_id=str(page_id))
                return Failure(AppError("validation", msg))

            # 4. Chunk — block-aware from the IR blob if available, else char fallback.
            from infrastructure.config import settings as _settings

            page_blocks = self._load_page_blocks(page.workspace_id, page.artifact_id, page.index)
            chunk_metadata: list[dict] | None = None
            if page_blocks:
                block_chunks = [
                    bc
                    for bc in chunk_blocks(page_blocks, max_chars=_settings.chunk_size)
                    if bc.text.strip()
                ]
                raw_chunk_texts = [bc.text for bc in block_chunks]
                chunk_metadata = [chunk_payload(bc) for bc in block_chunks]
                # Phase D: scope each TABLE chunk's tags to the entities in the
                # table's own text/caption/section, overriding the page-wide union
                # (upsert_metadata below) so a table isn't matched by an unrelated
                # target mentioned elsewhere on the page.
                if page.tag_mentions:
                    candidates = table_scope_candidates(page.tag_mentions)
                    for idx, bc in enumerate(block_chunks):
                        if bc.is_table:
                            local = bc.text + " " + " ".join(bc.section_path)
                            chunk_metadata[idx].update(
                                scope_table_entities(candidates, local),
                            )
                num_chunks = len(raw_chunk_texts)
            else:
                chunks = self.text_chunker.chunk_text(page.text_mention.text)
                raw_chunk_texts = [chunk.text for chunk in chunks]
                num_chunks = len(chunks)

            if not raw_chunk_texts:
                # block-aware produced nothing usable → char fallback
                chunks = self.text_chunker.chunk_text(page.text_mention.text)
                raw_chunk_texts = [chunk.text for chunk in chunks]
                chunk_metadata = None
                num_chunks = len(chunks)

            logger.info(
                "text_chunked",
                page_id=str(page_id),
                num_chunks=num_chunks,
                block_aware=chunk_metadata is not None,
                text_length=len(page.text_mention.text),
            )

            # 5. Build contextual chunk texts for embedding
            #    Raw chunk text is used for sparse (exact-term) and display.
            #    Contextual text (with doc title, tags, summary prefix) is used for dense embedding.

            # Loaded once for two consumers: the context prefix below, and the
            # provenance that goes into the Qdrant payload. Hoisted out of the
            # enrichment branch because the payload needs it either way -- which
            # costs one aggregate read per page only when enrichment is off.
            artifact = None
            if self.artifact_repository:
                with contextlib.suppress(AggregateNotFoundError):
                    artifact = self.artifact_repository.get_by_id(page.artifact_id)

            context_prefix = ""

            if self.artifact_repository and _settings.embedding_enable_context_enrichment:
                artifact_title = (
                    artifact.title_mention.title
                    if artifact is not None and artifact.title_mention
                    else None
                )

                tags = [tm.tag for tm in page.tag_mentions] if page.tag_mentions else None
                summary = page.summary_candidate.summary if page.summary_candidate else None

                context_prefix = build_chunk_context(
                    artifact_title=artifact_title,
                    page_index=page.index,
                    tags=tags,
                    page_summary=summary,
                )

            if context_prefix:
                contextual_texts = [context_prefix + text for text in raw_chunk_texts]
                logger.info("contextual_embedding", prefix_len=len(context_prefix))
            else:
                contextual_texts = raw_chunk_texts

            # Generate dense embeddings on contextual texts (the workspace's
            # model and key, when it embeds over an API)
            async with workspace_scope(self.llm_scope, page):
                embeddings = await self.embedding_generator.generate_batch_embeddings(
                    texts=contextual_texts,
                )

            # 5b. Generate sparse embeddings on raw texts (exact-term matching)
            # Skip when only the dense contextual prefix changed (e.g. re-embed after summary)
            sparse_embeddings = None
            if self.sparse_embedding_generator and not skip_sparse:
                sparse_embeddings = (
                    self.sparse_embedding_generator.generate_batch_sparse_embeddings(
                        raw_chunk_texts,
                    )
                )

            # 6. Store all chunk embeddings in vector store
            logger.info(
                "storing_chunk_embeddings",
                page_id=str(page_id),
                chunk_count=len(embeddings),
            )
            # A page whose artifact will not load is one of ours: literature
            # ingest writes the class at creation time.
            upsert_metadata = build_page_payload(
                page,
                artifact.source_class if artifact is not None else SourceClass.INTERNAL,
                artifact,
            )

            await self.vector_store.upsert_page_chunk_embeddings(
                page_id=page_id,
                artifact_id=page.artifact_id,
                embeddings=embeddings,
                page_index=page.index,
                chunk_count=num_chunks,
                metadata=upsert_metadata or None,
                sparse_embeddings=sparse_embeddings,
                chunk_metadata=chunk_metadata,
            )

            # 7. Update domain aggregate with metadata (using first embedding as reference)
            first_embedding = embeddings[0]
            embedding_metadata = EmbeddingMetadata(
                embedding_id=first_embedding.embedding_id,
                model_name=first_embedding.model_name,
                dimensions=first_embedding.dimensions,
                generated_at=first_embedding.generated_at,
                embedding_type=EmbeddingType.TEXT,
            )
            page.update_text_embedding_metadata(embedding_metadata)

            # 8. Save the updated aggregate (with new event)
            self.page_repository.save(page)

            logger.info(
                "generate_page_embedding_success",
                page_id=str(page_id),
                embedding_id=str(first_embedding.embedding_id),
                chunk_count=num_chunks,
            )

            return Success(
                EmbeddingDTO(
                    embedding_id=first_embedding.embedding_id,
                    page_id=page_id,
                    artifact_id=page.artifact_id,
                    model_name=first_embedding.model_name,
                    dimensions=first_embedding.dimensions,
                    generated_at=first_embedding.generated_at.isoformat(),
                ),
            )

        except AggregateNotFoundError as e:
            logger.warning("page_not_found", page_id=str(page_id), error=str(e))
            return Failure(AppError("not_found", f"Page not found: {e!s}"))
        except LLMError:
            raise  # typed provider failure: the activity decides retry vs fail
        except Exception as e:
            logger.exception(
                "generate_page_embedding_failed",
                page_id=str(page_id),
                error=str(e),
            )
            return Failure(
                AppError("internal_error", f"Failed to generate embedding: {e!s}"),
            )


class SearchSimilarPagesUseCase:
    """Use case for searching similar pages using vector similarity.

    This use case:
    1. Generates an embedding for the query text
    2. Searches the vector store for similar pages (hybrid if sparse generator available)
    3. Enriches results with data from read models (text preview, artifact details)
    """

    def __init__(
        self,
        embedding_generator: EmbeddingGenerator,
        vector_store: VectorStore,
        page_read_model: PageReadModel,
        artifact_read_model: ArtifactReadModel,
        sparse_embedding_generator: SparseEmbeddingGenerator | None = None,
        reranker: Reranker | None = None,
    ) -> None:
        self.embedding_generator = embedding_generator
        self.vector_store = vector_store
        self.page_read_model = page_read_model
        self.artifact_read_model = artifact_read_model
        self.sparse_embedding_generator = sparse_embedding_generator
        self.reranker = reranker

    async def execute(
        self,
        request: SearchRequest,
        workspace_id: UUID | None = None,
        allowed_artifact_ids: list[UUID] | None = None,
    ) -> Result[SearchResponse, AppError]:
        """Search for pages similar to the query text.

        Args:
            request: SearchRequest with query text and filters
            workspace_id: Optional workspace scope for multi-tenant filtering
            allowed_artifact_ids: Optional whitelist of accessible artifact IDs

        Returns:
            Result containing SearchResponse on success or AppError on failure

        """
        try:
            logger.info(
                "search_similar_pages_start",
                query_length=len(request.query_text),
                limit=request.limit,
            )

            # 1. Generate embedding for query text
            query_embedding = await self.embedding_generator.generate_text_embedding(
                text=request.query_text,
            )

            # 2. Search with server-side dedup — hybrid if sparse available
            filter_kwargs = dict(
                artifact_id_filter=request.artifact_id,
                score_threshold=request.score_threshold,
                allowed_artifact_ids=allowed_artifact_ids,
                workspace_id=workspace_id,
                tags=request.tags,
                entity_types=request.entity_types,
                tag_match_mode=request.tag_match_mode,
                block_types=request.block_types,
                section=request.section,
                is_table=request.is_table,
                is_figure=request.is_figure,
            )

            # Over-fetch if reranker is available (reranker needs more candidates)
            retrieval_limit = request.limit * 3 if self.reranker else request.limit

            if self.sparse_embedding_generator:
                sparse_query = self.sparse_embedding_generator.generate_sparse_embedding(
                    request.query_text,
                )
                search_results = await self.vector_store.search_hybrid_grouped(
                    dense_query=query_embedding,
                    sparse_query=sparse_query,
                    limit=retrieval_limit,
                    **filter_kwargs,
                )
            else:
                search_results = await self.vector_store.search_pages_grouped(
                    query_embedding=query_embedding,
                    limit=retrieval_limit,
                    **filter_kwargs,
                )

            # 2b. Rerank with cross-encoder if available
            rerank_info = None
            rerank_scores: dict[
                str, tuple[float | None, int | None]
            ] = {}  # page_id → (score, original_rank)

            if self.reranker and search_results:
                rerank_docs = []
                for r in search_results:
                    page = await self.page_read_model.get_page_by_id(
                        r.page_id, workspace_id=workspace_id
                    )
                    text = ""
                    if page and page.text_mention and page.text_mention.text:
                        text = page.text_mention.text[:2000]
                    if not text.strip():
                        continue  # skip empty pages — cross-encoder returns nan for empty text
                    doc_text = _rerank_doc_text(text, r.metadata)
                    rerank_docs.append(RerankDocument(id=str(r.page_id), text=doc_text))

                reranked = await asyncio.to_thread(
                    self.reranker.rerank,
                    query=request.query_text,
                    documents=rerank_docs,
                    top_k=request.limit,
                )

                # Build score/rank lookup and reorder
                rerank_scores = {r.id: (r.score, r.original_rank) for r in reranked}
                rerank_order = {r.id: i for i, r in enumerate(reranked)}
                search_results = sorted(
                    [r for r in search_results if str(r.page_id) in rerank_order],
                    key=lambda r: rerank_order[str(r.page_id)],
                )

                # Build diagnostics
                promotions = [r.original_rank - i for i, r in enumerate(reranked)]
                rerank_info = RerankInfoDTO(
                    reranker_model=self.reranker.model_name
                    if hasattr(self.reranker, "model_name")
                    else "unknown",
                    candidates_before=len(rerank_docs),
                    results_after=len(reranked),
                    top_promotion=max(promotions) if promotions else None,
                )

                logger.info(
                    "rerank_diagnostics",
                    candidates=len(rerank_docs),
                    returned=len(reranked),
                    top_promotion=rerank_info.top_promotion,
                    rank_changes=[
                        {
                            "page_id": r.id[:8],
                            "original": r.original_rank,
                            "new": i,
                            "score": round(r.score, 4) if r.score is not None else None,
                        }
                        for i, r in enumerate(reranked[:5])
                    ],
                )

            # 3. Enrich results with read model data
            result_dtos = []
            for result in search_results:
                # Fetch page details for text preview
                page = await self.page_read_model.get_page_by_id(
                    result.page_id, workspace_id=workspace_id
                )
                text_preview = None
                if page and page.text_mention and page.text_mention.text:
                    text_preview = page.text_mention.text[:_PREVIEW_CHARS]

                # Fetch artifact details
                artifact = await self.artifact_read_model.get_artifact_by_id(
                    result.artifact_id, workspace_id=workspace_id
                )
                if page is None or artifact is None:
                    continue  # a vector that outlasted its page
                artifact_name = artifact.source_filename

                # Build full artifact details if available
                artifact_details = None
                if artifact:
                    # Determine page count
                    page_count = 0
                    if artifact.pages:
                        page_count = (
                            len(artifact.pages)
                            if isinstance(artifact.pages, list)
                            else len(list(artifact.pages))
                        )

                    artifact_details = ArtifactDetailsDTO(
                        artifact_id=artifact.artifact_id,
                        source_uri=artifact.source_uri,
                        source_filename=artifact.source_filename,
                        artifact_type=str(artifact.artifact_type),
                        mime_type=str(artifact.mime_type),
                        page_count=page_count,
                        tags=[tm.tag for tm in artifact.tag_mentions]
                        if artifact.tag_mentions
                        else [],
                        summary=artifact.summary_candidate.summary
                        if artifact.summary_candidate
                        else None,
                        title=artifact.title_mention.title if artifact.title_mention else None,
                        authors=[am.name for am in artifact.author_mentions]
                        if artifact.author_mentions
                        else [],
                        presentation_date=artifact.presentation_date.date.isoformat()
                        if artifact.presentation_date
                        and hasattr(artifact.presentation_date.date, "isoformat")
                        else str(artifact.presentation_date.date)
                        if artifact.presentation_date
                        else None,
                    )

                # Attach rerank scores if available
                rr_score, rr_original = rerank_scores.get(str(result.page_id), (None, None))

                result_dto = SearchResultDTO(
                    page_id=result.page_id,
                    artifact_id=result.artifact_id,
                    page_index=result.page_index,
                    similarity_score=result.score,
                    rerank_score=rr_score,
                    original_rank=rr_original,
                    text_preview=text_preview,
                    artifact_name=artifact_name,
                    artifact_details=artifact_details,
                )
                result_dtos.append(result_dto)

            logger.info(
                "search_similar_pages_success",
                query_length=len(request.query_text),
                results_count=len(result_dtos),
            )

            return Success(
                SearchResponse(
                    query=request.query_text,
                    results=result_dtos,
                    total_results=len(result_dtos),
                    model_used=query_embedding.model_name,
                    rerank_info=rerank_info,
                ),
            )

        except LLMNotConfiguredError as e:
            return Failure(AppError("not_configured", str(e)))
        except Exception as e:
            logger.exception(
                "search_similar_pages_failed",
                query=request.query_text[:100],
                error=str(e),
            )
            return Failure(AppError("internal_error", f"Failed to search pages: {e!s}"))
