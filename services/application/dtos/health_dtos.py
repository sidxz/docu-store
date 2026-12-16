"""DTOs for the system health endpoint."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ReEmbedTarget = Literal["text", "smiles", "summaries"]

ALL_REEMBED_TARGETS: list[ReEmbedTarget] = ["text", "smiles", "summaries"]


class SystemInfo(BaseModel):
    app_version: str
    python_version: str
    os_info: str
    hostname: str
    uptime_seconds: float
    timestamp: str  # ISO format


class GpuDevice(BaseModel):
    index: int
    name: str
    memory_total_mb: int
    memory_used_mb: int
    memory_free_mb: int


class GpuInfo(BaseModel):
    cuda_available: bool
    mps_available: bool
    cuda_version: str | None = None
    device_count: int = 0
    devices: list[GpuDevice] = []
    # GPU hidden from this process but given to its CSER child (CSER_CUDA_VISIBLE_DEVICES).
    gpu_on_demand: bool = False


class ServiceStatus(BaseModel):
    name: str
    status: Literal["healthy", "unhealthy", "degraded", "disabled"]
    latency_ms: float | None = None
    version: str | None = None
    error: str | None = None
    details: dict | None = None


class ModelStatus(BaseModel):
    name: str
    loaded: bool
    device: str  # "cpu" | "cuda" | "mps"
    model_name: str
    inference_ok: bool | None = None
    error: str | None = None


class ConfigSummary(BaseModel):
    app_env: str
    llm_provider: str
    llm_model: str
    chat_llm_provider: str
    chat_llm_model: str
    embedding_model: str
    embedding_device: str
    smiles_model: str
    smiles_device: str
    reranker_enabled: bool
    reranker_model: str | None = None
    reranker_device: str | None = None
    kafka_enabled: bool
    temporal_max_concurrent_activities: int
    temporal_max_concurrent_llm_activities: int


class WorkerHeartbeat(BaseModel):
    """Status snapshot from a single worker process."""

    worker_id: str  # "{worker_type}:{hostname}:{pid}"
    worker_type: (
        str  # api_server, temporal_cpu, temporal_llm, pipeline, read_projector, plugin_consumer
    )
    worker_name: str  # Human-readable label
    hostname: str
    pid: int
    status: Literal["online", "offline"]  # Computed by reader from staleness
    gpu: GpuInfo
    loaded_models: list[ModelStatus] = []
    system: SystemInfo
    started_at: str  # ISO timestamp
    last_heartbeat: str  # ISO timestamp


class LogProblem(BaseModel):
    """One warning or error, with its repeats counted."""

    id: str
    level: Literal["warning", "error"]
    service: str  # The process that logged it
    host: str  # Where it was last seen
    event: str
    summary: str
    details: str
    count: int
    first_seen: str  # ISO timestamp
    last_seen: str  # ISO timestamp


class DetailedHealthResponse(BaseModel):
    overall_status: Literal["healthy", "degraded", "unhealthy"]
    system: SystemInfo
    gpu: GpuInfo
    services: list[ServiceStatus]
    models: list[ModelStatus]
    config: ConfigSummary
    workers: list[WorkerHeartbeat] = []
    problems: list[LogProblem] | None = None  # None: not a development deployment, or off
    checked_at: str  # ISO timestamp


class BulkReEmbedRequest(BaseModel):
    """Request body for selective re-embedding."""

    targets: list[ReEmbedTarget] = Field(default_factory=lambda: list(ALL_REEMBED_TARGETS))


class BulkWorkflowResponse(BaseModel):
    """Response for bulk workflow trigger operations."""

    triggered: int
    workflow_ids: list[str]
    targets: list[ReEmbedTarget] = Field(default_factory=list)
