"""Which device a local PyTorch model runs on."""

from __future__ import annotations

from typing import Literal

import structlog

logger = structlog.get_logger()

Device = Literal["auto", "cpu", "cuda", "mps"]


def resolve_device(device: Device) -> str:
    """Best device this process can see for ``auto``; an explicit one, or cpu if missing."""
    import torch  # heavy import — deferred until a model is set up

    if device == "cpu":
        return "cpu"
    available = {
        "cuda": torch.cuda.is_available(),
        "mps": torch.backends.mps.is_available(),
    }
    if device == "auto":
        return next((name for name, present in available.items() if present), "cpu")
    if not available[device]:
        logger.warning("device_not_available_falling_back_to_cpu", device=device)
        return "cpu"
    return device
