"""Every list, search and write route answers from the caller's own permissions."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from returns.result import Success

from application.ports.repositories.artifact_read_models import ArtifactReadModel
from application.ports.repositories.page_read_models import PageReadModel
from application.ports.repositories.tag_dictionary_read_model import TagDictionaryReadModel
from application.ports.workflow_orchestrator import WorkflowOrchestrator
from application.sagas.artifact_upload_saga import ArtifactUploadSaga
from application.use_cases.page_use_cases import CreatePageUseCase
from infrastructure.config import Settings
from interfaces.api.main import app
from interfaces.dependencies import get_auth, get_container, workspace_llm_scope
from tests.conftest import strip_authz_middleware
from tests.fakes.fake_auth import FakeAuth


class _Auth(FakeAuth):
    def __init__(self, *, visible=None, can=True, lookup_fails=False, **kw) -> None:
        super().__init__(**kw)
        self._visible, self._can, self._lookup_fails = visible, can, lookup_fails

    async def accessible(self, resource_type, action, limit=None):
        if self._lookup_fails:
            msg = "connection refused"
            raise ConnectionError(msg)
        return (self._visible or [], self._visible is None)

    async def can(self, resource_type, resource_id, action) -> bool:
        return self._can if isinstance(self._can, bool) else action in self._can


class _Container(dict):
    """Any lookup the test did not expect is a route reaching past its gate."""

    def __missing__(self, key):
        msg = f"route reached {key.__name__}"
        raise AssertionError(msg)


class _Recorder:
    def __init__(self, result=None) -> None:
        self.calls: list[dict] = []
        self._result = result

    async def execute(self, *_args, **kw):
        self.calls.append(kw)
        return self._result

    async def get_popular_tags(self, **kw):
        self.calls.append(kw)
        return []

    async def start_embedding_workflow(self, **kw):
        self.calls.append(kw)

    async def list_artifacts(self, **kw):
        self.calls.append(kw)
        return []


class _Scoped:
    """Read model that, like Mongo, returns a row only to its own workspace."""

    def __init__(self, row) -> None:
        self._row = row

    async def _get(self, _id, workspace_id: UUID | None = None):
        return self._row if workspace_id == self._row.workspace_id else None

    get_artifact_by_id = get_page_by_id = _get


@pytest.fixture
def client():
    strip_authz_middleware(app)

    def _make(auth, deps=None) -> TestClient:
        base = {Settings: SimpleNamespace(user_llm_keys_enabled=False, self_serve_enabled=False)}
        container = _Container({**base, **(deps or {})})
        app.dependency_overrides[get_container] = lambda: container
        app.dependency_overrides[get_auth] = lambda: auth
        app.dependency_overrides[workspace_llm_scope] = lambda: None
        return TestClient(app)

    yield _make
    app.dependency_overrides.clear()


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/artifacts", None),
        ("GET", "/artifacts/processing", None),
        ("GET", "/browse/tags/suggest?q=a", None),
        ("GET", "/browse/tags/popular", None),
        ("GET", "/browse/categories", None),
        ("GET", "/browse/categories/target/folders", None),
        ("GET", "/browse/categories/target/folders/x/artifacts", None),
        ("GET", "/compounds/x/profile", None),
        ("GET", "/dashboard/stats", None),
        ("GET", "/workspace/cser-training-export", None),
        ("POST", "/search/pages", {"query_text": "x"}),
        ("POST", "/search/summaries", {"query_text": "x"}),
        ("POST", "/search/hierarchical", {"query_text": "x"}),
        ("POST", "/search/compounds", {"query_smiles": "C"}),
        ("POST", f"/chat/{uuid4()}/messages", {"message": "x"}),
    ],
)
def test_an_unanswered_permission_lookup_is_a_503(client, method, path, body) -> None:
    # An admin skips the quota read, so nothing else is asked of the container.
    auth = _Auth(role="admin", lookup_fails=True)
    response = client(auth).request(method, path, json=body)
    assert response.status_code == 503, response.text


def test_popular_tags_are_limited_to_visible_documents(client) -> None:
    seen, tags = uuid4(), _Recorder()
    client(_Auth(visible=[seen]), {TagDictionaryReadModel: tags}).get("/browse/tags/popular")
    assert tags.calls[0]["allowed_artifact_ids"] == [seen]


@pytest.mark.parametrize(
    ("query", "status", "order"),
    [("", 200, -1), ("?sort_order=-1", 200, -1), ("?sort_order=1", 200, 1),
     ("?sort_order=0", 422, None), ("?sort_order=x", 422, None)],
)  # fmt: skip
def test_the_document_list_takes_a_sort_order(client, query, status, order) -> None:
    rows = _Recorder()
    response = client(_Auth(), {ArtifactReadModel: rows}).get(f"/artifacts{query}")
    assert response.status_code == status, response.text
    assert [c["sort_order"] for c in rows.calls] == ([] if order is None else [order])


def _page_request(artifact_id):
    return {"name": "p", "artifact_id": str(artifact_id), "index": 0}


def test_a_page_needs_a_parent_in_the_callers_workspace(client) -> None:
    parent = SimpleNamespace(artifact_id=uuid4(), workspace_id=uuid4())
    create = _Recorder()
    c = client(_Auth(role="admin"), {ArtifactReadModel: _Scoped(parent), CreatePageUseCase: create})
    assert c.post("/pages/", json=_page_request(parent.artifact_id)).status_code == 404
    assert create.calls == []


def test_a_page_needs_edit_on_its_parent(client) -> None:
    auth = _Auth(can={"view"}, role="admin")
    parent = SimpleNamespace(artifact_id=uuid4(), workspace_id=auth.workspace_id)
    create = _Recorder()
    c = client(auth, {ArtifactReadModel: _Scoped(parent), CreatePageUseCase: create})
    assert c.post("/pages/", json=_page_request(parent.artifact_id)).status_code == 403
    assert create.calls == []


def test_starting_an_embedding_needs_edit(client) -> None:
    auth = _Auth(can={"view"})
    page = SimpleNamespace(page_id=uuid4(), artifact_id=uuid4(), workspace_id=auth.workspace_id)
    jobs = _Recorder()
    c = client(auth, {PageReadModel: _Scoped(page), WorkflowOrchestrator: jobs})
    assert c.post(f"/search/pages/{page.page_id}/generate-embedding").status_code == 403
    assert jobs.calls == []


def test_upload_refuses_an_unknown_visibility(client) -> None:
    saga = _Recorder(Success(None))
    response = client(_Auth(role="admin"), {ArtifactUploadSaga: saga}).post(
        "/artifacts/upload",
        files={"file": ("p.pdf", b"%PDF", "application/pdf")},
        data={"artifact_type": "RESEARCH_ARTICLE", "visibility": "Private"},
    )
    assert response.status_code == 422
    assert saga.calls == []


def test_a_deleted_page_has_no_image(client) -> None:
    auth = _Auth()
    artifact = SimpleNamespace(
        artifact_id=uuid4(), workspace_id=auth.workspace_id, pages=[SimpleNamespace(index=0)]
    )
    # No BlobStore in the container: a missing page is refused before storage is read.
    c = client(auth, {ArtifactReadModel: _Scoped(artifact)})
    assert c.get(f"/artifacts/{artifact.artifact_id}/pages/1/image").status_code == 404


async def test_plugin_records_follow_the_callers_documents() -> None:
    from plugins.pubchem_enrichment.api.routes import _visible

    seen = uuid4()
    auth = _Auth(visible=[seen])
    assert await _visible(auth) == {
        "workspace_id": str(auth.workspace_id),
        "artifact_id": {"$in": [str(seen)]},
    }
    admin = _Auth()
    assert await _visible(admin) == {"workspace_id": str(admin.workspace_id)}


async def test_plugin_page_records_need_view_on_the_page() -> None:
    from fastapi import HTTPException

    from plugins.pubchem_enrichment.api.routes import get_enrichments_for_page

    auth = _Auth(can=False)
    page = SimpleNamespace(page_id=uuid4(), artifact_id=uuid4(), workspace_id=auth.workspace_id)
    with pytest.raises(HTTPException) as refused:
        await get_enrichments_for_page(
            page.page_id, _Container({PageReadModel: _Scoped(page)}), auth
        )
    assert refused.value.status_code == 403
