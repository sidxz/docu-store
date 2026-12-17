# Changelog

Changes to the API, workers and web portal. The CLI keeps its own log in [cli/CHANGELOG.md](cli/CHANGELOG.md).

## [Unreleased]

### Added
- Text embeddings can run on Azure AI Foundry without an API key: `EMBEDDING_MODEL_PROVIDER=azure_foundry` signs in with AKS Workload Identity. The Temporal CPU/IO worker needs the identity too.

### Changed
- The text embedding, structure embedding and reranker models use a GPU when their process can see one. `EMBEDDING_DEVICE`, `SMILES_EMBEDDING_DEVICE` and `RERANKER_DEVICE` now default to `auto` instead of `cpu`, and `docker-compose.prod.yml` no longer sets them. Set `cpu` to keep a model off a shared GPU.

### Fixed
- The structure embedding model and the reranker fall back to the CPU when the configured device is missing, as the text embedding model already did.

## [2.7.1] - 2026-12-16

Released as `services-v2.7.1`. Use it with `web-v2.2.0`.

### Changed
- Logs also leave out single compound names, structures RDKit rejects, and search text repeated in error messages.

### Fixed
- The document list loads again. The API rejected the sort order the portal and the CLI send.
- Chats with TAMU AI can look things up more than once per question.
- The chat latency chart on the Stats page works on Azure DocumentDB.
- The services image starts without `LOG_DIR`, and the portal's health check in `docker-compose.prod.yml` works on hosts with IPv6.

## [2.7.0] - 2026-12-16

Released as `services-v2.7.0` and `web-v2.2.0`. Deploy them together.

### Changed
- Lists, search, browse, export and chat answer 503 while Duar can't be reached, because there is no document list to filter by.
- Tag suggestions, popular tags, author matching in chat and the PubChem plugin cover only documents the caller can open. Sources carried over from an earlier answer are checked again for each new question.
- Creating a page, or starting an embedding from search, needs edit permission on the document.
- An upload whose permissions can't be recorded in Duar fails and leaves nothing behind. It used to succeed and leave a document nobody could open. `visibility` accepts only `workspace` or `private`.
- **API:** a search-history entry is deleted with `POST /user/activity/searches/delete` and the text in the body, instead of `DELETE /user/activity/searches/{text}`.
- **API:** page search returns the first 1,000 characters of a page and no `storage_location`; summary search no longer returns `metadata`. `limit` and `skip` have bounds on the document and chat lists.
- Logs give the length of questions, names, structures and titles instead of the text, and access lines leave out the query string. Set `APP_ENV=development` or `CHAT_DEBUG=true` to see the text.
- The API no longer allows credentialed cross-origin requests. It authenticates with headers, so clients are not affected.
- A tab keeps the workspace it was opened in. Switching workspace in another tab reloads it.
- Images in chat answers are shown as their alt text, and notifications no longer quote the answer.
- `docker-compose.infra.yml` no longer publishes the ports of EventStoreDB, Temporal, Qdrant and the Temporal, Kafka and Qdrant UIs. Uncomment the ones you need, on a private network only.

### Fixed
- Deleting a page removes its search entries, and search leaves out pages that no longer exist.
- Importing a paper is refused as a duplicate only when you can open the existing copy.
- `.env.prod.example` lists `DUAR_IDP_AUDIENCE` and `APP_DUAR_SERVICE_KEY`, which are required.

## [2.6.0] - 2026-12-16

Released as `services-v2.6.0`.

### Changed
- A failed row on the Status page shows the kind of error, for example `ConnectionError`. Chat errors, failed chat steps and a failed embedding start are shorter too. The full text is in the container logs.

### Removed
- `GET /search/health`. Use `GET /health` for probes; admins have the Status page.
- Settings that nothing read: `API_HOST`, `API_PORT`, `CHAT_MAX_HISTORY_MESSAGES`, `BROWSE_DEFAULT_CATEGORY_LIMIT` and the four `EVAL_JUDGE_*`. A deployment that still sets them is not affected. `API_PORT` still sets the host port in `docker-compose.prod.yml`.

## [2.5.0] - 2026-12-16

Released as `services-v2.5.0` and `web-v2.1.1`.

### Changed
- The Warnings & Errors list on the Status page exists only where `APP_ENV=development` is set. With any other value, or none, warnings and errors are neither recorded nor returned by the API, and `STATUS_LOG_ENABLED=true` does not change that. They stay in the container logs.

### Fixed
- A document's summary covers all its pages. It could start while the last page was still being summarized and leave that page out.
- Tags, labels, embeddings and summaries that change while a workflow is already working on the document are picked up by one more run of it. The change was dropped when it arrived at the wrong moment.
- Starting a workflow that is already running is no longer logged as an error, and saving a page that changed meanwhile no longer repeats its structure embedding.
- The Warnings & Errors list masks a search that looks like a key.
- Model Configuration on the Stats page shows the text and structure embedding models instead of `[object Object]`.

## [2.4.1] - 2026-12-16

Released as `services-v2.4.1`.

### Fixed
- The Warnings & Errors list on the Status page masks a search query that an error message repeats, for example in the URL that failed.

## [2.4.0] - 2026-12-15

Released as `services-v2.4.0` and `web-v2.1.0`.

### Added
- Azure AI Foundry as an LLM provider (`LLM_PROVIDER=azure_foundry`, `AZURE_FOUNDRY_ENDPOINT`) for summaries, chat and entity extraction. It signs in with AKS Workload Identity, so there is no API key to store.
- The Status page lists warnings and errors from the API and every worker, with repeats counted and kept for 7 days. Any workspace admin sees the whole deployment's, without search text; set `STATUS_LOG_ENABLED=false` on the API and all workers to turn it off. It is always off with self-serve.
- An "Entity extraction" row on the Status page shows the provider and model in use, and turns degraded when that provider can only give dictionary matches.

### Fixed
- Compound extraction no longer loses its results when something else updates the page while it runs, and a failed extraction is retried and shown as failed instead of completed.
- Timeouts, dropped connections and 5xx answers from an LLM provider are reported as such and retried.
- `ALLOW_CLOUD_LLM=false` applies to entity extraction too. A cloud provider set for it is refused, like for summaries and chat.

### Security
- filelock 4.3.0 (was 4.2.1).

## [2.3.1] - 2026-12-13

Released as `services-v2.3.1` and `web-v2.0.2`.

### Fixed
- The GPU & Compute card on the Status page is labelled as the API server's. It reported only what the API process sees, so a deployment whose GPU is used by the workers read "CUDA: Not available". The card now lists each online worker that has a GPU.
- A worker whose GPU is hidden and handed to its CSER process only (`CSER_CUDA_VISIBLE_DEVICES`) shows "GPU on demand" on the Status page instead of no GPU.

## [2.3.0] - 2026-12-11

Released as `services-v2.3.0` and `web-v2.0.1`.

### Added
- The Status page has two rows for event processing, "Event processing: read models" and "Event processing: pipeline". A row turns unhealthy when an event has waited more than 5 minutes and nothing has been processed in that time, so a worker that stopped receiving events no longer looks healthy while new uploads never appear.
- A service row on the Status page shows its error without being expanded.

### Fixed
- Event-store connections send keepalive pings, so a worker whose connection dropped silently exits and is restarted instead of waiting forever. An `EVENTSTOREDB_URI` that already sets `KeepAliveInterval` or `KeepAliveTimeout` keeps its own values.
- Citation Frequency on the Stats page lists only the workspace's documents. Papers cited in Literature Search answers were listed as documents and lowered the never-cited count.

### Changed
- kurrentdbclient 1.3.6 (was 1.2.1), which brings grpcio 1.81.2.

### Security
- Web portal: DOMPurify 3.5.1 (was 3.4.17, CVE-2026-144292), used by diagram rendering in chat.

## [2.2.0] - 2026-12-08

Released as `services-v2.2.0`. The web portal stays at `web-v2.0.0`.

### Changed
- CSER compound extraction runs in a separate process that loads its models on the first page and exits after 5 minutes without work, so the GPU (or RAM) it uses is freed between ingestions. The first page after an idle period waits about 2 minutes for the models to load again. Set `CSER_IDLE_SECONDS` to change the idle limit.

### Added
- `CSER_CUDA_VISIBLE_DEVICES` sets `CUDA_VISIBLE_DEVICES` for the CSER process only. A worker can run with `CUDA_VISIBLE_DEVICES=""` so that nothing but CSER uses the GPU.

## [2.1.2] - 2026-11-30

Released as `services-v2.1.2`. The web portal stays at `web-v2.0.0`.

### Fixed
- The first chat or search after the API starts no longer waits for models to load. The startup warm-up loaded its models into a container that requests never used, so every model loaded a second time on first use and was held in memory twice.
- A chat message no longer rebuilds the NER gazetteer (three times per message) or reloads the GLiNER2 model. Both are built once per process.
- Loading or running a model no longer blocks other requests. Embedding, ChemBERTa, reranker and GLiNER2 work runs off the event loop, so health checks and other requests keep answering while a chat runs.
- CSER compound extraction, page-image writes during parsing, the PDF download in metadata extraction and the page-image check in summarization no longer block a Temporal worker's event loop.
- Opening a document's PDF no longer blocks other API requests while the file is read from storage.

### Changed
- The API takes a few seconds longer to start: it loads GLiNER2 and imports the LLM provider SDKs before it serves requests. Every API and worker process also builds the NER gazetteer once when it starts.

### Security
- The services image ships LibreOffice 26.8.3.1 from Debian's security repository, which fixes CVE-2026-63277. The image build's security update could not install it before: the new version needs new dependencies, and the build only upgraded packages already installed.

## [2.1.1] - 2026-11-17

Released as `services-v2.1.1`. The web portal stays at `web-v2.0.0`.

### Fixed
- Prompts served from Langfuse reach the model with single braces. The JSON examples in `chat_query_planning`, `chat_question_analysis` and `chat_grounding_verification` arrived as `{{ … }}`. On the first start, the API publishes corrected versions of these prompts, which replace any edit made to them in the Langfuse UI. The edit stays in each prompt's history.
- Query planning and question analysis write their search queries in the language of the question. The model sometimes mixed in words from another language.

## [2.1.0] - 2026-11-17

Released as `services-v2.1.0`. The web portal stays at `web-v2.0.0`.

### Added
- The API publishes the release's bundled prompts to Langfuse when it starts, in the background. A new Langfuse version is created only when a bundled prompt changed, so restarts add nothing. It uses the existing `LANGFUSE_HOST`, `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY`. When upgrading, remove any step that seeds prompts into Langfuse from outside: a version written from outside after the app's own counts as an edit and stays in use.
- A prompt edited in the Langfuse UI stays in use until a release ships a changed version of that same prompt. The release's version then takes over, and the edit stays in the prompt's history. The version the app last published carries the `bundled` label. The first start after upgrading is the exception: nothing carries the label yet, so a prompt whose current Langfuse version differs from the bundled one is replaced by the bundled one.

### Fixed
- A prompt missing from Langfuse, or an unreachable Langfuse, no longer fails the LLM call. The bundled prompt is used instead.
- Fetching a prompt no longer blocks the event loop while Langfuse is slow to answer.
- `PROMPT_REPOSITORY_TYPE=yaml` finds the bundled prompts. It looked in a folder that does not exist.

### Removed
- `make langfuse-seed` and `scripts/seed_langfuse_prompts.py`. `make docker-up` no longer seeds prompts; the API publishes them on its first start.

## [2.0.0] - 2026-11-17

Released as `services-v2.0.0` and `web-v2.0.0`.

### Added
- Per-workspace storage limits. Workspace admins set one in Settings → Storage, and `MAX_WORKSPACE_STORAGE_MB` caps every workspace on the deployment (unset means no cap). The lower of the two applies, to admins as well. An upload that would go over it is refused with HTTP 413 before anything is stored.
- Settings → Storage for workspace admins: uploaded size against the limit, disk use including page images and parsed text, and a limit editor that stops at the deployment cap.
- `GET /workspace/storage` and `PUT /workspace/storage/limit`, for workspace admins. A limit above the deployment cap returns 422.
- Documents record the size of their uploaded file (`source_size_bytes`).

### Changed
- **Breaking:** blob storage is organized by workspace. All of a document's files live under `workspaces/{workspace_id}/artifacts/{artifact_id}/`. Nothing moves existing files, so on an existing install, documents uploaded before this change lose their page images, thumbnails and other derived files until those are moved to the new paths. Start from an empty blob store, or move the files before upgrading.
- Deleting a document deletes all of its stored files.

### Fixed
- A document's original file is stored with its page images and parsed text.
- Deleting a document removes it from document lists.

### Security
- Dependencies updated past their published advisories. Services: Pillow 13.0.0 (with docling 2.142.1, the first release that supports it), pypdf 7.1.0, dnspython 2.9.2, mail-parser 4.11.0, pyasn1 0.6.5, soupsieve 4.1.1, temporalio 1.35.0, certifi 2026.10.19, filelock 4.2.1, setuptools 84.1.0 and OpenTelemetry 1.45.2. Web: Next.js 16.4.6, zod 4.6.7 and fast-uri 3.1.9.
