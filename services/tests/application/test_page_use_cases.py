"""Tests for page use cases."""

from __future__ import annotations

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from returns.result import Failure, Success

from application.dtos.page_dtos import AddCompoundMentionsRequest, CreatePageRequest
from application.use_cases.page_use_cases import (
    AddCompoundMentionsUseCase,
    CreatePageUseCase,
    DeletePageUseCase,
    UpdateSummaryCandidateUseCase,
    UpdateTagMentionsUseCase,
    UpdateTextMentionUseCase,
)
from domain.aggregates.artifact import Artifact
from domain.aggregates.page import Page
from domain.value_objects.artifact_type import ArtifactType
from domain.value_objects.compound_mention import CompoundMention
from domain.value_objects.mime_type import MimeType
from domain.value_objects.summary_candidate import SummaryCandidate
from domain.value_objects.tag_mention import TagMention
from domain.value_objects.text_mention import TextMention
from tests.fakes.fake_auth import FakeAuth
from tests.mocks import (
    MockArtifactRepository,
    MockExternalEventPublisher,
    MockPageRepository,
)


class TestCreatePageUseCase:
    """Test CreatePageUseCase."""

    @pytest.mark.asyncio
    async def test_create_page_success(self, sample_artifact) -> None:
        """Test successfully creating a page."""
        page_repo = MockPageRepository()
        artifact_repo = MockArtifactRepository()
        artifact_repo.save(sample_artifact)

        use_case = CreatePageUseCase(page_repo, artifact_repo)
        request = CreatePageRequest(
            name="Introduction",
            artifact_id=sample_artifact.id,
            index=0,
        )

        result = await use_case.execute(request)

        assert isinstance(result, Success)
        response = result.unwrap()
        assert response.name == "Introduction"
        assert response.artifact_id == sample_artifact.id
        assert page_repo.save_called is True
        assert artifact_repo.save_called is True

    @pytest.mark.asyncio
    async def test_create_page_refuses_a_parent_outside_the_workspace(self) -> None:
        page_repo, artifact_repo = MockPageRepository(), MockArtifactRepository()
        parent = Artifact.create(
            source_uri=None,
            source_filename="x.pdf",
            artifact_type=ArtifactType.RESEARCH_ARTICLE,
            mime_type=MimeType.PDF,
            storage_location="k",
            workspace_id=uuid4(),
        )
        artifact_repo.save(parent)

        result = await CreatePageUseCase(page_repo, artifact_repo).execute(
            CreatePageRequest(name="P", artifact_id=parent.id, index=0), auth=FakeAuth()
        )

        assert isinstance(result, Failure)
        assert result.failure().category == "not_found"
        assert page_repo.save_called is False

    @pytest.mark.asyncio
    async def test_create_page_uses_explicit_args_when_no_auth(self, sample_artifact) -> None:
        """Parse runs in a Temporal activity with no auth — workspace/owner come from
        explicit args (the artifact's values), not the request body."""
        page_repo = MockPageRepository()
        artifact_repo = MockArtifactRepository()
        artifact_repo.save(sample_artifact)
        ws, owner = uuid4(), uuid4()

        use_case = CreatePageUseCase(page_repo, artifact_repo)
        request = CreatePageRequest(name="P", artifact_id=sample_artifact.id, index=0)

        result = await use_case.execute(request, workspace_id=ws, owner_id=owner)  # no auth

        assert isinstance(result, Success)
        assert result.unwrap().workspace_id == ws
        assert result.unwrap().owner_id == owner

    @pytest.mark.asyncio
    async def test_create_page_auth_overrides_explicit_workspace_args(
        self, sample_artifact
    ) -> None:
        """Cross-tenant guard: when auth is present, the explicit workspace/owner args are
        ignored — identity always comes from auth, never spoofable input."""
        page_repo = MockPageRepository()
        artifact_repo = MockArtifactRepository()
        artifact_repo.save(sample_artifact)
        auth = FakeAuth(role="editor")
        attacker_ws, attacker_owner = uuid4(), uuid4()

        use_case = CreatePageUseCase(page_repo, artifact_repo)
        request = CreatePageRequest(name="P", artifact_id=sample_artifact.id, index=0)

        result = await use_case.execute(
            request,
            auth=auth,
            workspace_id=attacker_ws,
            owner_id=attacker_owner,
        )

        assert isinstance(result, Success)
        page = result.unwrap()
        assert page.workspace_id == auth.workspace_id != attacker_ws
        assert page.owner_id == auth.user_id != attacker_owner

    @pytest.mark.asyncio
    async def test_create_page_artifact_not_found(self) -> None:
        """Test creating a page when artifact doesn't exist."""
        page_repo = MockPageRepository()
        artifact_repo = MockArtifactRepository()

        use_case = CreatePageUseCase(page_repo, artifact_repo)
        request = CreatePageRequest(
            name="Introduction",
            artifact_id=uuid4(),
            index=0,
        )

        result = await use_case.execute(request)

        assert isinstance(result, Failure)
        error = result.failure()
        assert error.category == "not_found"
        assert page_repo.save_called is False


class TestAddCompoundMentionsUseCase:
    """Test AddCompoundMentionsUseCase."""

    @pytest.mark.asyncio
    async def test_add_compound_mentions_success(self, sample_page) -> None:
        """Test successfully adding compound mentions."""
        page_repo = MockPageRepository()
        page_repo.save(sample_page)

        use_case = AddCompoundMentionsUseCase(page_repo)
        request = AddCompoundMentionsRequest(
            page_id=sample_page.id,
            compound_mentions=[
                CompoundMention(smiles="C1=CC=CC=C1", extracted_id="Benzene"),
            ],
        )

        result = await use_case.execute(request)

        assert isinstance(result, Success)
        response = result.unwrap()
        assert len(response.compound_mentions) == 1

    @pytest.mark.asyncio
    async def test_add_compound_mentions_page_not_found(self) -> None:
        """Test adding compound mentions when page doesn't exist."""
        page_repo = MockPageRepository()
        use_case = AddCompoundMentionsUseCase(page_repo)

        request = AddCompoundMentionsRequest(
            page_id=uuid4(),
            compound_mentions=[
                CompoundMention(smiles="C1=CC=CC=C1", extracted_id="Benzene"),
            ],
        )

        result = await use_case.execute(request)

        assert isinstance(result, Failure)
        error = result.failure()
        assert error.category == "not_found"

    @pytest.mark.asyncio
    async def test_add_skipped_on_human_corrected_page(self) -> None:
        """A machine add on a human-corrected page is a truthful no-op: no notify, no overwrite."""
        page = Page.create(name="Page 1", artifact_id=uuid4(), index=0)
        page.correct_compound_mentions(
            [
                CompoundMention(
                    smiles="CCO",
                    canonical_smiles="CCO",
                    is_smiles_valid=True,
                    extracted_id="H1",
                ),
            ],
            corrected_by_id="u1",
            corrected_by_name="Human",
        )
        page_repo = MockPageRepository()
        page_repo.save(page)
        publisher = MockExternalEventPublisher()

        use_case = AddCompoundMentionsUseCase(page_repo, external_event_publisher=publisher)
        request = AddCompoundMentionsRequest(
            page_id=page.id,
            compound_mentions=[CompoundMention(smiles="C1=CC=CC=C1", extracted_id="Benzene")],
        )

        result = await use_case.execute(request)

        assert isinstance(result, Success)  # still returns the truthful current state
        saved = page_repo.get_by_id(page.id)
        assert [m.extracted_id for m in saved.compound_mentions] == ["H1"]  # human mention survives
        assert publisher.page_updated_called is False  # no misleading CompoundMentionsUpdated


class TestUpdateTagMentionsUseCase:
    """Test UpdateTagMentionsUseCase."""

    @pytest.mark.asyncio
    async def test_update_tag_mentions_success(self, sample_page) -> None:
        """Test successfully updating tag mentions."""
        page_repo = MockPageRepository()
        page_repo.save(sample_page)

        use_case = UpdateTagMentionsUseCase(page_repo)
        mentions = [TagMention(tag="chemistry", confidence=0.88)]

        result = await use_case.execute(sample_page.id, mentions)

        assert isinstance(result, Success)
        response = result.unwrap()
        assert response.tag_mentions == mentions

    @pytest.mark.asyncio
    async def test_update_tag_mentions_page_not_found(self) -> None:
        """Test updating tag mentions when page doesn't exist."""
        page_repo = MockPageRepository()
        use_case = UpdateTagMentionsUseCase(page_repo)

        result = await use_case.execute(uuid4(), [TagMention(tag="chemistry", confidence=0.88)])

        assert isinstance(result, Failure)
        error = result.failure()
        assert error.category == "not_found"


class TestUpdateTextMentionUseCase:
    """Test UpdateTextMentionUseCase."""

    @pytest.mark.asyncio
    async def test_update_text_mention_success(self, sample_page) -> None:
        """Test successfully updating text mention."""
        page_repo = MockPageRepository()
        page_repo.save(sample_page)

        use_case = UpdateTextMentionUseCase(page_repo)
        mention = TextMention(text="Important", confidence=0.9)

        result = await use_case.execute(sample_page.id, mention)

        assert isinstance(result, Success)
        response = result.unwrap()
        assert response.text_mention == mention

    @pytest.mark.asyncio
    async def test_update_text_mention_page_not_found(self) -> None:
        """Test updating text mention when page doesn't exist."""
        page_repo = MockPageRepository()
        use_case = UpdateTextMentionUseCase(page_repo)

        result = await use_case.execute(uuid4(), TextMention(text="Important", confidence=0.9))

        assert isinstance(result, Failure)
        error = result.failure()
        assert error.category == "not_found"


class TestUpdateSummaryCandidateUseCase:
    """Test UpdateSummaryCandidateUseCase."""

    @pytest.mark.asyncio
    async def test_update_summary_candidate_success(self, sample_page) -> None:
        """Test successfully updating summary candidate."""
        page_repo = MockPageRepository()
        page_repo.save(sample_page)

        use_case = UpdateSummaryCandidateUseCase(page_repo)
        candidate = SummaryCandidate(summary="Summary", confidence=0.8)

        result = await use_case.execute(sample_page.id, candidate)

        assert isinstance(result, Success)
        response = result.unwrap()
        assert response.summary_candidate == candidate

    @pytest.mark.asyncio
    async def test_update_summary_candidate_page_not_found(self) -> None:
        """Test updating summary candidate when page doesn't exist."""
        page_repo = MockPageRepository()
        use_case = UpdateSummaryCandidateUseCase(page_repo)

        result = await use_case.execute(
            uuid4(),
            SummaryCandidate(summary="Summary", confidence=0.8),
        )

        assert isinstance(result, Failure)
        error = result.failure()
        assert error.category == "not_found"


class TestCreatePageHonorsExplicitId:
    """Test that CreatePageUseCase forwards an explicit page_id."""

    @pytest.mark.asyncio
    async def test_create_page_honors_explicit_page_id(self, sample_artifact) -> None:
        page_repo = MockArtifactRepository()
        artifact_repo = MockArtifactRepository()
        artifact_repo.save(sample_artifact)
        page_repo = MockPageRepository()
        pid = uuid4()
        uc = CreatePageUseCase(page_repo, artifact_repo)
        req = CreatePageRequest(
            name="P1",
            artifact_id=sample_artifact.id,
            index=0,
            page_id=pid,
        )
        result = await uc.execute(req)
        assert isinstance(result, Success)
        assert result.unwrap().page_id == pid


class TestDeletePageUseCase:
    """Test DeletePageUseCase."""

    @pytest.mark.asyncio
    async def test_delete_page_success(self, sample_artifact) -> None:
        """Test successfully deleting a page."""
        page_repo = MockPageRepository()
        artifact_repo = MockArtifactRepository()

        page = Page.create(name="Page 1", artifact_id=sample_artifact.id)
        sample_artifact.add_pages([page.id])
        page_repo.save(page)
        artifact_repo.save(sample_artifact)

        use_case = DeletePageUseCase(page_repo, artifact_repo)

        result = await use_case.execute(page.id)

        assert isinstance(result, Success)
        assert page_repo.pages[page.id].is_deleted is True
        assert artifact_repo.artifacts[sample_artifact.id].pages == ()

    @pytest.mark.asyncio
    async def test_delete_page_clears_what_search_holds(self, sample_artifact) -> None:
        page_repo, artifact_repo = MockPageRepository(), MockArtifactRepository()
        page = Page.create(name="Page 1", artifact_id=sample_artifact.id)
        sample_artifact.add_pages([page.id])
        page_repo.save(page)
        artifact_repo.save(sample_artifact)
        vectors, compounds, summaries = AsyncMock(), AsyncMock(), AsyncMock()
        vectors.delete_page_embedding.side_effect = ConnectionError("store down")

        result = await DeletePageUseCase(
            page_repo,
            artifact_repo,
            vector_store=vectors,
            compound_vector_store=compounds,
            summary_vector_store=summaries,
        ).execute(page.id)

        # One store failing neither undoes the delete nor skips the others.
        assert isinstance(result, Success)
        vectors.delete_page_embedding.assert_awaited_once_with(page.id)
        compounds.delete_compound_embeddings_for_page.assert_awaited_once_with(page.id)
        summaries.delete_page_summary.assert_awaited_once_with(page.id)

    @pytest.mark.asyncio
    async def test_delete_page_not_found(self) -> None:
        """Test deleting a non-existent page."""
        page_repo = MockPageRepository()
        artifact_repo = MockArtifactRepository()
        use_case = DeletePageUseCase(page_repo, artifact_repo)

        result = await use_case.execute(uuid4())

        assert isinstance(result, Failure)
        error = result.failure()
        assert error.category == "not_found"
