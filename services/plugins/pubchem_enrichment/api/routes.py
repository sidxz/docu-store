"""PubChem plugin API routes."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from duar_auth import RequestAuth
from fastapi import APIRouter, Depends, HTTPException
from lagom import Container
from motor.motor_asyncio import AsyncIOMotorClient

from infrastructure.config import settings
from interfaces.api.routes.helpers import (
    get_allowed_artifact_ids,
    require_page_permission,
    require_workspace_page,
)
from interfaces.dependencies import get_auth, get_container

router = APIRouter()

# The record also holds lookup errors and internal ids, which stay on the server.
_FIELDS = {
    "_id": 0,
    "page_id": 1,
    "canonical_smiles": 1,
    "pubchem_cid": 1,
    "iupac_name": 1,
    "molecular_formula": 1,
    "molecular_weight": 1,
    "status": 1,
}


def _get_collection(container: Container) -> Any:
    """Get the pubchem_enrichments MongoDB collection."""
    return container[AsyncIOMotorClient][settings.mongo_db]["pubchem_enrichments"]


async def _visible(auth: RequestAuth) -> dict[str, Any]:
    """Match only records from documents the caller can open."""
    match: dict[str, Any] = {"workspace_id": str(auth.workspace_id)}
    allowed = await get_allowed_artifact_ids(auth)
    if allowed is not None:
        match["artifact_id"] = {"$in": [str(aid) for aid in allowed]}
    return match


@router.get("/pages/{page_id}/enrichments")
async def get_enrichments_for_page(
    page_id: UUID,
    container: Annotated[Container, Depends(get_container)],
    auth: Annotated[RequestAuth, Depends(get_auth)],
) -> list[dict[str, Any]]:
    """Return all PubChem enrichment records for a page."""
    page = await require_workspace_page(page_id, auth, container)
    await require_page_permission(page, auth, "view")
    cursor = _get_collection(container).find({"page_id": str(page_id)}, _FIELDS)
    return await cursor.to_list(length=None)


@router.get("/compounds/{canonical_smiles:path}")
async def get_enrichment_by_smiles(
    canonical_smiles: str,
    container: Annotated[Container, Depends(get_container)],
    auth: Annotated[RequestAuth, Depends(get_auth)],
) -> list[dict[str, Any]]:
    """Return PubChem enrichment records for a specific SMILES."""
    match = {"canonical_smiles": canonical_smiles, **await _visible(auth)}
    results = await _get_collection(container).find(match, _FIELDS).to_list(length=None)
    if not results:
        raise HTTPException(status_code=404, detail="No enrichment found for this SMILES")
    return results


@router.get("/status")
async def plugin_status(
    container: Annotated[Container, Depends(get_container)],
    auth: Annotated[RequestAuth, Depends(get_auth)],
) -> dict[str, Any]:
    """Plugin health check."""
    count = await _get_collection(container).count_documents(await _visible(auth))
    return {
        "plugin": "pubchem_enrichment",
        "status": "healthy",
        "total_enrichments": count,
    }
