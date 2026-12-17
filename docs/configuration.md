# Configuration

Every environment variable DocuStore reads, with its default. All are optional unless noted; an unset variable uses the default. Change one, then restart the API **and** all workers: they share the same settings.

For a production start, copy [`.env.prod.example`](../.env.prod.example). The source of the backend settings is [`services/infrastructure/config.py`](../services/infrastructure/config.py).

## Backend (API and workers)

### General

| Variable | Default | Values | What it does |
|---|---|---|---|
| `APP_NAME` | `DocuStore` | text | Title of the API docs page. |
| `APP_ENV` | `development` | `development`, `staging`, `production` | Set `production` on real deployments. Only an explicit `development` turns on the Status page's Warnings & Errors list and puts questions, names and structures in the logs instead of their length. Also sets the console log format: plain text for `development`, JSON otherwise. |
| `LOG_LEVEL` | `INFO` | text | Lowest level written to the logs, e.g. `DEBUG`, `INFO`, `WARNING`. |
| `STATUS_LOG_ENABLED` | `true` | `true`, `false` | Record every process's warnings and errors and show them on the Status page. Only with APP_ENV=development: log lines can hold document text or internals. |
| `LOG_DIR` | `services/logs` | folder | Folder for the rotating log file. |
| `APP_SELF_SERVE_ENABLED` | `false` | `true`, `false` | Public edition: turns on the terms gate. Duar's SELF_SERVE_ENABLED must match. The portal reads the same variable. |
| `APP_TERMS_VERSION` | `2026-08-28` | text | Version of the terms users must accept. Changing it asks everyone again. |
| `LITERATURE_ENABLED` | `false` | `true`, `false` | Literature Search (Europe PMC). Set APP_LITERATURE_ENABLED on the portal too. |
| `ENABLE_REQUEST_TIMING` | `true` | `true`, `false` | Log how long requests take. |
| `SLOW_REQUEST_THRESHOLD_MS` | `1000` | whole number | Requests slower than this count as slow. |
| `MAX_UPLOAD_MB` | `100` | whole number | Largest accepted request body (uploads included), in MiB. |
| `MAX_WORKSPACE_STORAGE_MB` |  | whole number | Cap on each workspace's uploaded bytes, in MiB; workspace admins can set a lower limit, never a higher one. Unset = no cap. |

### Sign-in (Duar)

| Variable | Default | Values | What it does |
|---|---|---|---|
| `DUAR_URL` | `http://localhost:9003` | text | Duar address as the backend reaches it. |
| `DUAR_SERVICE_KEY` |  | text | **Secret.** Service key from the Duar admin panel. |
| `DUAR_SERVICE_NAME` | `docu-store` | text | Name this service has in Duar. |
| `DUAR_IDP_JWKS_URL` | `https://www.googleapis.com/oauth2/v3/certs` | text | Identity provider's public keys. Google by default. |
| `DUAR_IDP_AUDIENCE` |  | text | OAuth client ID of the portal. Required. |
| `DUAR_IDP_ISSUER` | `https://accounts.google.com` | text | Identity provider's issuer. Google by default. |
| `DUAR_CACHE_TTL` | `120` | number | Seconds to cache permission check results (accessible/can). 0 disables. |

### Databases, storage and queues

| Variable | Default | Values | What it does |
|---|---|---|---|
| `EVENTSTOREDB_URI` | `esdb://localhost:2113?tls=false` | text | EventStoreDB connection string. |
| `ENABLE_EXTERNAL_EVENT_STREAMING` | `true` | `true`, `false` | Publish events to Kafka. Plugins need it. |
| `KAFKA_BOOTSTRAP_SERVERS` | `localhost:19092` | text | Kafka address. |
| `KAFKA_TOPIC` | `docu_store_events` | text | Kafka topic for DocuStore events. |
| `MONGO_URI` | `mongodb://localhost:27017/?replicaSet=rs0` | text | **Secret.** MongoDB connection string. Needs a replica set. |
| `MONGO_DB` | `docu_store` | text | MongoDB database name. |
| `BLOB_BASE_URL` | `file://services/blobs` | text | Where uploads and page images are stored: `file://`, `s3://` or `az://`. |
| `BLOB_STORAGE_OPTIONS` | `{}` | JSON | **Secret.** Extra storage options as JSON. They override the AWS_* / AZURE_STORAGE_* variables. |
| `TEMPORAL_ADDRESS` | `localhost:7233` | text | Temporal server address. |
| `TEMPORAL_MAX_CONCURRENT_ACTIVITIES` | `10` | whole number | Max concurrent Temporal activities. Lower on dev to save memory. |
| `TEMPORAL_LLM_TASK_QUEUE` | `llm_processing` | text | Task queue of the LLM worker. Must match on every process. |
| `TEMPORAL_MAX_CONCURRENT_LLM_ACTIVITIES` | `2` | whole number | Max concurrent LLM activities. Ollama: 1-2, Cloud API: 5-10. |
| `WORKER_HEARTBEAT_INTERVAL_SECONDS` | `30` | whole number | How often each worker writes a heartbeat to MongoDB (seconds). |
| `WORKER_HEARTBEAT_STALE_SECONDS` | `90` | whole number | Heartbeats older than this are considered stale/offline. |
| `QDRANT_URL` | `http://localhost:6333` | text | Qdrant address. |
| `QDRANT_API_KEY` |  | text | **Secret.** Only for Qdrant Cloud or a protected server. |
| `QDRANT_COLLECTION_NAME` | `page_embeddings` | text | Page text vectors. |
| `QDRANT_COMPOUND_COLLECTION_NAME` | `compound_embeddings` | text | Structure vectors. |
| `QDRANT_SUMMARY_COLLECTION_NAME` | `summary_embeddings` | text | Summary vectors. |

### LLM for summaries and default

| Variable | Default | Values | What it does |
|---|---|---|---|
| `ARTIFACT_SUMMARIZATION_BATCH_SIZE` | `10` | whole number | Number of page summaries per batch in the sliding-window artifact summarization chain. |
| `OPENAI_API_KEY` |  | text | **Secret.** API key for OpenAI. Used when a provider is `openai`. |
| `ANTHROPIC_API_KEY` |  | text | **Secret.** API key for Anthropic (Claude). Used when provider is 'anthropic'. |
| `GOOGLE_API_KEY` |  | text | **Secret.** API key for Google Gemini. Used when provider is 'gemini'. |
| `ALLOW_CLOUD_LLM` | `true` | `true`, `false` | When False, the LLM layer refuses to construct any cloud provider (openai/anthropic/gemini) and raises. For confidential / air-gapped deployments where only local Ollama is permitted. |
| `USER_LLM_KEYS_ENABLED` | `false` | `true`, `false` | When True (self-serve), each workspace runs on the LLM keys its admins connect (UserLLMConfigStore) before falling back to the env LLM_* defaults, and may pick its own embedding model. The default keeps env-keyed behavior. |
| `TAMU_AI_ENABLED` | `false` | `true`, `false` | Offer TAMU AI (Texas A&M's AI Chat API) as a workspace LLM provider. Only Texas A&M members can get a key, so it is off unless a deployment opts in. |
| `USER_LLM_KEYS_SECRET` |  | text | **Secret.** Fernet key(s) that encrypt workspace LLM API keys at rest, comma-separated: the first encrypts, all decrypt (put a new key first to rotate). Required when USER_LLM_KEYS_ENABLED=true. Generate: python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())' |
| `LLM_REASONING` | `off` | `off`, `low`, `medium`, `high` | Reasoning/thinking effort for batch LLM. 'off' disables it. |
| `LLM_PROVIDER` | `ollama` | `ollama`, `openai`, `anthropic`, `gemini`, `azure_foundry` | Provider for summaries, and the default for chat and NER. |
| `LLM_MODEL_NAME` | `gemma4:31b` | text | Model for summaries, and the default for chat and NER. |
| `LLM_BASE_URL` | `http://localhost:11434` | text | Ollama base URL. Ignored for cloud providers. |
| `LLM_API_KEY` |  | text | **Secret.** API key for cloud LLM providers (OpenAI, Gemini). Not needed for Ollama. |
| `AZURE_FOUNDRY_ENDPOINT` |  | text | Azure OpenAI resource endpoint (e.g. https://\<account>.openai.azure.com/); the versionless /openai/v1/ path is appended. Authentication uses AKS Workload Identity. |
| `AZURE_FOUNDRY_REQUEST_TIMEOUT_SECONDS` | `60.0` | number | Per-request timeout for Azure AI Foundry calls. |
| `LLM_TEMPERATURE` | `0.1` | number | Low temperature for deterministic summaries. |
| `LLM_NUM_CTX` | `32768` | whole number | Ollama context window (num_ctx). Ollama otherwise defaults to the model's max context, whose KV cache can exceed VRAM and force slow CPU offload (e.g. gemma4:31b loads at 256K → 74GB > 48GB A6000). Ignored for cloud providers. None = let Ollama decide. |

### LLM for chat

| Variable | Default | Values | What it does |
|---|---|---|---|
| `CHAT_LLM_PROVIDER` |  | `ollama`, `openai`, `anthropic`, `gemini`, `azure_foundry` | LLM provider for chat. Falls back to llm_provider if not set. |
| `CHAT_LLM_MODEL_NAME` |  | text | Model name for chat. Falls back to llm_model_name if not set. |
| `CHAT_LLM_BASE_URL` |  | text | Base URL for chat LLM. Falls back to llm_base_url if not set. |
| `CHAT_LLM_API_KEY` |  | text | **Secret.** API key for chat LLM. Falls back to llm_api_key if not set. |
| `CHAT_LLM_TEMPERATURE` | `0.3` | number | Slightly higher temperature for more conversational chat responses. |
| `CHAT_LLM_REASONING` | `off` | `off`, `low`, `medium`, `high` | Reasoning effort for the base/quick-mode chat LLM, and the inheritance baseline for the synthesis/retrieval knobs. 'off' disables it. |
| `CHAT_SYNTHESIS_REASONING` |  | `off`, `low`, `medium`, `high` | Reasoning effort for the thinking/deep_thinking answer-generation client (query planning, synthesis, inline verification). None inherits CHAT_LLM_REASONING. Note: Ollama reasoning is on/off only — the level matters only for cloud providers. |
| `CHAT_RETRIEVAL_REASONING` |  | `off`, `low`, `medium`, `high` | Reasoning effort for the agentic-retrieval tool-calling client (thinking/deep_thinking). None inherits CHAT_LLM_REASONING. |

### Entity extraction (NER), metadata and structures

| Variable | Default | Values | What it does |
|---|---|---|---|
| `NER_MAX_CHAR_BUFFER` | `5000` | whole number | Max chars per LLM chunk in NER extraction. Higher = fewer LLM calls but more tokens per call. |
| `NER_LLM_PROVIDER` |  | `ollama`, `openai`, `gemini`, `azure_foundry` | Provider for LLM NER. Falls back to llm_provider. Supports ollama/openai/gemini/azure_foundry; anthropic → dictionary-only NER. |
| `NER_LLM_MODEL_NAME` |  | text | Model for LLM NER. Falls back to llm_model_name. |
| `NER_LLM_BASE_URL` |  | text | Base URL for Ollama NER. Falls back to llm_base_url. Ignored for cloud providers. |
| `NER_LLM_API_KEY` |  | text | **Secret.** API key for cloud NER provider. Falls back to the provider's key / llm_api_key. |
| `GLINER2_MODEL_NAME` | `fastino/gliner2-large-v1` | text | GLiNER2 model for structured document metadata extraction. |
| `CSER_IDLE_SECONDS` | `300` | number | Idle seconds before the CSER child process exits and frees its memory. |
| `CSER_CUDA_VISIBLE_DEVICES` |  | text | CUDA_VISIBLE_DEVICES for the CSER child only, e.g. '0'. Lets the worker run with CUDA_VISIBLE_DEVICES='' so only CSER uses the GPU. Unset: inherit. |

### Embeddings, search and reranker

| Variable | Default | Values | What it does |
|---|---|---|---|
| `EMBEDDING_MODEL_PROVIDER` | `sentence-transformers` | `sentence-transformers`, `openai`, `gemini`, `openrouter`, `azure_foundry` | sentence-transformers runs EMBEDDING_MODEL_NAME locally; the others call that model over the provider's API at EMBEDDING_DIMENSIONS dimensions. azure_foundry uses AZURE_FOUNDRY_ENDPOINT with AKS Workload Identity, no key; EMBEDDING_MODEL_NAME is the deployment name. |
| `EMBEDDING_API_KEY` |  | text | **Secret.** API embedding key. Falls back to OPENAI_API_KEY / GOOGLE_API_KEY. |
| `EMBEDDING_BASE_URL` |  | text | OpenAI-compatible endpoint for provider=openai (e.g. an Azure AI Foundry v1 URL). |
| `EMBEDDING_MODEL_NAME` | `ibm-granite/granite-embedding-english-r2` | text | Changing it requires re-embedding every document. |
| `EMBEDDING_DIMENSIONS` | `768` | whole number | Vector dimensionality of the Qdrant text/summary collections. |
| `EMBEDDING_DEVICE` | `auto` | `auto`, `cpu`, `cuda`, `mps` | Where the text embedding model runs. `auto` picks CUDA, then Apple MPS, then the CPU. A device that is missing falls back to the CPU. |
| `EMBEDDING_QUERY_PREFIX` |  | text | Prefix for query text, for models trained with one. Blank uses the model's known prefix (nomic-embed-text-v1.5: 'search_query: '); granite uses none. |
| `EMBEDDING_DOCUMENT_PREFIX` |  | text | Prefix for document text, for models trained with one. |
| `SMILES_EMBEDDING_MODEL_NAME` | `DeepChem/ChemBERTa-77M-MTR` | text | Structure embedding model. |
| `SMILES_EMBEDDING_DEVICE` | `auto` | `auto`, `cpu`, `cuda`, `mps` | Where the structure embedding model runs. Same choices as `EMBEDDING_DEVICE`. |
| `RERANKER_MODEL_NAME` | `cross-encoder/ms-marco-MiniLM-L-12-v2` | text | Model that re-orders search results. |
| `RERANKER_DEVICE` | `auto` | `auto`, `cpu`, `cuda`, `mps` | Where the reranker runs. Same choices as `EMBEDDING_DEVICE`. |
| `RERANKER_ENABLED` | `true` | `true`, `false` | Turn the reranker on or off. |
| `RERANKER_ABSTAIN_FLOOR` | `0.05` | number | If no candidate scores above this, the reranker returns the first-stage order unscored instead of a ranking it has no signal for. Calibrated to the model's score distribution -- retune when changing RERANKER_MODEL_NAME. 0 disables abstention. |
| `CHUNK_SIZE` | `1000` | whole number | Max characters per chunk (~200-250 tokens). Adjust when switching models. |
| `CHUNK_OVERLAP` | `200` | whole number | Overlapping characters between chunks. Typically 10-20% of chunk_size. |
| `SPARSE_ENCODING_ENABLED` | `false` | `true`, `false` | Enable sparse (TF-IDF) vectors in hybrid search. When False, only dense search is used. |
| `EMBEDDING_ENABLE_CONTEXT_ENRICHMENT` | `true` | `true`, `false` | Prepend document title/tags/summary context to chunks before dense embedding. |

### Chat behaviour

| Variable | Default | Values | What it does |
|---|---|---|---|
| `CHAT_MAX_RETRIEVAL_RESULTS` | `10` | whole number | Max sources to retrieve per query. |
| `CHAT_MAX_RETRIES` | `1` | whole number | Max grounding verification retries. |
| `CHAT_DEBUG` | `false` | `true`, `false` | Enable verbose debug logging for the entire chat agent chain, with the text of questions and answers. |
| `CHAT_DEFAULT_MODE` | `thinking` | `quick`, `thinking`, `deep_thinking` | Default chat pipeline mode. 'quick' = 4-step, 'thinking' = 5-stage, 'deep_thinking' = thinking + page images. |
| `CHAT_ENABLE_SUB_QUERIES` | `true` | `true`, `false` | Allow Thinking Mode to decompose complex queries into sub-queries. |
| `CHAT_ENABLE_HYDE` | `true` | `true`, `false` | Allow Thinking Mode to generate hypothetical answers for embedding (exploratory only). |
| `CHAT_THINKING_MAX_RETRIEVAL_RESULTS` | `15` | whole number | Max sources for Thinking Mode standard retrieval. |
| `CHAT_CONTEXT_BUDGET_CHARS` | `12000` | whole number | Max characters of context sent to the model per turn. |
| `CHAT_ACCUMULATOR_BUDGET_CHARS` | `1000000` | whole number | Max characters gathered while searching the workspace's documents. A safety limit, not what reaches the model. |
| `LITERATURE_ACCUMULATOR_BUDGET_CHARS` | `1000000` | whole number | The same limit for Literature Search. |
| `CHAT_VERIFICATION_COVERAGE_THRESHOLD` | `0.7` | number | Citation coverage ratio below which LLM verification is triggered. |
| `CHAT_VERIFICATION_RELEVANCE_THRESHOLD` | `0.4` | number | Avg relevance score below which LLM verification is triggered. |
| `CHAT_FACTUAL_SKIP_UNFILTERED` | `true` | `true`, `false` | In factual mode with NER filters, skip the unfiltered seed search when filtered results are sufficient. |
| `CHAT_DEEP_THINKING_MAX_IMAGES` | `5` | whole number | Max page images to include in Deep Thinking synthesis prompt. |
| `CHAT_AGENT_MAX_ITERATIONS` | `5` | whole number | Max tool-calling iterations in the agentic retrieval loop. |
| `CHAT_AGENT_ITERATION_TIMEOUT_S` | `30.0` | number | Timeout per single iteration (LLM call + tool execution) in seconds. |
| `CHAT_AGENT_TOTAL_TIMEOUT_S` | `120.0` | number | Total timeout for the entire agentic retrieval loop. |
| `CHAT_AGENT_TOOL_CALLING_MODE` | `auto` | `auto`, `native`, `react` | Tool calling mode: 'auto' picks based on provider, 'native' for OpenAI, 'react' for Ollama. |
| `CHAT_FOLLOW_UP_CONTEXT_BUDGET` | `4000` | whole number | Character budget for follow-up conversation context window. |
| `CHAT_SMILES_RESOLUTION_ENABLED` | `true` | `true`, `false` | Enable deterministic SMILES detection + compound resolution in chat pipeline. |
| `CHAT_SMILES_EXACT_THRESHOLD` | `0.99` | number | Cosine similarity threshold for exact SMILES match in chat. |
| `CHAT_SMILES_SIMILAR_THRESHOLD` | `0.85` | number | Cosine similarity threshold for similar SMILES search in chat. |
| `CHAT_SMILES_MAX_RESULTS` | `5` | whole number | Max compound results per detected SMILES in chat. |
| `CHAT_ENABLE_ENTITY_ACCUMULATION` | `true` | `true`, `false` | Accumulate NER entities from previous grounded turns for multi-turn continuity. |
| `CHAT_CLEAR_NER_FILTERS` | `false` | `true`, `false` | Drop extracted entity filters before retrieval, so search is unconstrained. Ablation of the domain-constraint mechanism. |
| `CHAT_ENABLE_BIOACTIVITY_TOOL` | `true` | `true`, `false` | Expose the structured bioactivity lookup (and its deterministic pre-fetch). When False, quantitative questions must be answered by vector search alone. |
| `CHAT_ENABLE_STRUCTURE_TOOL` | `true` | `true`, `false` | Expose chemical-structure lookup over the compound embeddings. When False, structure-based questions lose their retrieval path. |
| `CHAT_ENABLE_GROUNDING_VERIFICATION` | `true` | `true`, `false` | Run inline citation/grounding verification and its retry loop. |
| `CHAT_ENABLE_ANSWER_FORMATTING` | `true` | `true`, `false` | Run the answer-formatting rewrite that moves the most directly responsive passage to the front. Off streams the synthesis draft verbatim -- one LLM call fewer, and no rewrite step for a model to echo its brief into. Applies to Quick and Thinking alike. |
| `CHAT_ENABLE_RETRIEVAL` | `true` | `true`, `false` | Retrieve context at all. When False the model answers from parametric memory — the zero-retrieval floor for the ablation study. |

### Prompts and tracing (Langfuse)

| Variable | Default | Values | What it does |
|---|---|---|---|
| `PROMPT_REPOSITORY_TYPE` | `langfuse` | `langfuse`, `yaml` | `langfuse`, or `yaml` to use only the prompts shipped with the release. |
| `LANGFUSE_HOST` | `http://localhost:3000` | text | Langfuse address. |
| `LANGFUSE_PUBLIC_KEY` |  | text | Langfuse project public key. |
| `LANGFUSE_SECRET_KEY` |  | text | **Secret.** Langfuse project secret key. |

### Plugins and Browse

| Variable | Default | Values | What it does |
|---|---|---|---|
| `BROWSE_STICKY_CATEGORIES` | `date,target` | text | Tag categories always shown in Browse, comma-separated. |
| `ENABLED_PLUGINS` |  | text | Comma-separated list of plugin package names to load. |
| `PLUGIN_DIR` | `services/plugins` | folder | Folder plugins are loaded from. |
| `PLUGIN_MAX_CONCURRENT_ACTIVITIES` | `5` | whole number | Max concurrent Temporal activities for all plugin workers. |

### MongoDB collection names

Leave these at their defaults; changing one on a running system hides the existing data: `MONGO_PAGES_COLLECTION`, `MONGO_ARTIFACTS_COLLECTION`, `MONGO_TRACKING_COLLECTION`, `MONGO_TAG_DICTIONARY_COLLECTION`, `MONGO_USER_PREFERENCES_COLLECTION`, `MONGO_USER_ACTIVITY_COLLECTION`, `MONGO_TERMS_ACCEPTANCE_COLLECTION`, `MONGO_TOKEN_USAGE_COLLECTION`, `MONGO_TOKEN_LIMITS_COLLECTION`, `MONGO_WORKSPACE_LLM_PROVIDERS_COLLECTION`.

### Read by libraries, not by DocuStore

| Variable | What it does |
|---|---|
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_DEFAULT_REGION`, `AWS_ENDPOINT_URL` | **Secret.** S3 storage (`BLOB_BASE_URL=s3://…`). `AWS_ENDPOINT_URL` only for MinIO, R2 and similar. |
| `AZURE_STORAGE_ACCOUNT_NAME`, `AZURE_STORAGE_ACCOUNT_KEY`, `AZURE_STORAGE_CONNECTION_STRING` | **Secret.** Azure Blob Storage (`BLOB_BASE_URL=az://…`). The account name alone signs in with a managed identity. |
| `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_FEDERATED_TOKEN_FILE` | AKS Workload Identity for `azure_foundry`. AKS sets them. The API and the LLM worker need them, and the CPU/IO worker too when `EMBEDDING_MODEL_PROVIDER=azure_foundry`. |
| `OPENAI_BASE_URL` | Sends `openai` calls to another OpenAI-compatible address. |
| `HF_HOME` | Cache folder for downloaded models. |
| `CUDA_VISIBLE_DEVICES` | GPUs the process may use. See `CSER_CUDA_VISIBLE_DEVICES`. |
| `PIPELINE_WORKER_NAME` | Checkpoint name of the pipeline worker (default `pipeline_worker`). A new name replays every event. |

## Portal (web)

Read when the container starts, so one image works everywhere. For local development `NEXT_PUBLIC_` versions exist too; see [`web/apps/portal/.env.example`](../web/apps/portal/.env.example).

| Variable | Default | What it does |
|---|---|---|
| `APP_URL` | `http://localhost:15000` | Address of the portal. |
| `APP_API_URL` | `http://localhost:8000` | Address of the API as the browser reaches it. |
| `APP_DUAR_URL` | `http://localhost:9003` | Address of Duar as the browser reaches it. |
| `APP_DUAR_INTERNAL_URL` |  | Address of Duar as the portal's server reaches it, if different. |
| `APP_DUAR_SERVICE_KEY` |  | **Secret.** Duar service key for the portal's token endpoint. Never sent to the browser. |
| `APP_GOOGLE_CLIENT_ID`, `APP_GITHUB_CLIENT_ID`, `APP_ENTRA_ID_CLIENT_ID` |  | Sign-in button for each provider that is set. |
| `APP_ENTRA_ID_TENANT_ID` |  | Microsoft Entra tenant. The Entra button needs it too. |
| `APP_SELF_SERVE_ENABLED` | `false` | Shows sign-up and invite links. |
| `APP_LITERATURE_ENABLED` | `false` | Shows Literature Search. Set LITERATURE_ENABLED on the backend too. |
| `APP_UMAMI_URL`, `APP_UMAMI_WEBSITE_ID` |  | Umami web analytics. |
| `NEXT_PUBLIC_BASE_PATH` |  | Serves the portal under a path, e.g. `/docustore`. **Set when building the image**, not at start. |

Ports and passwords of the bundled databases, Langfuse and Umami are in [`.env.prod.example`](../.env.prod.example).
