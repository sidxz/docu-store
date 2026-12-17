"""The local models pick the best device they can see, and never one that is missing."""

import pytest
import torch

from infrastructure.config import Settings
from infrastructure.embeddings.chemberta_generator import ChemBertaEmbeddingGenerator
from infrastructure.embeddings.sentence_transformer_generator import SentenceTransformerGenerator
from infrastructure.rerankers.cross_encoder_reranker import CrossEncoderReranker


@pytest.mark.parametrize(
    "model", [SentenceTransformerGenerator, ChemBertaEmbeddingGenerator, CrossEncoderReranker]
)
@pytest.mark.parametrize(
    ("setting", "cuda", "mps", "expected"),
    [
        ("auto", True, False, "cuda"),
        ("auto", True, True, "cuda"),
        ("auto", False, True, "mps"),
        ("auto", False, False, "cpu"),
        ("cpu", True, True, "cpu"),  # an explicit choice wins over the GPU
        ("cuda", True, False, "cuda"),
        ("cuda", False, False, "cpu"),  # asked for, not there
        ("mps", False, False, "cpu"),
    ],
)
def test_model_device(monkeypatch, model, setting, cuda, mps, expected):
    monkeypatch.setattr(torch.cuda, "is_available", lambda: cuda)
    monkeypatch.setattr(torch.backends.mps, "is_available", lambda: mps)

    assert model(device=setting).device == expected


@pytest.mark.parametrize(
    "field", ["embedding_device", "smiles_embedding_device", "reranker_device"]
)
def test_device_settings_default_to_auto(field):
    assert Settings.model_fields[field].default == "auto"
