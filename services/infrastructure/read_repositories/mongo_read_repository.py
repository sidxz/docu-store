import asyncio
import time
from datetime import UTC, datetime
from uuid import UUID

from motor.motor_asyncio import AsyncIOMotorClient

from application.dtos.artifact_dtos import ArtifactResponse
from application.dtos.browse_dtos import (
    ArtifactBrowseItemDTO,
    BrowseCategoriesResponse,
    BrowseFoldersResponse,
    TagCategoryDTO,
    TagFolderDTO,
    TagPageSource,
)
from application.dtos.dashboard_dtos import DashboardStatsResponse
from application.dtos.page_dtos import PageResponse
from application.ports.repositories.artifact_read_models import ArtifactReadModel
from application.ports.repositories.dashboard_read_models import DashboardReadModel
from application.ports.repositories.page_read_models import PageReadModel
from application.ports.repositories.tag_browse_read_model import TagBrowseReadModel
from application.ports.repositories.tag_dictionary_read_model import TagDictionaryReadModel
from infrastructure.config import Settings
from infrastructure.read_repositories.cser_export_query import build_cser_export_query

_dashboard_cache: dict[tuple, tuple[float, DashboardStatsResponse]] = {}
_DASHBOARD_CACHE_TTL = 60.0  # seconds

ENTITY_TYPE_DISPLAY_NAMES: dict[str, str] = {
    "target": "Target",
    "compound_name": "Compound",
    "gene_name": "Gene",
    "screening_method": "Method",
    "author": "Author",
    "date": "Date",
    "accession_number": "Accession",
    "disease": "Disease",
}


# Year and month are sliced off the ISO string rather than parsed with $toDate,
# which DocumentDB rejects for microsecond timestamps ("…23.258782Z").
_PRESENTATION_DATE = {"$toString": "$presentation_date.date"}


class MongoReadRepository(
    PageReadModel,
    ArtifactReadModel,
    DashboardReadModel,
    TagBrowseReadModel,
    TagDictionaryReadModel,
):
    def __init__(self, client: AsyncIOMotorClient, settings: Settings) -> None:
        self.client = client
        self.db = self.client[settings.mongo_db]
        self.pages = self.db[settings.mongo_pages_collection]
        self.artifacts = self.db[settings.mongo_artifacts_collection]
        self.tag_dictionary = self.db[settings.mongo_tag_dictionary_collection]

    async def get_page_by_id(
        self,
        page_id: UUID,
        workspace_id: UUID | None = None,
    ) -> PageResponse | None:
        query: dict = {"page_id": str(page_id)}
        if workspace_id is not None:
            query["workspace_id"] = str(workspace_id)
        doc = await self.pages.find_one(query)
        if not doc:
            return None
        # Map MongoDB _id (ObjectId) to page_id field
        doc["page_id"] = doc.get("page_id") or str(doc.pop("_id"))
        return PageResponse(**doc)

    async def get_pages_by_id(
        self,
        page_ids: list[UUID],
        workspace_id: UUID | None = None,
    ) -> list[PageResponse]:
        """Fetch multiple pages by their IDs in a single query."""
        if not page_ids:
            return []

        query: dict = {"page_id": {"$in": [str(pid) for pid in page_ids]}}
        if workspace_id is not None:
            query["workspace_id"] = str(workspace_id)
        cursor = self.pages.find(query)
        pages = []
        async for doc in cursor:
            doc["page_id"] = doc.get("page_id") or str(doc.pop("_id"))
            pages.append(PageResponse(**doc))
        # Sort by index to maintain page order
        pages.sort(key=lambda p: p.index)
        return pages

    async def pages_with_summaries(self, artifact_id: UUID) -> set[UUID]:
        """Ids of the artifact's pages that have a non-empty summary."""
        cursor = self.pages.find(
            {
                "artifact_id": str(artifact_id),
                "summary_candidate.summary": {"$exists": True, "$ne": ""},
            },
            {"page_id": 1},
        )
        return {UUID(doc["page_id"]) async for doc in cursor}

    async def get_pages_by_artifact_ids(
        self,
        artifact_ids: list[UUID],
        workspace_id: UUID | None = None,
    ) -> list[PageResponse]:
        """Return pages belonging to the given artifacts, sorted by index."""
        if not artifact_ids:
            return []
        query: dict = {"artifact_id": {"$in": [str(aid) for aid in artifact_ids]}}
        if workspace_id is not None:
            query["workspace_id"] = str(workspace_id)
        cursor = self.pages.find(query).sort("index", 1)
        pages = []
        async for doc in cursor:
            doc["page_id"] = doc.get("page_id") or str(doc.pop("_id"))
            pages.append(PageResponse(**doc))
        return pages

    async def get_pages_for_cser_export(
        self,
        workspace_id: UUID,
        *,
        only_reviewed: bool,
        since: datetime | None,
        allowed_artifact_ids: list[UUID] | None = None,
    ) -> list[dict]:
        query = build_cser_export_query(
            workspace_id,
            only_reviewed=only_reviewed,
            since=since,
            allowed_artifact_ids=allowed_artifact_ids,
        )
        return [doc async for doc in self.pages.find(query)]

    async def sum_source_bytes(self, workspace_id: UUID) -> int:
        # Deleted documents have no read model, so this is live usage. $sum skips
        # rows without the field.
        pipeline = [
            {"$match": {"workspace_id": str(workspace_id)}},
            {"$group": {"_id": None, "total": {"$sum": "$source_size_bytes"}}},
        ]
        result = await self.artifacts.aggregate(pipeline).to_list(1)
        return result[0]["total"] if result else 0

    async def get_artifact_by_id(
        self,
        artifact_id: UUID,
        workspace_id: UUID | None = None,
    ) -> ArtifactResponse | None:
        query: dict = {"artifact_id": str(artifact_id)}
        if workspace_id is not None:
            query["workspace_id"] = str(workspace_id)
        doc = await self.artifacts.find_one(query)
        if not doc:
            return None
        # Map MongoDB _id (ObjectId) to artifact_id field
        doc["artifact_id"] = doc.get("artifact_id") or str(doc.pop("_id"))
        # Fetch full page objects instead of just IDs
        if doc.get("pages"):
            page_ids = [UUID(page_id) for page_id in doc["pages"]]
            pages = await self.get_pages_by_id(page_ids, workspace_id=workspace_id)
            doc["pages"] = [p for p in pages if p.artifact_id == artifact_id]
        else:
            doc["pages"] = []
        return ArtifactResponse(**doc)

    async def find_artifact_id_by_source_uri(
        self,
        source_uri: str,
        workspace_id: UUID | None = None,
        allowed_artifact_ids: list[UUID] | None = None,
    ) -> UUID | None:
        query: dict = {"source_uri": source_uri}
        if workspace_id is not None:
            query["workspace_id"] = str(workspace_id)
        if allowed_artifact_ids is not None:
            query["artifact_id"] = {"$in": [str(aid) for aid in allowed_artifact_ids]}
        doc = await self.artifacts.find_one(query, {"artifact_id": 1})
        if not doc:
            return None
        return UUID(doc.get("artifact_id") or str(doc["_id"]))

    async def list_artifacts(
        self,
        workspace_id: UUID | None = None,
        skip: int = 0,
        limit: int = 100,
        allowed_artifact_ids: list[UUID] | None = None,
        sort_by: str = "updated_at",
        sort_order: int = -1,
    ) -> list[ArtifactResponse]:
        """List all artifacts with pagination, scoped by workspace and permissions."""
        query = {}
        if workspace_id is not None:
            query["workspace_id"] = str(workspace_id)
        if allowed_artifact_ids is not None:
            query["artifact_id"] = {"$in": [str(aid) for aid in allowed_artifact_ids]}
        cursor = self.artifacts.find(query).sort(sort_by, sort_order).skip(skip).limit(limit)
        artifacts = []
        async for doc in cursor:
            # Map MongoDB _id (ObjectId) to artifact_id field
            doc["artifact_id"] = doc.get("artifact_id") or str(doc.pop("_id"))
            # Convert page IDs from strings to UUIDs
            if doc.get("pages"):
                doc["pages"] = tuple(UUID(page_id) for page_id in doc["pages"])
            else:
                doc["pages"] = ()
            artifacts.append(ArtifactResponse(**doc))
        return artifacts

    # ── DashboardReadModel implementation ────────────────────────────

    async def get_dashboard_stats(
        self,
        workspace_id: UUID | None = None,
        allowed_artifact_ids: list[UUID] | None = None,
    ) -> DashboardStatsResponse:
        """Aggregate workspace statistics with a short TTL cache."""
        cache_key = (
            str(workspace_id),
            frozenset(str(aid) for aid in allowed_artifact_ids)
            if allowed_artifact_ids is not None
            else None,
        )
        now = time.monotonic()
        cached = _dashboard_cache.get(cache_key)
        if cached and now - cached[0] < _DASHBOARD_CACHE_TTL:
            return cached[1]

        # Build workspace + permission filter (shared with other queries)
        query: dict = {}
        if workspace_id is not None:
            query["workspace_id"] = str(workspace_id)
        if allowed_artifact_ids is not None:
            query["artifact_id"] = {"$in": [str(aid) for aid in allowed_artifact_ids]}

        # Artifact-level stats: count, page total, summary count
        artifact_pipeline: list[dict] = [
            {"$match": query},
            {
                "$group": {
                    "_id": None,
                    "total_artifacts": {"$sum": 1},
                    "total_pages": {
                        "$sum": {"$size": {"$ifNull": ["$pages", []]}},
                    },
                    "with_summary": {
                        "$sum": {
                            "$cond": [
                                {
                                    "$and": [
                                        {
                                            "$ne": [
                                                {"$ifNull": ["$summary_candidate.summary", None]},
                                                None,
                                            ],
                                        },
                                        {"$ne": ["$summary_candidate.summary", ""]},
                                    ],
                                },
                                1,
                                0,
                            ],
                        },
                    },
                },
            },
        ]
        artifact_result = await self.artifacts.aggregate(artifact_pipeline).to_list(1)
        artifact_stats = artifact_result[0] if artifact_result else {}

        # Page-level stats: compound mention count (pages have workspace_id)
        page_query: dict = {}
        if workspace_id is not None:
            page_query["workspace_id"] = str(workspace_id)
        if allowed_artifact_ids is not None:
            page_query["artifact_id"] = {"$in": [str(aid) for aid in allowed_artifact_ids]}

        compound_pipeline: list[dict] = [
            {"$match": page_query},
            {
                "$group": {
                    "_id": None,
                    "total_compounds": {
                        "$sum": {"$size": {"$ifNull": ["$compound_mentions", []]}},
                    },
                },
            },
        ]
        compound_result = await self.pages.aggregate(compound_pipeline).to_list(1)
        compound_stats = compound_result[0] if compound_result else {}

        stats = DashboardStatsResponse(
            total_artifacts=artifact_stats.get("total_artifacts", 0),
            total_pages=artifact_stats.get("total_pages", 0),
            total_compounds=compound_stats.get("total_compounds", 0),
            with_summary=artifact_stats.get("with_summary", 0),
        )
        _dashboard_cache[cache_key] = (now, stats)
        return stats

    # ── TagBrowseReadModel implementation ────────────────────────────

    def _browse_base_match(
        self,
        workspace_id: UUID | None,
        allowed_artifact_ids: list[UUID] | None,
    ) -> dict:
        """Build the common $match stage for workspace + permission filtering."""
        match: dict = {}
        if workspace_id is not None:
            match["workspace_id"] = str(workspace_id)
        if allowed_artifact_ids is not None:
            match["artifact_id"] = {"$in": [str(aid) for aid in allowed_artifact_ids]}
        return match

    async def get_tag_categories(
        self,
        workspace_id: UUID | None = None,
        limit: int = 5,
        sticky_categories: list[str] | None = None,
        allowed_artifact_ids: list[UUID] | None = None,
    ) -> BrowseCategoriesResponse:
        # Counted from the artifacts the caller may open, the way the folders list
        # them. (The tag dictionary spans every artifact and holds merged compound
        # aliases, which are searchable but not folders.)
        base = self._browse_base_match(workspace_id, allowed_artifact_ids)
        stats = await asyncio.gather(
            self._category_counts(
                base, "$tag_mentions", "$tag_mentions.entity_type", {"$toLower": "$tag_mentions.tag"}
            ),
            self._category_counts(
                {**base, "author_mentions.0": {"$exists": True}},
                "$author_mentions",
                "author",
                {"$toLower": "$author_mentions.name"},
            ),
            self._category_counts(
                {**base, "presentation_date.date": {"$ne": None}},
                None,
                "date",
                {"$substrCP": [_PRESENTATION_DATE, 0, 4]},  # date folders are years
            ),
        )
        raw_stats = [item for found in stats for item in found]

        categories: dict[str, TagCategoryDTO] = {}
        for item in raw_stats:
            et = item["_id"]
            categories[et] = TagCategoryDTO(
                entity_type=et,
                display_name=ENTITY_TYPE_DISPLAY_NAMES.get(et, et.replace("_", " ").title()),
                artifact_count=item["artifact_count"],
                distinct_count=item["distinct_count"],
            )

        # Inject sticky categories (always present even if count 0)
        for sticky in sticky_categories or []:
            if sticky not in categories:
                categories[sticky] = TagCategoryDTO(
                    entity_type=sticky,
                    display_name=ENTITY_TYPE_DISPLAY_NAMES.get(
                        sticky,
                        sticky.replace("_", " ").title(),
                    ),
                    artifact_count=0,
                    distinct_count=0,
                )

        # Sort: sticky categories first (in config order), then rest by artifact_count desc
        sticky_set = set(sticky_categories or [])
        sticky_order = {cat: i for i, cat in enumerate(sticky_categories or [])}

        sticky_cats = sorted(
            (c for c in categories.values() if c.entity_type in sticky_set),
            key=lambda c: sticky_order.get(c.entity_type, 0),
        )
        rest_cats = sorted(
            (c for c in categories.values() if c.entity_type not in sticky_set),
            key=lambda c: c.artifact_count,
            reverse=True,
        )
        sorted_cats = sticky_cats + rest_cats

        total = await self.artifacts.count_documents(base)

        return BrowseCategoriesResponse(
            categories=sorted_cats[:limit],
            total_artifacts=total,
        )

    async def _category_counts(
        self, match: dict, unwind: str | None, entity_type: str, value: dict
    ) -> list[dict]:
        """Per entity type: distinct folder values, and distinct artifacts across them."""
        pipeline: list[dict] = [{"$match": match}]
        if unwind:
            pipeline.append({"$unwind": unwind})
        pipeline += [
            {
                "$group": {
                    "_id": {"et": entity_type, "v": value},
                    "ids": {"$addToSet": "$artifact_id"},
                },
            },
            {"$group": {"_id": "$_id.et", "distinct_count": {"$sum": 1}, "ids": {"$push": "$ids"}}},
            {
                "$project": {
                    "distinct_count": 1,
                    "artifact_count": {
                        "$size": {
                            "$reduce": {
                                "input": "$ids",
                                "initialValue": [],
                                "in": {"$setUnion": ["$$value", "$$this"]},
                            },
                        },
                    },
                },
            },
        ]
        return await self.artifacts.aggregate(pipeline).to_list(None)

    async def get_tag_folders(
        self,
        entity_type: str,
        workspace_id: UUID | None = None,
        parent: str | None = None,
        skip: int = 0,
        limit: int = 50,
        allowed_artifact_ids: list[UUID] | None = None,
    ) -> BrowseFoldersResponse:
        base_match = self._browse_base_match(workspace_id, allowed_artifact_ids)

        if entity_type == "author":
            folders = await self._get_author_folders(base_match, skip, limit)
        elif entity_type == "date":
            folders = await self._get_date_folders(base_match, parent, skip, limit)
        else:
            folders = await self._get_tag_folders(base_match, entity_type, skip, limit)

        return BrowseFoldersResponse(
            entity_type=entity_type,
            parent=parent,
            folders=folders,
            total_folders=len(folders),
        )

    async def _get_tag_folders(
        self,
        base_match: dict,
        entity_type: str,
        skip: int,
        limit: int,
    ) -> list[TagFolderDTO]:
        match_stage: dict = {**base_match, "tag_mentions.entity_type": entity_type}
        pipeline: list[dict] = [
            {"$match": match_stage},
            {"$unwind": "$tag_mentions"},
            {"$match": {"tag_mentions.entity_type": entity_type}},
            {
                "$group": {
                    "_id": {"$toLower": "$tag_mentions.tag"},
                    "display_name": {"$first": "$tag_mentions.tag"},
                    "artifact_ids": {"$addToSet": "$artifact_id"},
                },
            },
            {
                "$project": {
                    "tag_value": "$_id",
                    "display_name": 1,
                    "artifact_count": {"$size": "$artifact_ids"},
                },
            },
            {"$sort": {"artifact_count": -1}},
            {"$skip": skip},
            {"$limit": limit},
        ]
        docs = await self.artifacts.aggregate(pipeline).to_list(limit)
        return [
            TagFolderDTO(
                tag_value=d["tag_value"],
                display_name=d["display_name"],
                artifact_count=d["artifact_count"],
            )
            for d in docs
        ]

    async def _get_author_folders(
        self,
        base_match: dict,
        skip: int,
        limit: int,
    ) -> list[TagFolderDTO]:
        match_stage: dict = {**base_match, "author_mentions.0": {"$exists": True}}
        pipeline: list[dict] = [
            {"$match": match_stage},
            {"$unwind": "$author_mentions"},
            {
                "$group": {
                    "_id": {"$toLower": "$author_mentions.name"},
                    "display_name": {"$first": "$author_mentions.name"},
                    "artifact_ids": {"$addToSet": "$artifact_id"},
                },
            },
            {
                "$project": {
                    "tag_value": "$_id",
                    "display_name": 1,
                    "artifact_count": {"$size": "$artifact_ids"},
                },
            },
            {"$sort": {"artifact_count": -1}},
            {"$skip": skip},
            {"$limit": limit},
        ]
        docs = await self.artifacts.aggregate(pipeline).to_list(limit)
        return [
            TagFolderDTO(
                tag_value=d["tag_value"],
                display_name=d["display_name"],
                artifact_count=d["artifact_count"],
            )
            for d in docs
        ]

    async def _get_date_folders(
        self,
        base_match: dict,
        parent: str | None,
        skip: int,
        limit: int,
    ) -> list[TagFolderDTO]:
        match_stage: dict = {**base_match, "presentation_date.date": {"$ne": None}}

        if parent is None:
            # Group by year
            pipeline: list[dict] = [
                {"$match": match_stage},
                {
                    "$group": {
                        "_id": {"$substrCP": [_PRESENTATION_DATE, 0, 4]},
                        "artifact_ids": {"$addToSet": "$artifact_id"},
                    },
                },
                {
                    "$project": {
                        "tag_value": "$_id",
                        "display_name": "$_id",
                        "artifact_count": {"$size": "$artifact_ids"},
                    },
                },
                {"$sort": {"tag_value": -1}},
                {"$skip": skip},
                {"$limit": limit},
            ]
            docs = await self.artifacts.aggregate(pipeline).to_list(limit)
            return [
                TagFolderDTO(
                    tag_value=d["tag_value"],
                    display_name=d["display_name"],
                    artifact_count=d["artifact_count"],
                    has_children=True,
                )
                for d in docs
            ]
        # Group by month within a year
        year = int(parent)
        start = datetime(year, 1, 1, tzinfo=UTC).isoformat()
        end = datetime(year + 1, 1, 1, tzinfo=UTC).isoformat()
        match_stage["presentation_date.date"] = {"$gte": start, "$lt": end}

        month_names = [
            "",
            "January",
            "February",
            "March",
            "April",
            "May",
            "June",
            "July",
            "August",
            "September",
            "October",
            "November",
            "December",
        ]

        pipeline = [
            {"$match": match_stage},
            {
                "$group": {
                    "_id": {"$toInt": {"$substrCP": [_PRESENTATION_DATE, 5, 2]}},
                    "artifact_ids": {"$addToSet": "$artifact_id"},
                },
            },
            {
                "$project": {
                    "month_num": "$_id",
                    "artifact_count": {"$size": "$artifact_ids"},
                },
            },
            {"$sort": {"month_num": 1}},
            {"$skip": skip},
            {"$limit": limit},
        ]
        docs = await self.artifacts.aggregate(pipeline).to_list(limit)
        return [
            TagFolderDTO(
                tag_value=f"{parent}-{d['month_num']:02d}",
                display_name=month_names[d["month_num"]],
                artifact_count=d["artifact_count"],
            )
            for d in docs
        ]

    async def get_folder_artifacts(
        self,
        entity_type: str,
        tag_value: str,
        workspace_id: UUID | None = None,
        skip: int = 0,
        limit: int = 50,
        allowed_artifact_ids: list[UUID] | None = None,
    ) -> list[ArtifactBrowseItemDTO]:
        base_match = self._browse_base_match(workspace_id, allowed_artifact_ids)

        if entity_type == "author":
            return await self._get_folder_artifacts_simple(
                query={
                    **base_match,
                    "author_mentions": {
                        "$elemMatch": {"name": {"$regex": f"^{tag_value}$", "$options": "i"}},
                    },
                },
                skip=skip,
                limit=limit,
            )

        if entity_type == "date":
            query = {**base_match}
            if "-" in tag_value:
                year, month = tag_value.split("-", 1)
                month_int = int(month)
                start = datetime(int(year), month_int, 1, tzinfo=UTC).isoformat()
                if month_int == 12:
                    end = datetime(int(year) + 1, 1, 1, tzinfo=UTC).isoformat()
                else:
                    end = datetime(int(year), month_int + 1, 1, tzinfo=UTC).isoformat()
                query["presentation_date.date"] = {"$gte": start, "$lt": end}
            else:
                year_int = int(tag_value)
                start = datetime(year_int, 1, 1, tzinfo=UTC).isoformat()
                end = datetime(year_int + 1, 1, 1, tzinfo=UTC).isoformat()
                query["presentation_date.date"] = {"$gte": start, "$lt": end}
            return await self._get_folder_artifacts_simple(query=query, skip=skip, limit=limit)

        # NER tag browse — use aggregation to extract page-level provenance
        return await self._get_folder_artifacts_with_provenance(
            base_match=base_match,
            entity_type=entity_type,
            tag_value=tag_value,
            skip=skip,
            limit=limit,
        )

    async def _get_folder_artifacts_simple(
        self,
        query: dict,
        skip: int,
        limit: int,
    ) -> list[ArtifactBrowseItemDTO]:
        """Fetch folder artifacts without tag provenance (authors, dates)."""
        projection = {
            "artifact_id": 1,
            "title_mention.title": 1,
            "source_filename": 1,
            "artifact_type": 1,
            "pages": 1,
            "presentation_date.date": 1,
            "author_mentions.name": 1,
            "_id": 0,
        }
        cursor = self.artifacts.find(query, projection).skip(skip).limit(limit)
        return [self._doc_to_browse_item(doc) async for doc in cursor]

    async def _get_folder_artifacts_with_provenance(
        self,
        base_match: dict,
        entity_type: str,
        tag_value: str,
        skip: int,
        limit: int,
    ) -> list[ArtifactBrowseItemDTO]:
        """Fetch folder artifacts with page-level provenance for the browsed tag."""
        match_stage = {
            **base_match,
            "tag_mentions": {
                "$elemMatch": {
                    "entity_type": entity_type,
                    "tag": {"$regex": f"^{tag_value}$", "$options": "i"},
                },
            },
        }

        pipeline: list[dict] = [
            {"$match": match_stage},
            # Extract the matched tag's sources array
            {
                "$addFields": {
                    "_matched_tag": {
                        "$arrayElemAt": [
                            {
                                "$filter": {
                                    "input": {"$ifNull": ["$tag_mentions", []]},
                                    "cond": {
                                        "$and": [
                                            {"$eq": ["$$this.entity_type", entity_type]},
                                            {"$eq": [{"$toLower": "$$this.tag"}, tag_value]},
                                        ],
                                    },
                                },
                            },
                            0,
                        ],
                    },
                },
            },
            {
                "$project": {
                    "artifact_id": 1,
                    "title_mention.title": 1,
                    "source_filename": 1,
                    "artifact_type": 1,
                    "pages": 1,
                    "presentation_date.date": 1,
                    "author_mentions.name": 1,
                    "tag_page_sources": {"$ifNull": ["$_matched_tag.sources", []]},
                    "_id": 0,
                },
            },
            {"$skip": skip},
            {"$limit": limit},
        ]

        items: list[ArtifactBrowseItemDTO] = []
        async for doc in self.artifacts.aggregate(pipeline):
            item = self._doc_to_browse_item(doc)
            # Attach provenance from the aggregation pipeline
            raw_sources = doc.get("tag_page_sources", [])
            if raw_sources:
                item.tag_page_sources = [
                    TagPageSource(
                        page_id=s["page_id"],
                        page_index=s["page_index"],
                    )
                    for s in raw_sources
                    if "page_id" in s and "page_index" in s
                ]
            items.append(item)
        return items

    @staticmethod
    def _doc_to_browse_item(doc: dict) -> ArtifactBrowseItemDTO:
        """Convert a MongoDB document to an ArtifactBrowseItemDTO."""
        pd = doc.get("presentation_date", {})
        pd_date = pd.get("date") if pd else None
        return ArtifactBrowseItemDTO(
            artifact_id=doc["artifact_id"],
            title=doc.get("title_mention", {}).get("title") if doc.get("title_mention") else None,
            source_filename=doc.get("source_filename"),
            artifact_type=doc.get("artifact_type", "UNCLASSIFIED"),
            page_count=len(doc.get("pages", [])),
            presentation_date=pd_date,
            author_names=[a["name"] for a in doc.get("author_mentions", [])],
        )

    async def suggest_tags(
        self,
        query: str,
        workspace_id: UUID | None = None,
        limit: int = 10,
        allowed_artifact_ids: list[UUID] | None = None,
    ) -> list[dict[str, str]]:
        """Suggest tags matching a prefix query (case-insensitive) from tag dictionary."""
        import re

        escaped = re.escape(query)
        match: dict = {"tag_normalized": {"$regex": escaped, "$options": "i"}}
        if workspace_id is not None:
            match["workspace_id"] = str(workspace_id)

        rows = await self._top_tags(match, limit, allowed_artifact_ids)
        return [{"tag": r["tag"], "entity_type": r["entity_type"]} for r in rows]

    async def _top_tags(
        self,
        match: dict,
        limit: int,
        allowed_artifact_ids: list[UUID] | None,
    ) -> list[dict]:
        """Dictionary entries matching ``match``, most used first.

        The dictionary spans the whole workspace, so for a restricted caller the
        entries, their counts and their order all come from the artifacts that
        caller can open.
        """
        if allowed_artifact_ids is None:
            fields = {"tag": 1, "entity_type": 1, "artifact_count": 1, "_id": 0}
            cursor = self.tag_dictionary.find(match, fields).sort("artifact_count", -1)
            return await cursor.limit(limit).to_list(limit)

        # Counted by grouping, not $setIntersection: that rescans the caller's whole
        # list for every tag, which takes seconds once the list reaches thousands.
        visible = {"artifact_ids": {"$in": [str(aid) for aid in allowed_artifact_ids]}}
        pipeline = [
            {"$match": {**match, **visible}},
            {"$unwind": "$artifact_ids"},
            {"$match": visible},
            {
                "$group": {
                    "_id": "$_id",
                    "tag": {"$first": "$tag"},
                    "entity_type": {"$first": "$entity_type"},
                    "artifact_count": {"$sum": 1},
                },
            },
            {"$sort": {"artifact_count": -1}},
            {"$limit": limit},
            {"$project": {"_id": 0}},
        ]
        return await self.tag_dictionary.aggregate(pipeline).to_list(limit)

    async def ensure_browse_indexes(self) -> None:
        """Create indexes to support browse aggregation pipelines. Idempotent."""
        await self.artifacts.create_index(
            [("workspace_id", 1), ("tag_mentions.entity_type", 1), ("tag_mentions.tag", 1)],
            name="idx_browse_tags",
        )
        await self.artifacts.create_index(
            [
                ("workspace_id", 1),
                ("tag_mentions.entity_type", 1),
                ("tag_mentions.tag_normalized", 1),
            ],
            name="idx_browse_tags_normalized",
        )
        await self.artifacts.create_index(
            [("workspace_id", 1), ("author_mentions.name", 1)],
            name="idx_browse_authors",
        )
        await self.artifacts.create_index(
            [("workspace_id", 1), ("presentation_date.date", 1)],
            name="idx_browse_dates",
        )

        # Tag dictionary indexes
        await self.tag_dictionary.create_index(
            [("workspace_id", 1), ("tag_normalized", 1)],
            name="idx_tagdict_autocomplete",
        )
        await self.tag_dictionary.create_index(
            [("workspace_id", 1), ("entity_type", 1), ("artifact_count", -1)],
            name="idx_tagdict_popular",
        )
        await self.tag_dictionary.create_index(
            [("workspace_id", 1), ("entity_type", 1), ("tag_normalized", 1)],
            unique=True,
            name="idx_tagdict_unique",
        )

    # ── TagDictionaryReadModel implementation ────────────────────────

    async def get_popular_tags(
        self,
        workspace_id: UUID | None = None,
        entity_type: str | None = None,
        limit: int = 10,
        allowed_artifact_ids: list[UUID] | None = None,
    ) -> list[dict]:
        """Return the most popular tags, optionally filtered by entity_type."""
        match: dict = {}
        if workspace_id is not None:
            match["workspace_id"] = str(workspace_id)
        if entity_type is not None:
            match["entity_type"] = entity_type

        return await self._top_tags(match, limit, allowed_artifact_ids)

    async def get_category_stats(
        self,
        workspace_id: UUID | None = None,
    ) -> list[dict]:
        """Aggregate category stats from the tag dictionary."""
        match: dict = {}
        if workspace_id is not None:
            match["workspace_id"] = str(workspace_id)

        pipeline: list[dict] = []
        if match:
            pipeline.append({"$match": match})

        pipeline.append(
            {
                "$group": {
                    "_id": "$entity_type",
                    "total_artifact_count": {"$sum": "$artifact_count"},
                    "distinct_count": {"$sum": 1},
                },
            },
        )

        return await self.tag_dictionary.aggregate(pipeline).to_list(100)

    async def get_artifact_ids_for_tag(
        self,
        tag: str,
        entity_type: str | None = None,
        workspace_id: UUID | None = None,
    ) -> list[str]:
        """Return artifact IDs that have this tag in the tag dictionary."""
        import re as _re

        escaped = _re.escape(tag)
        query: dict = {"tag_normalized": {"$regex": f"^{escaped}$", "$options": "i"}}
        if entity_type is not None:
            query["entity_type"] = entity_type
        if workspace_id is not None:
            query["workspace_id"] = str(workspace_id)

        doc = await self.tag_dictionary.find_one(query, {"artifact_ids": 1, "_id": 0})
        if doc and "artifact_ids" in doc:
            return doc["artifact_ids"]
        return []
