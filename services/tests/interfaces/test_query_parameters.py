"""Every read route accepts, as URL text, the query values it documents."""

from __future__ import annotations

import re
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from interfaces.api.main import app
from interfaces.dependencies import get_auth, get_container
from tests.conftest import strip_authz_middleware
from tests.fakes.fake_auth import FakeAuth


def _documented_values():
    for path, operations in app.openapi()["paths"].items():
        for param in operations.get("get", {}).get("parameters", []):
            if param["in"] != "query":
                continue
            schema = param["schema"]
            kinds = [schema, *schema.get("anyOf", [])]
            values = [v for kind in kinds for v in kind.get("enum", [])]
            values += [
                k[b] for k in kinds for b in ("default", "const", "minimum", "maximum") if b in k
            ]
            for value in {str(v) for v in values if v is not None}:
                yield pytest.param(path, param["name"], value, id=f"{path}?{param['name']}={value}")


@pytest.fixture
def client():
    strip_authz_middleware(app)
    app.dependency_overrides[get_container] = lambda: SimpleNamespace()
    app.dependency_overrides[get_auth] = lambda: FakeAuth(role="owner")
    # Only validation matters here: past it, the empty container makes the route a 500.
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


@pytest.mark.parametrize(("path", "name", "value"), _documented_values())
def test_a_documented_query_value_is_accepted(client, path, name, value) -> None:
    response = client.get(re.sub(r"\{\w+\}", str(uuid4()), path), params={name: value})
    if response.status_code == 422:
        rejected = [e["loc"][-1] for e in response.json()["detail"] if isinstance(e, dict)]
        assert name not in rejected, response.text
