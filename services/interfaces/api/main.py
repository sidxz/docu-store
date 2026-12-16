"""Main FastAPI application."""

import asyncio
import contextlib
import importlib
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from infrastructure.auth import duar, register_service_actions
from infrastructure.config import settings
from infrastructure.llm.prompt_repositories.langfuse_prompt_sync import start_bundled_prompt_sync
from infrastructure.logging import setup_logging
from interfaces.api.routes.artifact_routes import router as artifact_router
from interfaces.api.routes.auth_routes import router as auth_router
from interfaces.api.routes.browse_routes import router as browse_router
from interfaces.api.routes.chat_routes import router as chat_router
from interfaces.api.routes.compound_routes import router as compound_router
from interfaces.api.routes.dashboard_routes import router as dashboard_router
from interfaces.api.routes.folder_routes import router as folder_router
from interfaces.api.routes.health_routes import router as health_router
from interfaces.api.routes.literature_routes import router as literature_router
from interfaces.api.routes.page_routes import router as page_router
from interfaces.api.routes.search_routes import router as search_router
from interfaces.api.routes.stats_routes import router as stats_router
from interfaces.api.routes.user_routes import router as user_router
from interfaces.api.routes.workspace_routes import router as workspace_router

# Configure structured logging
setup_logging("API Server")

logger = structlog.get_logger()

# What init_chat_model imports lazily for each provider in model_builder._PROVIDER_MAP.
_LLM_SDK_MODULES = (
    "langchain_openai",
    "langchain_anthropic",
    "langchain_google_genai",
    "langchain_ollama",
    "openai.resources",
    "anthropic.resources",
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Handle application startup and shutdown."""
    async with duar.lifespan(app):
        logger.info("app_starting", env=settings.app_env)

        # Register RBAC action definitions best-effort — never block boot if
        # Duar is slow/down (the SDK ctor-actions path would be fatal).
        await register_service_actions(duar)

        # Publish this release's prompts to Langfuse in the background. Boot never
        # waits on Langfuse; the sync retries until it answers.
        prompt_sync_task = start_bundled_prompt_sync(settings)

        stale_vectors = 0  # vectors left over from a previous embedding model

        # Initialize Qdrant collections on startup
        try:
            # The cached container requests use: a separate create_container()
            # here would warm models no request ever sees, and load them twice.
            from interfaces.dependencies import get_container

            container = get_container()

            from application.ports.vector_store import VectorStore

            vector_store = container[VectorStore]
            await vector_store.ensure_collection_exists()
            logger.info("qdrant_page_collection_initialized")

            # A changed EMBEDDING_MODEL_NAME leaves the stored vectors in the old
            # model's space: queries still return results, just meaningless ones.
            from application.ports.embedding_generator import EmbeddingGenerator
            from application.services.embedding_models import EMBEDDING_MODELS

            server_model = str(
                (await container[EmbeddingGenerator].get_model_info()).get("model_name")
            )
            stale_vectors = await vector_store.count_vectors_not_from(
                [server_model, *EMBEDDING_MODELS]
            )
            if stale_vectors:
                logger.error(
                    "embedding_model_mismatch",
                    stale_vectors=stale_vectors,
                    model=server_model,
                    action="Re-embed documents (Settings → Status) or restore EMBEDDING_MODEL_NAME",
                )

            from application.ports.compound_vector_store import CompoundVectorStore

            compound_vector_store = container[CompoundVectorStore]
            await compound_vector_store.ensure_compound_collection_exists()
            logger.info("qdrant_compound_collection_initialized")

            from application.ports.summary_vector_store import SummaryVectorStore

            summary_vector_store = container[SummaryVectorStore]
            await summary_vector_store.ensure_collection_exists()
            logger.info("qdrant_summary_collection_initialized")

            # Ensure MongoDB browse indexes
            from application.ports.repositories.tag_browse_read_model import (
                TagBrowseReadModel,
            )

            browse_read_model = container[TagBrowseReadModel]
            await browse_read_model.ensure_browse_indexes()
            logger.info("mongodb_browse_indexes_initialized")

            # Ensure user preferences & activity indexes
            from application.ports.repositories.user_preferences_store import (
                UserPreferencesStore,
            )

            user_store = container[UserPreferencesStore]
            await user_store.ensure_indexes()
            logger.info("mongodb_user_indexes_initialized")

            # Ensure chat indexes
            from application.ports.chat_repository import ChatRepository

            chat_repo = container[ChatRepository]
            await chat_repo.ensure_indexes()
            logger.info("mongodb_chat_indexes_initialized")

            # Ensure token usage ledger indexes
            from application.ports.token_usage_store import TokenUsageStore

            usage_store = container[TokenUsageStore]
            await usage_store.ensure_indexes()
            logger.info("mongodb_token_usage_indexes_initialized")

            # Ensure token limit indexes
            from application.ports.token_limit_store import TokenLimitStore

            limit_store = container[TokenLimitStore]
            await limit_store.ensure_indexes()
            logger.info("mongodb_token_limits_indexes_initialized")

            # Ensure per-user LLM provider indexes (no-op on the Null store)
            from application.ports.user_llm_config import UserLLMConfigStore

            await container[UserLLMConfigStore].ensure_indexes()
            logger.info("mongodb_user_llm_providers_indexes_initialized")

            # Ensure workflow status cache indexes
            from application.ports.workflow_status_cache import WorkflowStatusCache

            workflow_cache = container[WorkflowStatusCache]
            await workflow_cache.ensure_indexes()
            logger.info("mongodb_workflow_cache_indexes_initialized")
        except Exception as e:
            logger.warning("qdrant_initialization_failed", error=str(e))
            # Don't fail startup - embedding features will just be unavailable

        # Load every request-path model before serving, so no request pays the
        # load (up to a minute each). Kept out of the block above: a failed index
        # step must not skip it. Each model is independent and best-effort.
        from application.ports.embedding_generator import EmbeddingGenerator
        from application.ports.reranker import Reranker
        from application.ports.structured_extractor import StructuredExtractorPort
        from infrastructure.embeddings.chemberta_generator import ChemBertaEmbeddingGenerator

        warmups = {
            "embedding": lambda: container[EmbeddingGenerator].get_model_info(),
            "chemberta": lambda: asyncio.to_thread(
                container[ChemBertaEmbeddingGenerator]._encode_batch, ["C"]
            ),
            # A real extraction, not just the load: the first forward pass does
            # one-time native setup that can hold the GIL for seconds mid-request.
            "gliner2": lambda: container[StructuredExtractorPort].extract(
                "Warm-up text", ["document_title::str::The title"]
            ),
            # Not a model: the first chat-model build imports ~1,200 provider SDK
            # modules (~1 s) on the event loop. Which provider a workspace uses is
            # only known per request, so import them all here.
            "llm_sdks": lambda: asyncio.to_thread(
                lambda: [importlib.import_module(m) for m in _LLM_SDK_MODULES]
            ),
        }
        if settings.reranker_enabled:
            warmups["reranker"] = lambda: asyncio.to_thread(
                container[Reranker]._ensure_model_loaded
            )
        for model, warm in warmups.items():
            try:
                await warm()
                logger.info("model_warmed_up", model=model)
            except Exception as e:
                logger.warning("model_warmup_failed", model=model, error=str(e))

        # Ensure heartbeat indexes and start API heartbeat reporter
        from application.dtos.health_dtos import ModelStatus
        from application.ports.worker_heartbeat_store import WorkerHeartbeatStore
        from infrastructure.health.heartbeat_reader import MongoHeartbeatReader
        from infrastructure.health.heartbeat_reporter import HeartbeatReporter

        heartbeat_task = None
        try:
            # Ensure TTL index
            heartbeat_reader = container[WorkerHeartbeatStore]
            if isinstance(heartbeat_reader, MongoHeartbeatReader):
                await heartbeat_reader.ensure_indexes()

            # Resolve models from container (safe even if warm-up failed above)
            _hb_embedding = container[EmbeddingGenerator]
            _hb_chemberta = container[ChemBertaEmbeddingGenerator]
            _hb_reranker = container[Reranker]

            # Model info providers for the API process
            async def _check_text_embedding() -> ModelStatus:
                info = await _hb_embedding.get_model_info()
                return ModelStatus(
                    name="Text Embedding",
                    loaded=True,
                    device=str(info.get("device", "unknown")),
                    model_name=str(info.get("model_name", "unknown")),
                    inference_ok=True,
                    error=f"{stale_vectors} stored vectors come from a different embedding "
                    "model; re-embed documents"
                    if stale_vectors
                    else None,
                )

            async def _check_chemberta() -> ModelStatus:
                info = await _hb_chemberta.get_model_info()
                return ModelStatus(
                    name="SMILES Embedding (ChemBERTa)",
                    loaded=True,
                    device=str(info.get("device", "unknown")),
                    model_name=str(info.get("model_name", "unknown")),
                    inference_ok=True,
                )

            async def _check_reranker() -> ModelStatus:
                if not settings.reranker_enabled or _hb_reranker is None:
                    return ModelStatus(
                        name="Reranker",
                        loaded=False,
                        device="none",
                        model_name="disabled",
                    )
                return ModelStatus(
                    name="Reranker",
                    loaded=getattr(_hb_reranker, "_model", None) is not None,
                    device=str(getattr(_hb_reranker, "device", settings.reranker_device)),
                    model_name=str(
                        getattr(_hb_reranker, "model_name", settings.reranker_model_name),
                    ),
                    inference_ok=True,
                )

            reporter = HeartbeatReporter(
                mongo_uri=settings.mongo_uri,
                mongo_db=settings.mongo_db,
                worker_type="api_server",
                worker_name="API Server",
                interval_seconds=settings.worker_heartbeat_interval_seconds,
                model_info_providers=[_check_text_embedding, _check_chemberta, _check_reranker],
            )
            heartbeat_task = asyncio.create_task(reporter.run_forever())
            logger.info("api_heartbeat_reporter_started")
        except Exception:
            logger.warning("api_heartbeat_reporter_failed", exc_info=True)

        logger.info("app_ready")

        yield

        # Cleanup
        for task in (heartbeat_task, prompt_sync_task):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        logger.info("app_shutting_down")
        logger.info("app_stopped")


def create_app() -> FastAPI:
    """Create and configure FastAPI application."""
    app = FastAPI(
        title=settings.app_name,
        description="DocuStore API",
        version="1.0.0",
        lifespan=lifespan,
    )

    # Request timing middleware — wraps every request with duration headers + logging
    from interfaces.api.middleware.timing_middleware import TimingMiddleware

    app.add_middleware(TimingMiddleware)

    # Body cap — inside CORS so the browser can read the 413.
    from interfaces.api.middleware.body_size_limit import BodySizeLimitMiddleware

    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_upload_mb * 2**20)

    # Duar auth middleware — protects all routes except excluded paths
    # NOTE: Starlette middleware is LIFO — last added runs first.
    # Duar must be added BEFORE CORS so that CORS runs first and adds
    # Access-Control-Allow-* headers to ALL responses, including 401s.
    # /auth/mint is the pre-auth credential-issuance step (CLI token minting) —
    # it must NOT require an authz token, so it is excluded from the middleware.
    duar.protect(
        app,
        exclude_paths=["/health", "/docs", "/openapi.json", "/auth/mint"],
    )

    # CORS middleware — added last so it runs first (wraps everything, including auth errors)
    # Callers authenticate with headers they add themselves, never with cookies, so
    # any origin may call but no browser attaches a user's credentials for it.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Security headers — added last so they are outermost and reach every
    # response, including CORS preflights and Duar 401s.
    from interfaces.api.middleware.security_headers import SecurityHeadersMiddleware

    app.add_middleware(SecurityHeadersMiddleware)

    # Include routers
    app.include_router(artifact_router)
    app.include_router(auth_router)
    app.include_router(browse_router)
    app.include_router(chat_router)
    app.include_router(compound_router)
    app.include_router(dashboard_router)
    app.include_router(folder_router)
    app.include_router(health_router)
    app.include_router(literature_router)
    app.include_router(page_router)
    app.include_router(search_router)
    app.include_router(stats_router)
    app.include_router(user_router)
    app.include_router(workspace_router)

    @app.get("/health")
    async def health_check() -> dict[str, str]:
        """Health check endpoint."""
        return {"status": "healthy"}

    # Plugin routes — mount dynamically from enabled plugins
    _mount_plugin_routes(app)

    return app


def _mount_plugin_routes(app: FastAPI) -> None:
    """Discover enabled plugins and mount their API routers."""
    try:
        from infrastructure.plugins.context import DefaultPluginContext
        from infrastructure.plugins.loader import discover_plugins

        enabled = settings.enabled_plugins_list
        if not enabled:
            return

        registry = discover_plugins(enabled, settings.plugin_dir)
        if len(registry) == 0:
            return

        # Minimal context for route creation (routes mostly just read from MongoDB)
        context = DefaultPluginContext(
            page_read_model=None,
            artifact_read_model=None,
            smiles_validator=None,
            embedding_generator=None,
            mongo_db=None,
            temporal_client=None,
            plugin_config={},
        )

        for manifest in registry.list_manifests():
            if manifest.has_api_routes and manifest.api_prefix:
                plugin = registry.get_plugin(manifest.name)
                router = plugin.create_router(context)
                if router:
                    app.include_router(router, prefix=manifest.api_prefix, tags=[manifest.name])
                    logger.info(
                        "plugin_router_mounted",
                        plugin=manifest.name,
                        prefix=manifest.api_prefix,
                    )

        # Plugin discovery endpoint
        manifests = registry.list_manifests()

        @app.get("/plugins")
        async def list_plugins() -> list[dict]:
            """List all enabled plugins and their manifests."""
            return [m.model_dump() for m in manifests]

    except Exception:
        logger.warning("plugin_routes_mount_failed", exc_info=True)


# Create app instance
app = create_app()
