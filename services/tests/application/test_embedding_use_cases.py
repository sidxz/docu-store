"""Tests for embedding use cases."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from returns.result import Failure, Success

from application.dtos.embedding_dtos import SearchRequest
from application.dtos.parsed_document import Block, ParsedDocument
from application.ports.vector_store import PageSearchResult
from application.use_cases.embedding_use_cases import (
    GeneratePageEmbeddingUseCase,
    SearchSimilarPagesUseCase,
)
from domain.aggregates.artifact import Artifact
from domain.aggregates.page import Page
from domain.value_objects.artifact_type import ArtifactType
from domain.value_objects.embedding_metadata import EmbeddingMetadata
from domain.value_objects.mime_type import MimeType
from domain.value_objects.source_class import SourceClass
from domain.value_objects.tag_mention import TagMention
from domain.value_objects.text_mention import TextMention
from tests.mocks import (
    MockArtifactReadModel,
    MockArtifactRepository,
    MockEmbeddingGenerator,
    MockPageReadModel,
    MockPageRepository,
    MockTextChunker,
    MockVectorStore,
    make_embedding,
)


WS = uuid4()


def _page_with_text(text: str) -> Page:
    page = Page.create(name="Test Page", artifact_id=uuid4(), index=0, workspace_id=WS)
    page.update_text_mention(TextMention(text=text))
    return page


def _page_with_embedding(text: str) -> Page:
    page = _page_with_text(text)
    emb = make_embedding()
    from datetime import UTC, datetime

    meta = EmbeddingMetadata(
        embedding_id=emb.embedding_id,
        model_name=emb.model_name,
        dimensions=emb.dimensions,
        generated_at=datetime.now(UTC),
        embedding_type="text",
    )
    page.update_text_embedding_metadata(meta)
    return page


class TestGeneratePageEmbeddingUseCase:
    @pytest.mark.asyncio
    async def test_success_generates_and_stores_chunks(self) -> None:
        page = _page_with_text("A" * 200)
        repo = MockPageRepository()
        repo.pages[page.id] = page

        generator = MockEmbeddingGenerator()
        vector_store = MockVectorStore()
        chunker = MockTextChunker(num_chunks=2)

        use_case = GeneratePageEmbeddingUseCase(repo, generator, vector_store, chunker)
        result = await use_case.execute(page.id)

        assert isinstance(result, Success)
        dto = result.unwrap()
        assert dto.page_id == page.id
        assert dto.artifact_id == page.artifact_id

        assert len(chunker.chunk_calls) == 1
        assert len(generator.generate_batch_calls) == 1
        assert len(generator.generate_batch_calls[0]) == 2  # 2 chunks
        assert len(vector_store.upsert_chunk_calls) == 1
        assert repo.save_called

    @pytest.mark.asyncio
    async def test_skips_if_embedding_already_exists(self) -> None:
        page = _page_with_embedding("Some text here")
        repo = MockPageRepository()
        repo.pages[page.id] = page

        generator = MockEmbeddingGenerator()
        vector_store = MockVectorStore()
        chunker = MockTextChunker()

        use_case = GeneratePageEmbeddingUseCase(repo, generator, vector_store, chunker)
        result = await use_case.execute(page.id)

        assert isinstance(result, Success)
        # Should skip: no chunking, no batch generation, no upsert
        assert len(chunker.chunk_calls) == 0
        assert len(generator.generate_batch_calls) == 0
        assert len(vector_store.upsert_chunk_calls) == 0

    @pytest.mark.asyncio
    async def test_force_regenerate_overwrites_existing(self) -> None:
        page = _page_with_embedding("Some text here")
        repo = MockPageRepository()
        repo.pages[page.id] = page

        generator = MockEmbeddingGenerator()
        vector_store = MockVectorStore()
        chunker = MockTextChunker(num_chunks=1)

        use_case = GeneratePageEmbeddingUseCase(repo, generator, vector_store, chunker)
        result = await use_case.execute(page.id, force_regenerate=True)

        assert isinstance(result, Success)
        assert len(generator.generate_batch_calls) == 1
        assert len(vector_store.upsert_chunk_calls) == 1

    @pytest.mark.asyncio
    async def test_fails_when_page_has_no_text(self) -> None:
        page = Page.create(name="Empty Page", artifact_id=uuid4(), index=0)
        repo = MockPageRepository()
        repo.pages[page.id] = page

        use_case = GeneratePageEmbeddingUseCase(
            repo, MockEmbeddingGenerator(), MockVectorStore(), MockTextChunker(),
        )
        result = await use_case.execute(page.id)

        assert isinstance(result, Failure)
        assert result.failure().category == "validation"

    @pytest.mark.asyncio
    async def test_fails_when_page_not_found(self) -> None:
        use_case = GeneratePageEmbeddingUseCase(
            MockPageRepository(), MockEmbeddingGenerator(), MockVectorStore(), MockTextChunker(),
        )
        result = await use_case.execute(uuid4())

        assert isinstance(result, Failure)
        assert result.failure().category == "not_found"

    @pytest.mark.asyncio
    async def test_fails_when_embedding_generator_raises(self) -> None:
        page = _page_with_text("Hello world text content for embedding")
        repo = MockPageRepository()
        repo.pages[page.id] = page

        generator = MockEmbeddingGenerator(raise_on_call=RuntimeError("GPU OOM"))
        use_case = GeneratePageEmbeddingUseCase(
            repo, generator, MockVectorStore(), MockTextChunker(num_chunks=1),
        )
        result = await use_case.execute(page.id)

        assert isinstance(result, Failure)
        assert result.failure().category == "internal_error"

    @pytest.mark.asyncio
    async def test_returned_dto_reflects_embedding_metadata(self) -> None:
        page = _page_with_text("B" * 300)
        repo = MockPageRepository()
        repo.pages[page.id] = page

        generator = MockEmbeddingGenerator(model_name="my-model", dims=8)
        use_case = GeneratePageEmbeddingUseCase(
            repo, generator, MockVectorStore(), MockTextChunker(num_chunks=1),
        )
        result = await use_case.execute(page.id)

        assert isinstance(result, Success)
        dto = result.unwrap()
        assert dto.model_name == "my-model"
        assert dto.dimensions == 8


class TestSearchSimilarPagesUseCase:
    def _make_search_result(self, page_id, artifact_id, score=0.9) -> PageSearchResult:
        return PageSearchResult(
            page_id=page_id,
            artifact_id=artifact_id,
            score=score,
            page_index=0,
        )

    def _read_models(self, artifact_id, *page_ids):
        artifact = SimpleNamespace(
            artifact_id=artifact_id,
            source_filename="paper.pdf",
            source_uri=None,
            artifact_type="research_article",
            mime_type="application/pdf",
            storage_location="/s/paper.pdf",
            pages=list(page_ids),
            tag_mentions=[],
            summary_candidate=None,
            title_mention=None,
            author_mentions=[],
            presentation_date=None,
        )
        pages = {pid: SimpleNamespace(page_id=pid, text_mention=None) for pid in page_ids}
        return MockPageReadModel(pages), MockArtifactReadModel({artifact_id: artifact})

    @pytest.mark.asyncio
    async def test_a_hit_whose_page_is_gone_is_dropped(self) -> None:
        artifact_id, kept, gone = uuid4(), uuid4(), uuid4()
        store = MockVectorStore(
            search_results=[
                self._make_search_result(gone, artifact_id, score=0.95),
                self._make_search_result(kept, artifact_id, score=0.80),
            ]
        )
        use_case = SearchSimilarPagesUseCase(
            MockEmbeddingGenerator(), store, *self._read_models(artifact_id, kept)
        )
        response = (await use_case.execute(SearchRequest(query_text="q"))).unwrap()
        assert [r.page_id for r in response.results] == [kept]

    @pytest.mark.asyncio
    async def test_success_returns_deduplicated_results(self) -> None:
        page_id = uuid4()
        artifact_id = uuid4()

        # Two results for same page (different chunks) — should be deduplicated
        results = [
            self._make_search_result(page_id, artifact_id, score=0.95),
            self._make_search_result(page_id, artifact_id, score=0.80),
        ]
        vector_store = MockVectorStore(search_results=results)
        generator = MockEmbeddingGenerator()

        use_case = SearchSimilarPagesUseCase(
            generator, vector_store, *self._read_models(artifact_id, page_id),
        )
        request = SearchRequest(query_text="test query", limit=10)
        result = await use_case.execute(request)

        assert isinstance(result, Success)
        response = result.unwrap()
        # Deduplicated: only 1 unique page
        assert response.total_results == 1
        assert response.results[0].similarity_score == 0.95  # highest score wins

    @pytest.mark.asyncio
    async def test_empty_results_returns_empty_response(self) -> None:
        use_case = SearchSimilarPagesUseCase(
            MockEmbeddingGenerator(),
            MockVectorStore(),
            MockPageReadModel(),
            MockArtifactReadModel(),
        )
        result = await use_case.execute(SearchRequest(query_text="nothing here"))

        assert isinstance(result, Success)
        assert result.unwrap().total_results == 0
        assert result.unwrap().results == []

    @pytest.mark.asyncio
    async def test_enriches_results_with_read_model_data(self) -> None:
        page_id = uuid4()
        artifact_id = uuid4()

        # Build a fake PageResponse-like object with text_mention
        fake_page = SimpleNamespace(
            page_id=page_id,
            text_mention=SimpleNamespace(text="Page text preview"),
        )
        fake_artifact = SimpleNamespace(
            artifact_id=artifact_id,
            source_filename="paper.pdf",
            source_uri=None,
            artifact_type="research_article",
            mime_type="application/pdf",
            storage_location="/s/paper.pdf",
            pages=[page_id],
            tag_mentions=[],
            summary_candidate=None,
            title_mention=None,
            author_mentions=[],
            presentation_date=None,
        )

        vector_store = MockVectorStore(
            search_results=[self._make_search_result(page_id, artifact_id)],
        )
        use_case = SearchSimilarPagesUseCase(
            MockEmbeddingGenerator(),
            vector_store,
            MockPageReadModel({page_id: fake_page}),
            MockArtifactReadModel({artifact_id: fake_artifact}),
        )
        result = await use_case.execute(SearchRequest(query_text="chemistry query"))

        assert isinstance(result, Success)
        dto = result.unwrap().results[0]
        assert dto.text_preview == "Page text preview"
        assert dto.artifact_name == "paper.pdf"
        assert dto.artifact_details is not None
        assert dto.artifact_details.page_count == 1

    @pytest.mark.asyncio
    async def test_model_used_comes_from_generator(self) -> None:
        use_case = SearchSimilarPagesUseCase(
            MockEmbeddingGenerator(model_name="special-model"),
            MockVectorStore(),
            MockPageReadModel(),
            MockArtifactReadModel(),
        )
        result = await use_case.execute(SearchRequest(query_text="query"))

        assert isinstance(result, Success)
        assert result.unwrap().model_used == "special-model"

    @pytest.mark.asyncio
    async def test_respects_limit(self) -> None:
        page_ids = [uuid4() for _ in range(5)]
        artifact_id = uuid4()
        results = [
            self._make_search_result(pid, artifact_id, score=0.9 - i * 0.1)
            for i, pid in enumerate(page_ids)
        ]

        vector_store = MockVectorStore(search_results=results)
        use_case = SearchSimilarPagesUseCase(
            MockEmbeddingGenerator(), vector_store, *self._read_models(artifact_id, *page_ids),
        )
        result = await use_case.execute(SearchRequest(query_text="query", limit=3))

        assert isinstance(result, Success)
        assert result.unwrap().total_results == 3

    @pytest.mark.asyncio
    async def test_fails_when_generator_raises(self) -> None:
        use_case = SearchSimilarPagesUseCase(
            MockEmbeddingGenerator(raise_on_call=RuntimeError("network error")),
            MockVectorStore(),
            MockPageReadModel(),
            MockArtifactReadModel(),
        )
        result = await use_case.execute(SearchRequest(query_text="query"))

        assert isinstance(result, Failure)
        assert result.failure().category == "internal_error"


class _IRBlobStore:
    """Blob store exposing only one IR doc for a given artifact."""

    def __init__(self, artifact_id, blocks):
        self._key = f"workspaces/{WS}/artifacts/{artifact_id}/parsed/document.json"
        self._doc = ParsedDocument(source_mime="application/pdf", blocks=blocks)

    def exists(self, key):
        return key == self._key

    def get_bytes(self, key):
        if key != self._key:
            raise KeyError(key)
        return self._doc.model_dump_json().encode()


class TestGeneratePageEmbeddingBlockAware:
    @pytest.mark.asyncio
    async def test_uses_block_chunks_and_metadata_when_ir_present(self):
        page = _page_with_text("ignored — IR drives chunking")
        repo = MockPageRepository()
        repo.pages[page.id] = page
        blocks = [
            Block(
                type="heading",
                text="Results",
                level=1,
                section_path=[],
                source_page_index=page.index,
            ),
            Block(
                type="table",
                rows=[["Cmpd", "IC50"], ["X", "5 nM"]],
                caption="Table 1",
                section_path=["Results"],
                source_page_index=page.index,
            ),
        ]
        blob = _IRBlobStore(page.artifact_id, blocks)

        use_case = GeneratePageEmbeddingUseCase(
            repo,
            MockEmbeddingGenerator(),
            MockVectorStore(),
            MockTextChunker(),
            blob_store=blob,
        )
        vs = use_case.vector_store
        result = await use_case.execute(page.id)
        assert isinstance(result, Success)
        call = vs.upsert_chunk_calls[-1]
        cm = call["chunk_metadata"]
        assert cm is not None
        # the table chunk carries is_table + section_path
        assert any(m["is_table"] for m in cm)
        assert any(m.get("section_path") == ["Results"] for m in cm)

    @pytest.mark.asyncio
    async def test_table_chunk_tags_scoped_to_table_entities(self):
        page = _page_with_text("Rho is discussed in the intro; the PptT assay is below.")
        page.update_tag_mentions([
            TagMention(tag="PptT", entity_type="target"),
            TagMention(tag="Rho", entity_type="target"),
        ])
        repo = MockPageRepository()
        repo.pages[page.id] = page
        blocks = [
            Block(
                type="table",
                rows=[["Cmpd", "IC50"], ["X", "5 nM"]],
                caption="Table 1. PptT inhibition",
                section_path=["Results"],
                source_page_index=page.index,
            ),
        ]
        use_case = GeneratePageEmbeddingUseCase(
            repo,
            MockEmbeddingGenerator(),
            MockVectorStore(),
            MockTextChunker(),
            blob_store=_IRBlobStore(page.artifact_id, blocks),
        )
        vs = use_case.vector_store
        result = await use_case.execute(page.id)
        assert isinstance(result, Success)
        cm = vs.upsert_chunk_calls[-1]["chunk_metadata"]
        table_meta = next(m for m in cm if m.get("is_table"))
        assert table_meta["tag_normalized"] == ["pptt"]   # PptT in caption; Rho dropped
        assert "rho" not in table_meta["tag_normalized"]

    @pytest.mark.asyncio
    async def test_falls_back_to_char_chunker_when_no_ir(self):
        page = _page_with_text("A" * 200)
        repo = MockPageRepository()
        repo.pages[page.id] = page
        chunker = MockTextChunker(num_chunks=2)

        use_case = GeneratePageEmbeddingUseCase(
            repo,
            MockEmbeddingGenerator(),
            MockVectorStore(),
            chunker,
            blob_store=None,  # no IR
        )
        result = await use_case.execute(page.id)
        assert isinstance(result, Success)
        assert len(chunker.chunk_calls) == 1  # char chunker WAS used
        assert use_case.vector_store.upsert_chunk_calls[-1]["chunk_metadata"] is None


class TestRerankDocText:
    def test_prefixes_section_and_caption(self):
        from application.use_cases.embedding_use_cases import _rerank_doc_text
        text = _rerank_doc_text(
            page_text="IC50 was 2 nM.",
            metadata={"section_path": ["Results", "Assay"], "caption": "Table 1: potency"},
        )
        assert "Results > Assay" in text
        assert "Table 1: potency" in text
        assert "IC50 was 2 nM." in text

    def test_plain_text_when_no_metadata(self):
        from application.use_cases.embedding_use_cases import _rerank_doc_text
        assert _rerank_doc_text("body", None) == "body"
        assert _rerank_doc_text("body", {}) == "body"


class TestProvenanceInThePayload:
    """`source_class` is what survives a permission-service outage.

    Entity ACLs run through an artifact allowlist that degrades to workspace-wide
    when Duar is unreachable. A payload field is evaluated inside Qdrant, so it is
    the one control on retrieved content that cannot fail open the same way --
    which only holds if it is written on every point, not merely on most of them.
    """

    async def _payload_for(self, source_class: SourceClass | None) -> dict:
        """Embed one page and return the payload metadata Qdrant was handed.

        ``None`` stands for the artifact having gone missing between page write
        and embedding.
        """
        artifact_repo = MockArtifactRepository()
        artifact_id = uuid4()
        if source_class is not None:
            artifact = Artifact.create(
                source_uri="https://doi.org/10.1021/acs.jmedchem.5c02409",
                source_filename="paper.pdf",
                artifact_type=ArtifactType.RESEARCH_ARTICLE,
                mime_type=MimeType.PDF,
                storage_location="/storage/paper.pdf",
                source_class=source_class,
            )
            artifact_id = artifact.id
            artifact_repo.artifacts[artifact.id] = artifact

        page = Page.create(name="Test Page", artifact_id=artifact_id, index=0)
        page.update_text_mention(TextMention(text="A" * 200))
        page_repo = MockPageRepository()
        page_repo.pages[page.id] = page

        vector_store = MockVectorStore()
        use_case = GeneratePageEmbeddingUseCase(
            page_repo,
            MockEmbeddingGenerator(),
            vector_store,
            MockTextChunker(num_chunks=2),
            artifact_repository=artifact_repo,
        )
        result = await use_case.execute(page.id)
        assert isinstance(result, Success)
        return vector_store.upsert_chunk_calls[0]["metadata"]

    async def test_ingested_literature_is_marked_as_such(self) -> None:
        payload = await self._payload_for(SourceClass.LITERATURE_OA)
        assert payload["source_class"] == SourceClass.LITERATURE_OA

    async def test_uploads_are_marked_internal(self) -> None:
        payload = await self._payload_for(SourceClass.INTERNAL)
        assert payload["source_class"] == SourceClass.INTERNAL

    async def test_an_unloadable_artifact_still_writes_a_class(self) -> None:
        # Never leave the field absent: a point carrying no source_class matches
        # no provenance filter, so it drops silently out of every filtered search
        # rather than failing loudly.
        payload = await self._payload_for(None)
        assert payload["source_class"] == SourceClass.INTERNAL

    def test_artifacts_default_to_internal_without_being_told(self) -> None:
        artifact = Artifact.create(
            source_uri=None,
            source_filename="upload.pdf",
            artifact_type=ArtifactType.RESEARCH_ARTICLE,
            mime_type=MimeType.PDF,
            storage_location="/storage/upload.pdf",
        )
        assert artifact.source_class == SourceClass.INTERNAL
        assert artifact.licence is None
