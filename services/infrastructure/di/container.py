from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from eventsourcing.application import Application
from lagom import Container
from motor.motor_asyncio import AsyncIOMotorClient

from application.ports.blob_store import BlobStore
from application.ports.compound_vector_store import CompoundVectorStore
from application.ports.cser_service import CserService
from application.ports.embedding_generator import EmbeddingGenerator
from application.ports.external_event_publisher import ExternalEventPublisher
from application.ports.llm_client import LLMClientPort
from application.ports.ner_extractor import NERExtractorPort
from application.ports.office_converter import OfficeToPdfConverter
from application.ports.permission_registrar import PermissionRegistrar
from application.ports.prompt_repository import PromptRepositoryPort
from application.ports.repositories.artifact_read_models import ArtifactReadModel
from application.ports.repositories.artifact_repository import ArtifactRepository
from application.ports.repositories.dashboard_read_models import DashboardReadModel
from application.ports.repositories.page_read_models import PageReadModel
from application.ports.repositories.page_repository import PageRepository
from application.ports.reranker import Reranker
from application.ports.smiles_validator import SmilesValidator
from application.ports.sparse_embedding_generator import SparseEmbeddingGenerator
from application.ports.structured_extractor import StructuredExtractorPort
from application.ports.summary_vector_store import SummaryVectorStore
from application.ports.text_chunker import TextChunker
from application.ports.title_extractor import TitleExtractorPort
from application.ports.user_llm_config import NullUserLLMConfigStore, UserLLMConfigStore
from application.ports.vector_store import VectorStore
from application.ports.workflow_orchestrator import WorkflowOrchestrator
from application.ports.workflow_status_cache import WorkflowStatusCache
from application.ports.workspace_chat_settings import WorkspaceChatSettingsStore
from application.ports.workspace_embedding_config import WorkspaceEmbeddingConfigStore
from application.ports.workspace_storage_limit_store import WorkspaceStorageLimitStore
from application.sagas.artifact_upload_saga import ArtifactUploadSaga
from application.services.compound_activity_query import CompoundActivityQuery
from application.services.llm_scope import UserLLMScope
from application.use_cases.aggregate_artifact_tags_use_case import AggregateArtifactTagsUseCase
from application.use_cases.artifact_use_cases import (
    AddPagesUseCase,
    CreateArtifactUseCase,
    DeleteArtifactUseCase,
    RemovePagesUseCase,
)
from application.use_cases.artifact_use_cases import (
    UpdateSummaryCandidateUseCase as UpdateArtifactSummaryCandidateUseCase,
)
from application.use_cases.blob_use_cases import UploadBlobUseCase
from application.use_cases.chat_folder_use_cases import (
    CreateFolderUseCase,
    DeleteFolderUseCase,
    ListFoldersUseCase,
    RenameFolderUseCase,
    SetConversationFolderUseCase,
)
from application.use_cases.chat_use_cases import (
    CreateConversationUseCase,
    DeleteConversationUseCase,
    GetConversationUseCase,
    GetUserTokenUsageUseCase,
    ListConversationsUseCase,
    ListRecentConversationsUseCase,
    RecordFeedbackUseCase,
    SendMessageUseCase,
)
from application.use_cases.compound_profile_use_case import GetCompoundProfileUseCase
from application.use_cases.compound_use_cases import ExtractCompoundMentionsUseCase
from application.use_cases.correct_metadata_use_cases import (
    CorrectArtifactMetadataUseCase,
    CorrectPageCompoundMentionsUseCase,
)
from application.use_cases.embedding_use_cases import (
    GeneratePageEmbeddingUseCase,
    SearchSimilarPagesUseCase,
)
from application.use_cases.extract_document_metadata_use_case import ExtractDocumentMetadataUseCase
from application.use_cases.extract_page_entities_use_case import ExtractPageEntitiesUseCase
from application.use_cases.literature_use_cases import (
    IngestLiteratureUseCase,
    SearchLiteratureUseCase,
)
from application.use_cases.page_use_cases import (
    AddCompoundMentionsUseCase,
    CreatePageUseCase,
    DeletePageUseCase,
    UpdateTagMentionsUseCase,
    UpdateTextMentionUseCase,
)
from application.use_cases.page_use_cases import (
    UpdateSummaryCandidateUseCase as UpdatePageSummaryCandidateUseCase,
)
from application.use_cases.parse_artifact_use_case import ParseArtifactUseCase
from application.use_cases.reconcile_compound_labels_use_case import (
    ReconcileCompoundLabelsUseCase,
)
from application.use_cases.search_use_cases import HierarchicalSearchUseCase, SearchSummariesUseCase
from application.use_cases.smiles_embedding_use_cases import EmbedCompoundSmilesUseCase
from application.use_cases.smiles_search_use_cases import SearchSimilarCompoundsUseCase
from application.use_cases.storage_limit_use_cases import (
    CheckStorageQuotaUseCase,
    GetWorkspaceStorageUseCase,
    cap_bytes_from_settings,
)
from application.use_cases.summarization_use_cases import (
    SummarizeArtifactUseCase,
    SummarizePageUseCase,
)
from application.use_cases.summary_embedding_use_cases import (
    EmbedArtifactSummaryUseCase,
    EmbedPageSummaryUseCase,
)
from application.use_cases.vector_metadata_use_cases import (
    SyncArtifactMetadataToVectorStoreUseCase,
    SyncPageTagsToVectorStoreUseCase,
)
from application.workflow_use_cases.trigger_artifact_parse_use_case import (
    TriggerArtifactParseUseCase,
)
from application.workflow_use_cases.trigger_artifact_summarization_use_case import (
    TriggerArtifactSummarizationUseCase,
)
from application.workflow_use_cases.trigger_artifact_summary_embedding_use_case import (
    TriggerArtifactSummaryEmbeddingUseCase,
)
from application.workflow_use_cases.trigger_artifact_tag_aggregation_use_case import (
    TriggerArtifactTagAggregationUseCase,
)
from application.workflow_use_cases.trigger_compound_extraction_use_case import (
    TriggerCompoundExtractionUseCase,
)
from application.workflow_use_cases.trigger_compound_label_reconciliation_use_case import (
    TriggerCompoundLabelReconciliationUseCase,
)
from application.workflow_use_cases.trigger_doc_metadata_extraction_use_case import (
    TriggerDocMetadataExtractionUseCase,
)
from application.workflow_use_cases.trigger_embedding_use_case import TriggerEmbeddingUseCase
from application.workflow_use_cases.trigger_ner_extraction_use_case import (
    TriggerNERExtractionUseCase,
)
from application.workflow_use_cases.trigger_page_summarization_use_case import (
    TriggerPageSummarizationUseCase,
)
from application.workflow_use_cases.trigger_page_summary_embedding_use_case import (
    TriggerPageSummaryEmbeddingUseCase,
)
from application.workflow_use_cases.trigger_resource_registration_use_case import (
    TriggerResourceRegistrationUseCase,
)
from application.workflow_use_cases.trigger_smiles_embedding_use_case import (
    TriggerSmilesEmbeddingUseCase,
)
from domain.value_objects.author_mention import AuthorMention
from domain.value_objects.blob_ref import BlobRef
from domain.value_objects.compound_mention import CompoundMention
from domain.value_objects.embedding_metadata import EmbeddingMetadata
from domain.value_objects.extraction_metadata import ExtractionMetadata
from domain.value_objects.mime_type import MimeType
from domain.value_objects.presentation_date import PresentationDate
from domain.value_objects.summary_candidate import SummaryCandidate
from domain.value_objects.tag_mention import TagMention
from domain.value_objects.text_mention import TextMention
from domain.value_objects.title_mention import TitleMention
from infrastructure.auth import duar
from infrastructure.blob_stores.fsspec_blob_store import FsspecBlobStore
from infrastructure.chat.run_registry import ChatRunRegistry
from infrastructure.chemistry.rdkit_smiles_validator import RdkitSmilesValidator
from infrastructure.config import Settings, settings, with_keepalive
from infrastructure.cser.cser_pipeline_service import CserPipelineService
from infrastructure.embeddings.api_embedding_generator import (
    ApiEmbeddingGenerator,
    env_embedding_spec,
)
from infrastructure.embeddings.chemberta_generator import ChemBertaEmbeddingGenerator
from infrastructure.embeddings.scoped_embedding_generator import ScopedEmbeddingGenerator
from infrastructure.embeddings.sentence_transformer_generator import SentenceTransformerGenerator
from infrastructure.embeddings.tfidf_sparse_generator import TfidfSparseGenerator
from infrastructure.event_projectors.event_projector import EventProjector
from infrastructure.event_sourced_repositories.artifact_repository import (
    EventSourcedArtifactRepository,
)
from infrastructure.event_sourced_repositories.page_repository import EventSourcedPageRepository
from infrastructure.file_services.font_title_extractor import FontTitleExtractor
from infrastructure.file_services.libreoffice_converter import LibreOfficeConverter
from infrastructure.file_services.subprocess_parse import SubprocessParser
from infrastructure.kafka.kafka_external_event_streamer import KafkaExternalEventPublisher
from infrastructure.kafka.kafka_publisher import KafkaPublisher
from infrastructure.literature.europe_pmc import EuropePmcClient
from infrastructure.llm.factory import (
    _resolve_api_key,
    _resolve_base_url,
    create_chat_llm_client,
    create_llm_client,
    create_prompt_repository,
    create_tool_calling_llm_client,
)
from infrastructure.ner.gliner2_extractor import GLiNER2Extractor
from infrastructure.ner.structflo_ner_extractor import StructfloNERExtractor
from infrastructure.permissions.duar_permission_registrar import DuarPermissionRegistrar
from infrastructure.read_repositories.mongo_read_model_materializer import (
    MongoReadModelMaterializer,
)
from infrastructure.read_repositories.mongo_read_repository import MongoReadRepository
from infrastructure.read_repositories.mongo_workflow_status_cache import MongoWorkflowStatusCache
from infrastructure.rerankers.cross_encoder_reranker import CrossEncoderReranker
from infrastructure.serialization.pydantic_transcoder import PydanticTranscoding
from infrastructure.temporal.caching_orchestrator import CachingWorkflowOrchestrator
from infrastructure.temporal.orchestrator import TemporalWorkflowOrchestrator
from infrastructure.text_chunkers.langchain_chunker import LangChainTextChunker
from infrastructure.vector_stores.compound_qdrant_store import CompoundQdrantStore
from infrastructure.vector_stores.qdrant_store import QdrantStore
from infrastructure.vector_stores.summary_qdrant_store import SummaryQdrantStore

if TYPE_CHECKING:
    from eventsourcing.persistence import JSONTranscoder


class DocuStoreApplication(Application):
    """Subclassing Application is the recommended way to register custom transcodings.

    This allows registering custom transcodings for Pydantic models in the latest
    versions of the eventsourcing library.
    """

    def register_transcodings(self, transcoder: JSONTranscoder) -> None:  # type: ignore[name-defined]
        super().register_transcodings(transcoder)
        transcoder.register(PydanticTranscoding(AuthorMention))
        transcoder.register(PydanticTranscoding(CompoundMention))
        transcoder.register(PydanticTranscoding(PresentationDate))
        transcoder.register(PydanticTranscoding(TitleMention))
        transcoder.register(PydanticTranscoding(SummaryCandidate))
        transcoder.register(PydanticTranscoding(TagMention))
        transcoder.register(PydanticTranscoding(TextMention))
        transcoder.register(PydanticTranscoding(ExtractionMetadata))
        transcoder.register(PydanticTranscoding(BlobRef))
        transcoder.register(PydanticTranscoding(EmbeddingMetadata))


def _fernet_for_user_keys(settings: Settings):
    """The Fernet keys for workspace LLM keys, or None when the feature is off.

    A missing/invalid secret with the flag on is a deployment error — surface
    it at boot, not on the first user's first upload.
    """
    if not settings.user_llm_keys_enabled:
        return None
    from infrastructure.read_repositories.mongo_user_llm_provider_store import user_llm_keys

    return user_llm_keys(settings.user_llm_keys_secret)


def create_container() -> Container:
    container = Container()
    container[Settings] = settings
    user_keys_fernet = _fernet_for_user_keys(settings)

    # Initialize our custom Application subclass
    docu_store_application = DocuStoreApplication(
        env={
            "PERSISTENCE_MODULE": "eventsourcing_kurrentdb",
            "KURRENTDB_URI": with_keepalive(settings.eventstoredb_uri),
        },
    )

    # Register Application instance
    container[Application] = docu_store_application

    # Register Repositories
    container[PageRepository] = lambda c: EventSourcedPageRepository(
        application=c[Application],
    )
    container[ArtifactRepository] = lambda c: EventSourcedArtifactRepository(
        application=c[Application],
    )

    # Blob storage (fsspec)
    blob_store_instance = FsspecBlobStore(
        base_url=settings.blob_base_url,
        storage_options=getattr(settings, "blob_storage_options", None),
    )
    container[BlobStore] = blob_store_instance

    # Register Kafka Publisher
    kafka_publisher_instance = (
        KafkaPublisher() if settings.enable_external_event_streaming else None
    )
    if kafka_publisher_instance:
        # Initialize the Kafka publisher connection in a sync context
        # The connect() method will be called asynchronously when first used
        container[KafkaPublisher] = kafka_publisher_instance

    # Register Kafka External Event Publisher
    # Infrastructure - Notifications
    if settings.enable_external_event_streaming:
        container[ExternalEventPublisher] = lambda c: KafkaExternalEventPublisher(
            publisher=c[KafkaPublisher],
        )
    else:
        container[ExternalEventPublisher] = lambda _: None  # type: ignore[return-value]

    # Register Read Model Infrastructure
    container[MongoReadModelMaterializer] = lambda _: MongoReadModelMaterializer()
    container[EventProjector] = lambda c: EventProjector(
        materializer=c[MongoReadModelMaterializer],
    )

    # Register MongoDB Client and Read Repository
    # One client per event loop: lagom re-invokes factories on every resolution,
    # which built (and never closed) a fresh Motor client per request on hot paths.
    # Motor clients are loop-bound, so a plain singleton would break tests/workers
    # that each run their own loop — cache per loop instead.
    mongo_clients_by_loop: dict[int, AsyncIOMotorClient] = {}

    def mongo_client_factory(_: object) -> AsyncIOMotorClient:
        try:
            loop_id = id(asyncio.get_running_loop())
        except RuntimeError:  # resolved outside a loop (sync startup paths)
            return AsyncIOMotorClient(settings.mongo_uri)
        client = mongo_clients_by_loop.get(loop_id)
        if client is None:
            client = AsyncIOMotorClient(settings.mongo_uri)
            mongo_clients_by_loop[loop_id] = client
        return client

    container[AsyncIOMotorClient] = mongo_client_factory

    def mongo_repository_factory(c: object) -> MongoReadRepository:
        return MongoReadRepository(
            client=c[AsyncIOMotorClient],
            settings=settings,
        )

    container[PageReadModel] = mongo_repository_factory
    container[ArtifactReadModel] = mongo_repository_factory

    from application.ports.repositories.tag_browse_read_model import (
        TagBrowseReadModel,
    )
    from application.ports.repositories.tag_dictionary_read_model import (
        TagDictionaryReadModel,
    )

    container[TagBrowseReadModel] = mongo_repository_factory
    container[TagDictionaryReadModel] = mongo_repository_factory
    container[DashboardReadModel] = mongo_repository_factory

    from application.ports.repositories.terms_acceptance_store import TermsAcceptanceStore
    from application.ports.repositories.user_activity_store import UserActivityStore
    from application.ports.repositories.user_preferences_store import UserPreferencesStore
    from infrastructure.read_repositories.mongo_user_store import MongoUserStore

    def user_store_factory(c: object) -> MongoUserStore:
        return MongoUserStore(
            client=c[AsyncIOMotorClient],
            settings=settings,
        )

    container[UserPreferencesStore] = user_store_factory
    container[UserActivityStore] = user_store_factory
    container[TermsAcceptanceStore] = user_store_factory

    from application.ports.analytics_read_model import AnalyticsReadModel
    from infrastructure.read_repositories.mongo_analytics_store import (
        MongoAnalyticsStore,
    )

    container[AnalyticsReadModel] = lambda c: MongoAnalyticsStore(
        client=c[AsyncIOMotorClient],
        db_name=settings.mongo_db,
        artifacts_collection_name=settings.mongo_artifacts_collection,
    )

    # Register Workflow Status Cache (MongoDB)
    container[WorkflowStatusCache] = lambda c: MongoWorkflowStatusCache(
        client=c[AsyncIOMotorClient],
        db_name=settings.mongo_db,
    )

    # Register Pipeline Orchestrator (Temporal + caching decorator)
    container[WorkflowOrchestrator] = lambda c: CachingWorkflowOrchestrator(
        inner=TemporalWorkflowOrchestrator(),
        cache=c[WorkflowStatusCache],
    )

    from application.use_cases.processing_artifacts_use_case import ListProcessingArtifactsUseCase

    container[ListProcessingArtifactsUseCase] = lambda c: ListProcessingArtifactsUseCase(
        artifact_read_model=c[ArtifactReadModel],
        orchestrator=c[WorkflowOrchestrator],
    )

    # Permission Registrar (Duar entity-level permissions)
    container[PermissionRegistrar] = lambda _: DuarPermissionRegistrar(duar.permissions)
    container[TriggerResourceRegistrationUseCase] = lambda c: TriggerResourceRegistrationUseCase(
        permission_registrar=c[PermissionRegistrar],
    )

    # Register Docling Parser (document parsing — PDF → structured IR + page images).
    # Wrapped in a killable subprocess: a hung/segfaulting MuPDF parse must fail the
    # activity (Temporal retries), not freeze the worker (2026-07-08 outage).
    container[SubprocessParser] = lambda c: SubprocessParser(blob_store=c[BlobStore])

    # Register Office→PDF converter (PPTX/DOCX → PDF, so they reuse the PDF pipeline)
    container[OfficeToPdfConverter] = lambda c: LibreOfficeConverter(blob_store=c[BlobStore])

    # Register CSER Service — a singleton: it holds the loaded models, so a fresh
    # instance per resolution would reload them on every request.
    container[CserService] = CserPipelineService(
        blob_store=container[BlobStore],
        idle_s=settings.cser_idle_seconds,
        cuda_visible_devices=settings.cser_cuda_visible_devices,
    )

    # Register Title Extractor (font-based, PyMuPDF)
    container[TitleExtractorPort] = lambda _: FontTitleExtractor()

    # Register Structured Extractor (GLiNER2 — document metadata) — a singleton:
    # it holds the loaded model, which chat would otherwise reload per message.
    container[StructuredExtractorPort] = GLiNER2Extractor(
        model_name=settings.gliner2_model_name,
    )

    # Register NER Extractor (dual-mode: fast + LLM). NER LLM config is separate
    # from the batch LLM (NER_LLM_*), each field falling back to the llm_* field.
    # A missing key is legal (BYO-key deployments): the adapter fails closed per
    # call. Env base URLs are Ollama URLs — never handed to a cloud provider.
    # A singleton: building its gazetteer takes ~1 s, and one chat message
    # resolves it three times. The per-user LLM config is read per call.
    _ner_provider = settings.ner_llm_provider or settings.llm_provider
    container[NERExtractorPort] = StructfloNERExtractor(
        model_id=settings.ner_llm_model_name or settings.llm_model_name,
        provider=_ner_provider,
        api_key=settings.ner_llm_api_key or _resolve_api_key(_ner_provider, settings),
        model_url=_resolve_base_url(
            _ner_provider, settings, settings.ner_llm_base_url or settings.llm_base_url,
        ),
        max_char_buffer=settings.ner_max_char_buffer,
        allow_cloud=settings.allow_cloud_llm,
    )

    # Register SMILES Validator
    container[SmilesValidator] = lambda _: RdkitSmilesValidator()

    # Embedding Generator (singleton — model loaded once, reused across requests).
    # The server model is local unless EMBEDDING_MODEL_PROVIDER names an API.
    # Self-serve (USER_LLM_KEYS_ENABLED) wraps it: each workspace picks its model.
    server_embedding: EmbeddingGenerator
    if settings.embedding_model_provider == "sentence-transformers":
        server_embedding = SentenceTransformerGenerator(
            model_name=settings.embedding_model_name,
            device=settings.embedding_device,
            query_prefix=settings.embedding_query_prefix,
            document_prefix=settings.embedding_document_prefix,
        )
    else:
        server_embedding = ApiEmbeddingGenerator(
            env_embedding_spec(settings), settings.embedding_dimensions
        )
    container[EmbeddingGenerator] = (
        ScopedEmbeddingGenerator(server_embedding, settings.embedding_dimensions)
        if settings.user_llm_keys_enabled
        else server_embedding
    )

    # Vector Store (text embeddings — page chunks)
    vector_store_instance = QdrantStore(
        url=settings.qdrant_url,
        api_key=settings.qdrant_api_key,
        collection_name=settings.qdrant_collection_name,
        vector_size=settings.embedding_dimensions,
    )
    container[VectorStore] = vector_store_instance

    # Compound Vector Store (SMILES embeddings — ChemBERTa)
    compound_vector_store_instance = CompoundQdrantStore(
        url=settings.qdrant_url,
        api_key=settings.qdrant_api_key,
        collection_name=settings.qdrant_compound_collection_name,
    )
    container[CompoundVectorStore] = compound_vector_store_instance

    # Summary Vector Store (page + artifact summary embeddings)
    summary_vector_store_instance = SummaryQdrantStore(
        url=settings.qdrant_url,
        api_key=settings.qdrant_api_key,
        collection_name=settings.qdrant_summary_collection_name,
        vector_size=settings.embedding_dimensions,
    )
    container[SummaryVectorStore] = summary_vector_store_instance

    # ChemBERTa embedding generator (SMILES) — singleton
    chemberta_instance = ChemBertaEmbeddingGenerator(
        model_name=settings.smiles_embedding_model_name,
        device=settings.smiles_embedding_device,
    )
    container[ChemBertaEmbeddingGenerator] = chemberta_instance

    # Text Chunker — singleton (stateless, no model)
    text_chunker_instance = LangChainTextChunker(
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
    )
    container[TextChunker] = text_chunker_instance

    # Sparse Embedding Generator (hashing-based for hybrid search)
    # Only wired when SPARSE_ENCODING_ENABLED=true (ablation config 10)
    if settings.sparse_encoding_enabled:
        sparse_generator_instance = TfidfSparseGenerator()
        container[SparseEmbeddingGenerator] = sparse_generator_instance
    else:
        container[SparseEmbeddingGenerator] = None  # type: ignore[assignment]

    # Cross-encoder reranker (Stage 2 — reranks retrieval candidates) — singleton
    if settings.reranker_enabled:
        reranker_instance = CrossEncoderReranker(
            model_name=settings.reranker_model_name,
            device=settings.reranker_device,
            abstain_floor=settings.reranker_abstain_floor,
        )
        container[Reranker] = reranker_instance
    else:
        container[Reranker] = None  # type: ignore[assignment]

    # Register Use Cases
    # Page Use Cases
    container[CreatePageUseCase] = lambda c: CreatePageUseCase(
        page_repository=c[PageRepository],
        artifact_repository=c[ArtifactRepository],
        external_event_publisher=c[ExternalEventPublisher],
    )
    container[AddCompoundMentionsUseCase] = lambda c: AddCompoundMentionsUseCase(
        page_repository=c[PageRepository],
        external_event_publisher=c[ExternalEventPublisher],
    )
    container[UpdateTagMentionsUseCase] = lambda c: UpdateTagMentionsUseCase(
        page_repository=c[PageRepository],
        external_event_publisher=c[ExternalEventPublisher],
    )
    container[UpdateTextMentionUseCase] = lambda c: UpdateTextMentionUseCase(
        page_repository=c[PageRepository],
        external_event_publisher=c[ExternalEventPublisher],
    )
    container[UpdatePageSummaryCandidateUseCase] = lambda c: UpdatePageSummaryCandidateUseCase(
        page_repository=c[PageRepository],
        external_event_publisher=c[ExternalEventPublisher],
    )
    container[DeletePageUseCase] = lambda c: DeletePageUseCase(
        page_repository=c[PageRepository],
        artifact_repository=c[ArtifactRepository],
        external_event_publisher=c[ExternalEventPublisher],
        vector_store=c[VectorStore],
        compound_vector_store=c[CompoundVectorStore],
        summary_vector_store=c[SummaryVectorStore],
    )

    # Embedding Use Cases
    container[GeneratePageEmbeddingUseCase] = lambda c: GeneratePageEmbeddingUseCase(
        page_repository=c[PageRepository],
        embedding_generator=c[EmbeddingGenerator],
        vector_store=c[VectorStore],
        text_chunker=c[TextChunker],
        sparse_embedding_generator=c[SparseEmbeddingGenerator],
        artifact_repository=c[ArtifactRepository],
        blob_store=c[BlobStore],
        llm_scope=c[UserLLMScope],
    )

    container[SearchSimilarPagesUseCase] = lambda c: SearchSimilarPagesUseCase(
        embedding_generator=c[EmbeddingGenerator],
        vector_store=c[VectorStore],
        page_read_model=c[PageReadModel],
        artifact_read_model=c[ArtifactReadModel],
        sparse_embedding_generator=c[SparseEmbeddingGenerator],
        reranker=c[Reranker],
    )

    # Artifact Use Cases
    container[CreateArtifactUseCase] = lambda c: CreateArtifactUseCase(
        artifact_repository=c[ArtifactRepository],
        external_event_publisher=c[ExternalEventPublisher],
    )
    container[AddPagesUseCase] = lambda c: AddPagesUseCase(
        artifact_repository=c[ArtifactRepository],
        page_repository=c[PageRepository],
        external_event_publisher=c[ExternalEventPublisher],
    )
    container[RemovePagesUseCase] = lambda c: RemovePagesUseCase(
        artifact_repository=c[ArtifactRepository],
        external_event_publisher=c[ExternalEventPublisher],
    )
    container[UpdateArtifactSummaryCandidateUseCase] = (
        lambda c: UpdateArtifactSummaryCandidateUseCase(
            artifact_repository=c[ArtifactRepository],
            external_event_publisher=c[ExternalEventPublisher],
        )
    )
    container[CorrectArtifactMetadataUseCase] = lambda c: CorrectArtifactMetadataUseCase(
        artifact_repository=c[ArtifactRepository],
        external_event_publisher=c[ExternalEventPublisher],
    )
    container[CorrectPageCompoundMentionsUseCase] = lambda c: CorrectPageCompoundMentionsUseCase(
        page_repository=c[PageRepository],
        smiles_validator=c[SmilesValidator],
        external_event_publisher=c[ExternalEventPublisher],
    )
    container[DeleteArtifactUseCase] = lambda c: DeleteArtifactUseCase(
        artifact_repository=c[ArtifactRepository],
        page_repository=c[PageRepository],
        external_event_publisher=c[ExternalEventPublisher],
        vector_store=c[VectorStore],
        compound_vector_store=c[CompoundVectorStore],
        summary_vector_store=c[SummaryVectorStore],
        blob_store=c[BlobStore],
        permission_registrar=c[PermissionRegistrar],
    )

    container[UploadBlobUseCase] = lambda c: UploadBlobUseCase(
        blob_store=c[BlobStore],
    )

    # Register Sagas
    container[ArtifactUploadSaga] = lambda c: ArtifactUploadSaga(
        upload_blob_use_case=c[UploadBlobUseCase],
        create_artifact_use_case=c[CreateArtifactUseCase],
        permission_registrar=c[PermissionRegistrar],
        storage_quota=c[CheckStorageQuotaUseCase],
    )

    # Literature. Registered whether or not LITERATURE_ENABLED is set -- the
    # routes are what the flag closes, and a container that varies by flag is a
    # container whose wiring is only exercised in one configuration.
    container[EuropePmcClient] = lambda c: EuropePmcClient()  # noqa: ARG005
    container[SearchLiteratureUseCase] = lambda c: SearchLiteratureUseCase(
        client=c[EuropePmcClient],
    )
    container[IngestLiteratureUseCase] = lambda c: IngestLiteratureUseCase(
        client=c[EuropePmcClient],
        upload_saga=c[ArtifactUploadSaga],
        artifact_read_model=c[ArtifactReadModel],
    )

    # NER Extraction Use Cases
    container[ExtractPageEntitiesUseCase] = lambda c: ExtractPageEntitiesUseCase(
        page_repository=c[PageRepository],
        artifact_repository=c[ArtifactRepository],
        ner_extractor=c[NERExtractorPort],
        external_event_publisher=c[ExternalEventPublisher],
        llm_scope=c[UserLLMScope],
    )
    container[AggregateArtifactTagsUseCase] = lambda c: AggregateArtifactTagsUseCase(
        artifact_repository=c[ArtifactRepository],
        page_repository=c[PageRepository],
        external_event_publisher=c[ExternalEventPublisher],
    )
    container[TriggerNERExtractionUseCase] = lambda c: TriggerNERExtractionUseCase(
        workflow_orchestrator=c[WorkflowOrchestrator],
    )

    # Document Metadata Extraction Use Cases
    container[ExtractDocumentMetadataUseCase] = lambda c: ExtractDocumentMetadataUseCase(
        page_repository=c[PageRepository],
        artifact_repository=c[ArtifactRepository],
        structured_extractor=c[StructuredExtractorPort],
        llm_client=c[LLMClientPort],
        prompt_repository=c[PromptRepositoryPort],
        title_extractor=c[TitleExtractorPort],
        blob_store=c[BlobStore],
        external_event_publisher=c[ExternalEventPublisher],
        token_usage_store=c[TokenUsageStore],
        llm_scope=c[UserLLMScope],
    )
    container[TriggerDocMetadataExtractionUseCase] = lambda c: TriggerDocMetadataExtractionUseCase(
        page_repository=c[PageRepository],
        workflow_orchestrator=c[WorkflowOrchestrator],
    )
    container[TriggerArtifactTagAggregationUseCase] = (
        lambda c: TriggerArtifactTagAggregationUseCase(
            workflow_orchestrator=c[WorkflowOrchestrator],
        )
    )

    # Compound Extraction Use Case
    container[ExtractCompoundMentionsUseCase] = lambda c: ExtractCompoundMentionsUseCase(
        page_repository=c[PageRepository],
        artifact_repository=c[ArtifactRepository],
        cser_service=c[CserService],
        smiles_validator=c[SmilesValidator],
        external_event_publisher=c[ExternalEventPublisher],
    )

    # SMILES Embedding Use Case
    container[EmbedCompoundSmilesUseCase] = lambda c: EmbedCompoundSmilesUseCase(
        page_repository=c[PageRepository],
        smiles_embedding_generator=c[ChemBertaEmbeddingGenerator],
        compound_vector_store=c[CompoundVectorStore],
    )

    # SMILES Search Use Case
    container[SearchSimilarCompoundsUseCase] = lambda c: SearchSimilarCompoundsUseCase(
        smiles_embedding_generator=c[ChemBertaEmbeddingGenerator],
        compound_vector_store=c[CompoundVectorStore],
        artifact_read_model=c[ArtifactReadModel],
        smiles_validator=c[SmilesValidator],
    )

    # Artifact Parse Use Cases
    container[ParseArtifactUseCase] = lambda c: ParseArtifactUseCase(
        # PPTX/DOCX are converted to PDF first (see office_converter), then parsed as PDF.
        parsers={
            MimeType.PDF: c[SubprocessParser],
            MimeType.PPTX: c[SubprocessParser],
            MimeType.DOCX: c[SubprocessParser],
        },
        blob_store=c[BlobStore],
        artifact_repository=c[ArtifactRepository],
        page_repository=c[PageRepository],
        create_page_use_case=c[CreatePageUseCase],
        update_text_mention_use_case=c[UpdateTextMentionUseCase],
        add_pages_use_case=c[AddPagesUseCase],
        office_converter=c[OfficeToPdfConverter],
    )
    container[TriggerArtifactParseUseCase] = lambda c: TriggerArtifactParseUseCase(
        workflow_orchestrator=c[WorkflowOrchestrator],
    )

    # Register Workflow Use Cases
    container[TriggerCompoundExtractionUseCase] = lambda c: TriggerCompoundExtractionUseCase(
        workflow_orchestrator=c[WorkflowOrchestrator],
    )
    container[TriggerEmbeddingUseCase] = lambda c: TriggerEmbeddingUseCase(
        workflow_orchestrator=c[WorkflowOrchestrator],
    )
    container[TriggerSmilesEmbeddingUseCase] = lambda c: TriggerSmilesEmbeddingUseCase(
        workflow_orchestrator=c[WorkflowOrchestrator],
    )
    container[ReconcileCompoundLabelsUseCase] = lambda c: ReconcileCompoundLabelsUseCase(
        page_repository=c[PageRepository],
    )
    container[TriggerCompoundLabelReconciliationUseCase] = (
        lambda c: TriggerCompoundLabelReconciliationUseCase(
            workflow_orchestrator=c[WorkflowOrchestrator],
        )
    )

    # LLM Infrastructure (shared — provider selected via LLM_PROVIDER config)
    container[LLMClientPort] = lambda _: create_llm_client(settings)
    container[PromptRepositoryPort] = lambda _: create_prompt_repository(settings)

    # Workspace LLM config (BYO key, set by workspace admins). USER_LLM_KEYS_ENABLED
    # =false keeps every call on the env defaults via the Null store.
    if user_keys_fernet is None:
        container[UserLLMConfigStore] = lambda _: NullUserLLMConfigStore()
    else:
        from infrastructure.read_repositories.mongo_user_llm_provider_store import (
            MongoUserLLMProviderStore,
        )
        from infrastructure.read_repositories.mongo_workspace_embedding_store import (
            MongoWorkspaceEmbeddingStore,
        )

        container[UserLLMConfigStore] = lambda c: MongoUserLLMProviderStore(
            client=c[AsyncIOMotorClient],
            db_name=settings.mongo_db,
            collection_name=settings.mongo_workspace_llm_providers_collection,
            keys=user_keys_fernet,
        )
        container[WorkspaceEmbeddingConfigStore] = lambda c: MongoWorkspaceEmbeddingStore(
            client=c[AsyncIOMotorClient],
            db_name=settings.mongo_db,
        )
    container[UserLLMScope] = lambda c: UserLLMScope(
        c[UserLLMConfigStore],
        enabled=settings.user_llm_keys_enabled,
        embedding_store=c[WorkspaceEmbeddingConfigStore] if user_keys_fernet else None,
    )

    from infrastructure.read_repositories.mongo_workspace_chat_settings_store import (
        MongoWorkspaceChatSettingsStore,
    )

    container[WorkspaceChatSettingsStore] = lambda c: MongoWorkspaceChatSettingsStore(
        client=c[AsyncIOMotorClient],
        db_name=settings.mongo_db,
    )

    from infrastructure.read_repositories.mongo_workspace_storage_limit_store import (
        MongoWorkspaceStorageLimitStore,
    )

    container[WorkspaceStorageLimitStore] = lambda c: MongoWorkspaceStorageLimitStore(
        client=c[AsyncIOMotorClient],
        db_name=settings.mongo_db,
    )
    container[CheckStorageQuotaUseCase] = lambda c: CheckStorageQuotaUseCase(
        limit_store=c[WorkspaceStorageLimitStore],
        artifact_read_model=c[ArtifactReadModel],
        cap_bytes=cap_bytes_from_settings(settings),
    )
    container[GetWorkspaceStorageUseCase] = lambda c: GetWorkspaceStorageUseCase(
        limit_store=c[WorkspaceStorageLimitStore],
        artifact_read_model=c[ArtifactReadModel],
        blob_store=c[BlobStore],
        cap_bytes=cap_bytes_from_settings(settings),
    )

    # Summarization Use Cases
    container[SummarizePageUseCase] = lambda c: SummarizePageUseCase(
        page_repository=c[PageRepository],
        artifact_repository=c[ArtifactRepository],
        llm_client=c[LLMClientPort],
        prompt_repository=c[PromptRepositoryPort],
        blob_store=c[BlobStore],
        external_event_publisher=c[ExternalEventPublisher],
        token_usage_store=c[TokenUsageStore],
        llm_scope=c[UserLLMScope],
    )
    container[TriggerPageSummarizationUseCase] = lambda c: TriggerPageSummarizationUseCase(
        workflow_orchestrator=c[WorkflowOrchestrator],
    )

    # Artifact Summarization Use Cases
    container[SummarizeArtifactUseCase] = lambda c: SummarizeArtifactUseCase(
        artifact_repository=c[ArtifactRepository],
        page_repository=c[PageRepository],
        llm_client=c[LLMClientPort],
        prompt_repository=c[PromptRepositoryPort],
        external_event_publisher=c[ExternalEventPublisher],
        batch_size=settings.artifact_summarization_batch_size,
        token_usage_store=c[TokenUsageStore],
        llm_scope=c[UserLLMScope],
    )
    container[TriggerArtifactSummarizationUseCase] = lambda c: TriggerArtifactSummarizationUseCase(
        artifact_repository=c[ArtifactRepository],
        page_repository=c[PageRepository],
        page_read_model=c[PageReadModel],
        workflow_orchestrator=c[WorkflowOrchestrator],
    )

    # Batch re-embed use cases
    from application.use_cases.batch_reembed_use_cases import (
        BatchReEmbedArtifactPagesUseCase,
        BatchReEmbedSmilesUseCase,
        BatchReEmbedSummariesUseCase,
    )
    from application.workflow_use_cases.trigger_batch_reembed_use_case import (
        TriggerBatchReEmbedUseCase,
    )

    container[BatchReEmbedArtifactPagesUseCase] = lambda c: BatchReEmbedArtifactPagesUseCase(
        artifact_repository=c[ArtifactRepository],
        page_repository=c[PageRepository],
        embedding_generator=c[EmbeddingGenerator],
        vector_store=c[VectorStore],
        text_chunker=c[TextChunker],
        blob_store=c[BlobStore],
        llm_scope=c[UserLLMScope],
    )
    container[BatchReEmbedSmilesUseCase] = lambda c: BatchReEmbedSmilesUseCase(
        artifact_repository=c[ArtifactRepository],
        page_repository=c[PageRepository],
        smiles_embedding_generator=c[ChemBertaEmbeddingGenerator],
        compound_vector_store=c[CompoundVectorStore],
    )
    container[BatchReEmbedSummariesUseCase] = lambda c: BatchReEmbedSummariesUseCase(
        artifact_repository=c[ArtifactRepository],
        page_repository=c[PageRepository],
        embedding_generator=c[EmbeddingGenerator],
        summary_vector_store=c[SummaryVectorStore],
        llm_scope=c[UserLLMScope],
    )
    container[TriggerBatchReEmbedUseCase] = lambda c: TriggerBatchReEmbedUseCase(
        workflow_orchestrator=c[WorkflowOrchestrator],
    )

    # Bulk re-embed (admin action)
    from application.workflow_use_cases.trigger_bulk_reembed_use_case import (
        TriggerBulkReEmbedUseCase,
    )

    container[TriggerBulkReEmbedUseCase] = lambda c: TriggerBulkReEmbedUseCase(
        artifact_read_model=c[ArtifactReadModel],
        workflow_orchestrator=c[WorkflowOrchestrator],
    )

    from application.workflow_use_cases.workspace_reembed_use_case import (
        WorkspaceReEmbedUseCase,
    )

    container[WorkspaceReEmbedUseCase] = lambda c: WorkspaceReEmbedUseCase(
        vector_store=c[VectorStore],
        summary_vector_store=c[SummaryVectorStore],
        workflow_orchestrator=c[WorkflowOrchestrator],
    )

    from application.workflow_use_cases.trigger_bulk_reprocess_compounds_use_case import (
        TriggerBulkReprocessCompoundsUseCase,
    )

    container[TriggerBulkReprocessCompoundsUseCase] = (
        lambda c: TriggerBulkReprocessCompoundsUseCase(
            artifact_read_model=c[ArtifactReadModel],
            page_read_model=c[PageReadModel],
            compound_vector_store=c[CompoundVectorStore],
            workflow_orchestrator=c[WorkflowOrchestrator],
        )
    )

    # Worker heartbeat store (infrastructure → port)
    from application.ports.worker_heartbeat_store import WorkerHeartbeatStore
    from infrastructure.health.heartbeat_reader import MongoHeartbeatReader

    container[WorkerHeartbeatStore] = lambda c: MongoHeartbeatReader(
        client=c[AsyncIOMotorClient],
        db_name=settings.mongo_db,
        stale_seconds=settings.worker_heartbeat_stale_seconds,
    )

    # System health checker (infrastructure → port)
    from application.ports.system_health_checker import SystemHealthChecker
    from application.use_cases.system_health_use_case import GetSystemHealthUseCase
    from infrastructure.health.health_checker import InfrastructureHealthChecker

    container[SystemHealthChecker] = lambda c: InfrastructureHealthChecker(
        mongo_client=c[AsyncIOMotorClient],
        vector_store=c[VectorStore],
        compound_vector_store=c[CompoundVectorStore],
        summary_vector_store=c[SummaryVectorStore],
        embedding_generator=c[EmbeddingGenerator],
        chemberta_generator=c[ChemBertaEmbeddingGenerator],
        reranker=c[Reranker],
        heartbeat_store=c[WorkerHeartbeatStore],
        settings=settings,
        llm_store=c[UserLLMConfigStore],
        event_store=c[Application],
    )
    container[GetSystemHealthUseCase] = lambda c: GetSystemHealthUseCase(
        health_checker=c[SystemHealthChecker],
    )

    # Summary Embedding Use Cases
    container[EmbedPageSummaryUseCase] = lambda c: EmbedPageSummaryUseCase(
        page_repository=c[PageRepository],
        artifact_repository=c[ArtifactRepository],
        embedding_generator=c[EmbeddingGenerator],
        summary_vector_store=c[SummaryVectorStore],
        llm_scope=c[UserLLMScope],
    )
    container[EmbedArtifactSummaryUseCase] = lambda c: EmbedArtifactSummaryUseCase(
        artifact_repository=c[ArtifactRepository],
        embedding_generator=c[EmbeddingGenerator],
        summary_vector_store=c[SummaryVectorStore],
        llm_scope=c[UserLLMScope],
    )
    container[TriggerPageSummaryEmbeddingUseCase] = lambda c: TriggerPageSummaryEmbeddingUseCase(
        workflow_orchestrator=c[WorkflowOrchestrator],
    )
    container[TriggerArtifactSummaryEmbeddingUseCase] = (
        lambda c: TriggerArtifactSummaryEmbeddingUseCase(
            workflow_orchestrator=c[WorkflowOrchestrator],
        )
    )

    # Vector Metadata Sync Use Cases
    container[SyncPageTagsToVectorStoreUseCase] = lambda c: SyncPageTagsToVectorStoreUseCase(
        page_repository=c[PageRepository],
        vector_store=c[VectorStore],
        summary_vector_store=c[SummaryVectorStore],
    )
    container[SyncArtifactMetadataToVectorStoreUseCase] = (
        lambda c: SyncArtifactMetadataToVectorStoreUseCase(
            artifact_repository=c[ArtifactRepository],
            vector_store=c[VectorStore],
            summary_vector_store=c[SummaryVectorStore],
        )
    )

    # Search Use Cases
    container[SearchSummariesUseCase] = lambda c: SearchSummariesUseCase(
        embedding_generator=c[EmbeddingGenerator],
        summary_vector_store=c[SummaryVectorStore],
        artifact_read_model=c[ArtifactReadModel],
    )
    container[HierarchicalSearchUseCase] = lambda c: HierarchicalSearchUseCase(
        embedding_generator=c[EmbeddingGenerator],
        vector_store=c[VectorStore],
        summary_vector_store=c[SummaryVectorStore],
        page_read_model=c[PageReadModel],
        artifact_read_model=c[ArtifactReadModel],
        reranker=c[Reranker],
        sparse_embedding_generator=c[SparseEmbeddingGenerator],
    )

    # --- Chat (Agentic RAG) ---
    from application.ports.chat_agent import ChatAgentPort
    from application.ports.chat_repository import ChatRepository
    from application.services.chat_agent_router import ChatAgentRouter
    from infrastructure.chat.agent import ChatAgent
    from infrastructure.chat.mongo_chat_repository import MongoChatRepository
    from infrastructure.chat.nodes.adaptive_synthesis import AdaptiveSynthesisNode
    from infrastructure.chat.nodes.agentic_retrieval import AgenticRetrievalNode
    from infrastructure.chat.nodes.answer_formatting import AnswerFormattingNode
    from infrastructure.chat.nodes.answer_synthesis import AnswerSynthesisNode
    from infrastructure.chat.nodes.context_assembly import ContextAssemblyNode
    from infrastructure.chat.nodes.grounding_verification import (
        GroundingVerificationNode,
    )
    from infrastructure.chat.nodes.inline_verification import (
        InlineVerificationNode,
    )
    from infrastructure.chat.nodes.literature_context_assembly import (
        LiteratureContextAssemblyNode,
    )
    from infrastructure.chat.nodes.literature_retrieval import LiteratureRetrievalNode
    from infrastructure.chat.nodes.query_planning import QueryPlanningNode
    from infrastructure.chat.nodes.question_analysis import QuestionAnalysisNode
    from infrastructure.chat.nodes.retrieval import RetrievalNode
    from infrastructure.chat.thinking_agent import ThinkingAgent
    from infrastructure.chat.tools.retrieval_tools import ToolRegistry

    # Chat LLM client (separate from batch LLM, falls back to same settings).
    # Base/quick client; also drives the shared answer-formatting node.
    chat_llm_client = create_chat_llm_client(settings)
    # Thinking/deep_thinking answer-generation client — same model, its own
    # reasoning effort (CHAT_SYNTHESIS_REASONING, inherits CHAT_LLM_REASONING).
    chat_synthesis_llm_client = create_chat_llm_client(
        settings,
        reasoning=settings.chat_synthesis_reasoning or settings.chat_llm_reasoning,
        lane="synthesis",
    )

    container[ChatRepository] = lambda c: MongoChatRepository(
        client=c[AsyncIOMotorClient],
        db_name=settings.mongo_db,
    )

    from application.ports.token_usage_store import TokenUsageStore
    from infrastructure.read_repositories.mongo_token_usage_store import MongoTokenUsageStore

    container[TokenUsageStore] = lambda c: MongoTokenUsageStore(
        client=c[AsyncIOMotorClient],
        db_name=settings.mongo_db,
        collection_name=settings.mongo_token_usage_collection,
    )

    from application.ports.token_limit_store import TokenLimitStore
    from infrastructure.read_repositories.mongo_token_limit_store import MongoTokenLimitStore

    container[TokenLimitStore] = lambda c: MongoTokenLimitStore(
        client=c[AsyncIOMotorClient],
        db_name=settings.mongo_db,
        collection_name=settings.mongo_token_limits_collection,
    )

    from application.use_cases.token_limit_use_cases import CheckTokenQuotaUseCase

    container[CheckTokenQuotaUseCase] = lambda c: CheckTokenQuotaUseCase(
        token_limit_store=c[TokenLimitStore],
        token_usage_store=c[TokenUsageStore],
    )

    # --- Quick Mode nodes (existing pipeline) ---
    container[QuestionAnalysisNode] = lambda c: QuestionAnalysisNode(
        llm_client=chat_llm_client,
        prompt_repository=c[PromptRepositoryPort],
        smiles_validator=c[SmilesValidator],
        smiles_search=c[SearchSimilarCompoundsUseCase],
    )
    container[RetrievalNode] = lambda c: RetrievalNode(
        hierarchical_search=c[HierarchicalSearchUseCase],
        summary_search=c[SearchSummariesUseCase],
        page_read_model=c[PageReadModel],
        max_results=settings.chat_max_retrieval_results,
    )
    container[AnswerSynthesisNode] = lambda c: AnswerSynthesisNode(
        llm_client=chat_llm_client,
        prompt_repository=c[PromptRepositoryPort],
    )
    container[GroundingVerificationNode] = lambda c: GroundingVerificationNode(
        llm_client=chat_llm_client,
        prompt_repository=c[PromptRepositoryPort],
    )

    container[AnswerFormattingNode] = lambda c: AnswerFormattingNode(
        llm_client=chat_llm_client,
        prompt_repository=c[PromptRepositoryPort],
    )

    quick_agent = lambda c: ChatAgent(
        question_analysis=c[QuestionAnalysisNode],
        retrieval=c[RetrievalNode],
        answer_synthesis=c[AnswerSynthesisNode],
        grounding_verification=c[GroundingVerificationNode],
        answer_formatting=c[AnswerFormattingNode],
        max_retries=settings.chat_max_retries,
    )

    # --- Thinking Mode nodes (v2 — agentic retrieval) ---
    container[QueryPlanningNode] = lambda c: QueryPlanningNode(
        llm_client=chat_synthesis_llm_client,
        prompt_repository=c[PromptRepositoryPort],
        ner_extractor=c[NERExtractorPort],
        structured_extractor=c[StructuredExtractorPort],
        smiles_validator=c[SmilesValidator],
        smiles_search=c[SearchSimilarCompoundsUseCase],
    )

    # Tool-calling LLM + tool registry for agentic retrieval
    tool_calling_llm = create_tool_calling_llm_client(settings)
    container[ToolRegistry] = lambda c: ToolRegistry(
        hierarchical_search=c[HierarchicalSearchUseCase],
        summary_search=c[SearchSummariesUseCase],
        page_read_model=c[PageReadModel],
        artifact_read_model=c[ArtifactReadModel],
        compound_vector_store=c[CompoundVectorStore],
        compound_activity_query=c[CompoundActivityQuery],
    )
    container[AgenticRetrievalNode] = lambda c: AgenticRetrievalNode(
        tool_llm=tool_calling_llm,
        tool_registry=c[ToolRegistry],
        prompt_repository=c[PromptRepositoryPort],
        accumulator_budget_chars=settings.chat_accumulator_budget_chars,
    )

    container[CompoundActivityQuery] = lambda c: CompoundActivityQuery(
        tag_dictionary=c[TagDictionaryReadModel],
        page_read_model=c[PageReadModel],
        artifact_read_model=c[ArtifactReadModel],
    )

    container[GetCompoundProfileUseCase] = lambda c: GetCompoundProfileUseCase(
        activity_query=c[CompoundActivityQuery],
        compound_vector_store=c[CompoundVectorStore],
    )

    container[ContextAssemblyNode] = lambda _: ContextAssemblyNode()
    container[AdaptiveSynthesisNode] = lambda c: AdaptiveSynthesisNode(
        llm_client=chat_synthesis_llm_client,
        prompt_repository=c[PromptRepositoryPort],
    )
    container[InlineVerificationNode] = lambda c: InlineVerificationNode(
        llm_client=chat_synthesis_llm_client,
        prompt_repository=c[PromptRepositoryPort],
    )

    thinking_agent = lambda c: ThinkingAgent(
        query_planning=c[QueryPlanningNode],
        agentic_retrieval=c[AgenticRetrievalNode],
        context_assembly=c[ContextAssemblyNode],
        adaptive_synthesis=c[AdaptiveSynthesisNode],
        inline_verification=c[InlineVerificationNode],
        answer_formatting=c[AnswerFormattingNode],
        tag_dictionary=c[TagDictionaryReadModel],
        max_retries=settings.chat_max_retries,
    )

    # --- Deep Thinking Mode (thinking + page images) ---
    deep_thinking_agent = lambda c: ThinkingAgent(
        query_planning=c[QueryPlanningNode],
        agentic_retrieval=c[AgenticRetrievalNode],
        context_assembly=c[ContextAssemblyNode],
        adaptive_synthesis=c[AdaptiveSynthesisNode],
        inline_verification=c[InlineVerificationNode],
        answer_formatting=c[AnswerFormattingNode],
        tag_dictionary=c[TagDictionaryReadModel],
        max_retries=settings.chat_max_retries,
        blob_store=c[BlobStore],
        include_images=True,
    )

    # --- Literature Mode (the thinking pipeline, one tool, no corpus) ---
    # Its own registry and retrieval node rather than a mode threaded through
    # four layers: the router already picks agents by mode, and deep_thinking is
    # the same trick. Only reached when LITERATURE_ENABLED is on -- see the router
    # wiring below.
    literature_retrieval = lambda c: LiteratureRetrievalNode(
        tool_llm=tool_calling_llm,
        tool_registry=ToolRegistry(
            hierarchical_search=c[HierarchicalSearchUseCase],
            summary_search=c[SearchSummariesUseCase],
            page_read_model=c[PageReadModel],
            literature_client=c[EuropePmcClient],
            literature_only=True,
            stance_llm=c[LLMClientPort],
        ),
        prompt_repository=c[PromptRepositoryPort],
        reranker=c[Reranker],
        accumulator_budget_chars=settings.literature_accumulator_budget_chars,
    )
    literature_agent = lambda c: ThinkingAgent(
        query_planning=c[QueryPlanningNode],
        agentic_retrieval=literature_retrieval(c),
        context_assembly=LiteratureContextAssemblyNode(),
        adaptive_synthesis=c[AdaptiveSynthesisNode],
        inline_verification=c[InlineVerificationNode],
        answer_formatting=c[AnswerFormattingNode],
        tag_dictionary=c[TagDictionaryReadModel],
        max_retries=settings.chat_max_retries,
    )

    # --- Agent Router (quick, thinking, deep thinking, literature) ---
    container[ChatAgentPort] = lambda c: ChatAgentRouter(
        quick_agent=quick_agent(c),
        thinking_agent=thinking_agent(c),
        deep_thinking_agent=deep_thinking_agent(c),
        # None when the flag is off: the router then refuses the mode rather
        # than answering a literature question from the corpus.
        literature_agent=literature_agent(c) if settings.literature_enabled else None,
        default_mode=settings.chat_default_mode,
    )

    # Chat Use Cases
    container[CreateConversationUseCase] = lambda c: CreateConversationUseCase(
        chat_repository=c[ChatRepository],
    )
    container[ListConversationsUseCase] = lambda c: ListConversationsUseCase(
        chat_repository=c[ChatRepository],
    )
    container[ListRecentConversationsUseCase] = lambda c: ListRecentConversationsUseCase(
        chat_repository=c[ChatRepository],
    )
    container[GetConversationUseCase] = lambda c: GetConversationUseCase(
        chat_repository=c[ChatRepository],
    )
    container[GetUserTokenUsageUseCase] = lambda c: GetUserTokenUsageUseCase(
        token_usage_store=c[TokenUsageStore],
        token_limit_store=c[TokenLimitStore],
    )
    container[DeleteConversationUseCase] = lambda c: DeleteConversationUseCase(
        chat_repository=c[ChatRepository],
    )
    container[ChatRunRegistry] = ChatRunRegistry()
    container[SendMessageUseCase] = lambda c: SendMessageUseCase(
        chat_repository=c[ChatRepository],
        chat_agent=c[ChatAgentPort],
        token_usage_store=c[TokenUsageStore],
    )
    container[RecordFeedbackUseCase] = lambda c: RecordFeedbackUseCase(
        chat_repository=c[ChatRepository],
    )

    # Chat Folder Use Cases
    container[ListFoldersUseCase] = lambda c: ListFoldersUseCase(
        chat_repository=c[ChatRepository],
    )
    container[CreateFolderUseCase] = lambda c: CreateFolderUseCase(
        chat_repository=c[ChatRepository],
    )
    container[RenameFolderUseCase] = lambda c: RenameFolderUseCase(
        chat_repository=c[ChatRepository],
    )
    container[DeleteFolderUseCase] = lambda c: DeleteFolderUseCase(
        chat_repository=c[ChatRepository],
    )
    container[SetConversationFolderUseCase] = lambda c: SetConversationFolderUseCase(
        chat_repository=c[ChatRepository],
    )

    return container
