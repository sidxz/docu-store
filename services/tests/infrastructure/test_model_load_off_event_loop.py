"""A cold model load must not freeze the API's event loop.

Loading a model takes up to a minute. Done on the event loop, it stalls every
other request for that long, health checks included, so the first request after
a restart looked like a failed deploy. These adapters must load in a thread.
"""

import asyncio
import time

import pytest

from infrastructure.embeddings.chemberta_generator import ChemBertaEmbeddingGenerator
from infrastructure.embeddings.sentence_transformer_generator import (
    SentenceTransformerGenerator,
)
from infrastructure.ner.gliner2_extractor import GLiNER2Extractor

LOAD_SECONDS = 0.5


class _Model:
    def encode(self, texts, **_):
        return _Vectors()

    def extract_entities(self, *_, **__):
        return {"entities": {}}


class _Vectors:
    def tolist(self):
        return [0.0]


def _slow_load(adapter, attr):
    def load():
        time.sleep(LOAD_SECONDS)  # stands in for reading weights from disk
        setattr(adapter, attr, _Model())

    return load


def _sentence_transformer():
    gen = SentenceTransformerGenerator(device="cpu")
    gen._ensure_model_loaded = _slow_load(gen, "_model")
    return gen.generate_text_embedding("query")


def _chemberta():
    gen = ChemBertaEmbeddingGenerator(device="cpu")
    gen._encode_batch = lambda texts: (time.sleep(LOAD_SECONDS), [[0.0]])[1]
    return gen.generate_text_embedding("C")


def _gliner2():
    ext = GLiNER2Extractor()
    ext._ensure_model = _slow_load(ext, "_model")
    return ext.extract("text", ["name::str::desc"])


@pytest.mark.parametrize("call", [_sentence_transformer, _chemberta, _gliner2])
async def test_load_does_not_block_the_event_loop(call):
    ticks = 0

    async def ticker():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    task = asyncio.create_task(ticker())
    await call()
    task.cancel()
    # Blocked, the ticker gets ~0 ticks during the load; free, it gets ~50.
    assert ticks > 10
