"""ExtractCompoundMentionsUseCase: coordinates through, no inference on corrected pages."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from returns.result import Success

from application.dtos.cser_dtos import CserCompoundResult
from application.use_cases.compound_use_cases import ExtractCompoundMentionsUseCase
from domain.exceptions import ConcurrencyError
from domain.value_objects.mime_type import MimeType


class FakeCser:
    def __init__(self, results=()) -> None:
        self.results = list(results)
        self.extract_calls: list[dict] = []
        self.render_calls: list[dict] = []

    def extract_compounds_from_pdf_page(self, storage_key, page_index, render_key):
        self.extract_calls.append(
            {"storage_key": storage_key, "page_index": page_index, "render_key": render_key}
        )
        return self.results

    def render_page_only(self, storage_key, page_index, render_key) -> None:
        self.render_calls.append(
            {"storage_key": storage_key, "page_index": page_index, "render_key": render_key}
        )


class FakeValidator:
    def validate(self, smiles: str) -> bool:
        return True

    def canonicalize(self, smiles: str) -> str:
        return smiles


class FakePage:
    def __init__(self, artifact_id: UUID, *, corrected: bool = False) -> None:
        self.id = uuid4()
        self.artifact_id = artifact_id
        self.index = 3
        self.is_deleted = False
        self.human_corrections = {"compound_mentions": {}} if corrected else {}
        self.compound_mentions: list = []
        self.updated_with: list | None = None

    def update_compound_mentions(self, mentions) -> None:
        self.updated_with = mentions
        self.compound_mentions = mentions


class FakeRepo:
    def __init__(self, obj) -> None:
        self.obj = obj
        self.saved = 0

    def get_by_id(self, _id):
        return self.obj

    def save(self, _obj) -> None:
        self.saved += 1


WS = UUID("77777777-7777-7777-7777-777777777777")


@pytest.fixture
def artifact():
    return SimpleNamespace(
        id=UUID("22222222-2222-2222-2222-222222222222"),
        workspace_id=WS,
        mime_type=MimeType.PDF,
        storage_location="artifacts/src.pdf",
    )


def _use_case(page, artifact, cser):
    return ExtractCompoundMentionsUseCase(
        page_repository=FakeRepo(page),
        artifact_repository=FakeRepo(artifact),
        cser_service=cser,
        smiles_validator=FakeValidator(),
    )


@pytest.mark.asyncio
async def test_coordinates_reach_the_compound_mention(artifact, monkeypatch):
    page = FakePage(artifact.id)
    cser = FakeCser(
        [
            CserCompoundResult(
                smiles="CCO",
                label_text="1a",
                match_confidence=0.8,
                structure_bbox=[10, 20, 110, 220],
                label_bbox=[10, 230, 60, 250],
                structure_confidence=0.91,
                label_confidence=0.77,
            )
        ]
    )
    monkeypatch.setattr(
        "application.use_cases.compound_use_cases.PageMapper.to_page_response",
        lambda p: SimpleNamespace(artifact_id=p.artifact_id),
    )

    result = await _use_case(page, artifact, cser).execute(page.id)

    assert isinstance(result, Success)
    mention = page.updated_with[0]
    assert mention.structure_bbox == [10, 20, 110, 220]
    assert mention.label_bbox == [10, 230, 60, 250]
    assert mention.structure_confidence == 0.91
    assert mention.label_confidence == 0.77
    # The render lands beside the docling page image, for page index 3.
    assert (
        cser.extract_calls[0]["render_key"]
        == f"workspaces/{WS}/artifacts/{artifact.id}/pages/3_cser.png"
    )


@pytest.mark.asyncio
async def test_human_corrected_page_gets_its_render_but_no_inference(artifact, monkeypatch):
    page = FakePage(artifact.id, corrected=True)
    cser = FakeCser()
    monkeypatch.setattr(
        "application.use_cases.compound_use_cases.PageMapper.to_page_response",
        lambda p: SimpleNamespace(artifact_id=p.artifact_id),
    )

    result = await _use_case(page, artifact, cser).execute(page.id)

    assert isinstance(result, Success)
    assert cser.extract_calls == []  # the expensive part never ran
    assert (
        cser.render_calls[0]["render_key"]
        == f"workspaces/{WS}/artifacts/{artifact.id}/pages/3_cser.png"
    )
    assert page.updated_with is None  # the human's mentions are untouched


class ConflictOnceRepo:
    """The first save presents a stale stream position; the page is reloaded each read."""

    def __init__(self, artifact_id: UUID) -> None:
        self.artifact_id = artifact_id
        self.loads: list[FakePage] = []
        self.saved: list[FakePage] = []
        self._conflicts_left = 1

    def get_by_id(self, _id):
        page = FakePage(self.artifact_id)
        self.loads.append(page)
        return page

    def save(self, page) -> None:
        if self._conflicts_left:
            self._conflicts_left -= 1
            msg = "Concurrency conflict saving page: Stream position of last event is 4 not 3"
            raise ConcurrencyError(msg)
        self.saved.append(page)


@pytest.mark.asyncio
async def test_conflicting_save_reloads_the_page_without_rerunning_cser(artifact, monkeypatch):
    repo = ConflictOnceRepo(artifact.id)
    cser = FakeCser([CserCompoundResult(smiles="CCO", label_text="1a", match_confidence=0.8)])
    monkeypatch.setattr(
        "application.use_cases.compound_use_cases.PageMapper.to_page_response",
        lambda p: SimpleNamespace(artifact_id=p.artifact_id),
    )
    use_case = ExtractCompoundMentionsUseCase(
        page_repository=repo,
        artifact_repository=FakeRepo(artifact),
        cser_service=cser,
        smiles_validator=FakeValidator(),
    )

    result = await use_case.execute(uuid4())

    assert isinstance(result, Success)
    assert len(cser.extract_calls) == 1  # a conflict costs a re-read, not a CSER re-run
    assert len(repo.loads) == 3  # initial read, then a fresh read per save attempt
    assert repo.saved == [repo.loads[-1]]  # the saved aggregate is the freshly loaded one
    assert repo.saved[0].updated_with[0].smiles == "CCO"


@pytest.mark.asyncio
async def test_persistent_conflict_is_reported_not_swallowed(artifact, monkeypatch):
    repo = ConflictOnceRepo(artifact.id)
    repo._conflicts_left = 99
    cser = FakeCser([CserCompoundResult(smiles="CCO", label_text="1a", match_confidence=0.8)])
    use_case = ExtractCompoundMentionsUseCase(
        page_repository=repo,
        artifact_repository=FakeRepo(artifact),
        cser_service=cser,
        smiles_validator=FakeValidator(),
    )

    result = await use_case.execute(uuid4())

    assert result.failure().category == "concurrency"
    assert repo.saved == []


@pytest.fixture
def mapped(monkeypatch):
    monkeypatch.setattr(
        "application.use_cases.compound_use_cases.PageMapper.to_page_response",
        lambda p: SimpleNamespace(artifact_id=p.artifact_id),
    )


@pytest.mark.usefixtures("mapped")
async def test_publish_failure_does_not_fail_a_saved_extraction(artifact) -> None:
    class Down:
        async def notify_page_updated(self, *_a, **_k) -> None:
            raise BufferError("Local: Queue full")

    use_case = _use_case(FakePage(artifact.id), artifact, FakeCser())
    use_case.external_event_publisher = Down()

    assert isinstance(await use_case.execute(uuid4()), Success)
    assert use_case.page_repository.saved == 1


async def test_timed_out_page_is_not_retried(artifact) -> None:
    from infrastructure.temporal.activities.errors import failure_to_application_error

    class Stuck(FakeCser):
        def extract_compounds_from_pdf_page(self, **_k):
            raise TimeoutError("cser child exceeded 540s")

    result = await _use_case(FakePage(artifact.id), artifact, Stuck()).execute(uuid4())

    assert failure_to_application_error(result.failure()).non_retryable is True


async def test_deleted_page_costs_no_inference(artifact) -> None:
    page, cser = FakePage(artifact.id), FakeCser()
    page.is_deleted = True
    result = await _use_case(page, artifact, cser).execute(uuid4())
    assert result.failure().category == "not_found"
    assert cser.extract_calls == []


async def test_page_deleted_while_cser_runs_is_not_saved(artifact) -> None:
    page = FakePage(artifact.id)

    class Deletes(FakeCser):
        def extract_compounds_from_pdf_page(self, **_k):
            page.is_deleted = True
            return []

    use_case = _use_case(page, artifact, Deletes())
    assert (await use_case.execute(uuid4())).failure().category == "not_found"
    assert use_case.page_repository.saved == 0
