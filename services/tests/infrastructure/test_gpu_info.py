"""gpu_on_demand: a process with the GPU hidden whose CSER child gets it."""

import pytest
import torch

from infrastructure.config import settings
from infrastructure.health.gpu_info import get_gpu_info


@pytest.mark.parametrize(
    ("cser_devices", "cuda", "expected"),
    [
        ("0", False, True),  # ned temporal worker: GPU hidden, CSER child gets card 0
        ("0", True, False),  # process sees the GPU itself
        (None, False, False),  # no GPU anywhere
    ],
)
def test_gpu_on_demand(monkeypatch, cser_devices, cuda, expected):
    monkeypatch.setattr(settings, "cser_cuda_visible_devices", cser_devices)
    monkeypatch.setattr(torch.cuda, "is_available", lambda: cuda)
    monkeypatch.setattr(torch.cuda, "device_count", lambda: 0)

    assert get_gpu_info().gpu_on_demand is expected
