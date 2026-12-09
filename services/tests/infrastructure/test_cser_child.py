"""CSER models live in a child process that exits when idle, freeing the GPU."""

from __future__ import annotations

import os
import time

import pytest

from infrastructure.cser.cser_child import ChildPipeline


class _Fake:
    """Stands in for ChemPipeline inside the child."""

    def pid(self):
        return os.getpid()

    def slow(self):
        time.sleep(30)

    def boom(self):
        raise ValueError("bad page")


def test_calls_run_in_one_warm_child_until_it_goes_idle():
    pipe = ChildPipeline(idle_s=1, factory=_Fake)
    try:
        first = pipe.pid()
        assert first != os.getpid()
        assert pipe.pid() == first  # still warm: same process, models stay loaded
        gen = pipe.generation

        time.sleep(2.5)  # idle past the limit: the child exits
        assert not pipe.alive

        assert pipe.pid() != first  # next call starts a fresh child
        assert pipe.generation == gen + 1
    finally:
        pipe.close()


def test_a_hung_call_is_killed_and_the_next_call_recovers():
    pipe = ChildPipeline(idle_s=60, timeout_s=1, factory=_Fake)
    try:
        with pytest.raises(TimeoutError):
            pipe.slow()
        assert not pipe.alive
        assert pipe.pid() != os.getpid()
    finally:
        pipe.close()


def test_a_child_exception_reaches_the_caller():
    pipe = ChildPipeline(idle_s=60, factory=_Fake)
    try:
        with pytest.raises(ValueError, match="bad page"):
            pipe.boom()
    finally:
        pipe.close()


class _Env:
    def cuda(self):
        return os.environ.get("CUDA_VISIBLE_DEVICES")


def test_only_the_child_is_shown_the_gpu(monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")  # the worker runs with the GPU hidden
    pipe = ChildPipeline(idle_s=60, factory=_Env, cuda_visible_devices="0")
    try:
        assert pipe.cuda() == "0"
        assert os.environ["CUDA_VISIBLE_DEVICES"] == ""
    finally:
        pipe.close()
