"""Run structflo-cser in a child process that exits when idle.

Loaded, the CSER models (D-FINE, DECIMER on TensorFlow, EasyOCR) hold ~10 GB of
GPU memory, and TensorFlow gives GPU memory back only when its process exits.
So they live in a spawned child: loaded on the first call, kept warm while a
deck is processed, and the child exits after ``idle_s`` without a call.
"""

from __future__ import annotations

import multiprocessing
import os
import threading
import time
from collections.abc import Callable
from typing import Any

import structlog

logger = structlog.get_logger()

_pipeline: Any = None  # the loaded pipeline, inside the child only


def _new_chem_pipeline() -> Any:
    from structflo.cser.pipeline import ChemPipeline

    return ChemPipeline()


def _show_gpu(cuda_visible_devices: str | None) -> None:
    # The parent worker can run with the GPU hidden (CUDA_VISIBLE_DEVICES="") so
    # that nothing else in it holds GPU memory; only this child gets the card.
    if cuda_visible_devices is not None:
        os.environ["CUDA_VISIBLE_DEVICES"] = cuda_visible_devices


def _call(factory: Callable[[], Any], method: str, args: tuple) -> Any:
    global _pipeline  # noqa: PLW0603 — one pipeline per child process
    if _pipeline is None:
        _pipeline = factory()
    return getattr(_pipeline, method)(*args)


class ChildPipeline:
    """Any method call is run on the pipeline in the child, one at a time.

    ``generation`` counts child starts: a new child means the weights reload.
    """

    def __init__(
        self,
        idle_s: float = 300,
        timeout_s: float = 540,  # < the compound activity's 10-min start_to_close
        factory: Callable[[], Any] = _new_chem_pipeline,
        cuda_visible_devices: str | None = None,
    ) -> None:
        self._idle_s = idle_s
        self._timeout_s = timeout_s
        self._factory = factory
        self._cuda_visible_devices = cuda_visible_devices
        self._pool: Any = None
        self._timer: threading.Timer | None = None
        self._last_used = 0.0
        self._lock = threading.Lock()
        self.generation = 0

    @property
    def alive(self) -> bool:
        return self._pool is not None

    def __getattr__(self, method: str) -> Callable[..., Any]:
        if method.startswith("_"):
            raise AttributeError(method)
        return lambda *args: self._run(method, args)

    def _run(self, method: str, args: tuple) -> Any:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            if self._pool is None:
                # spawn, not fork: the Temporal worker runs Rust core threads.
                self._pool = multiprocessing.get_context("spawn").Pool(
                    1, initializer=_show_gpu, initargs=(self._cuda_visible_devices,)
                )
                self.generation += 1
                logger.info("cser_child_started", generation=self.generation)
            try:
                # ponytail: a child that segfaults or is OOM-killed is replaced
                # by the Pool silently and this call waits out timeout_s. Upgrade
                # to a Process + Pipe with exitcode checks if crashes show up.
                return self._pool.apply_async(_call, (self._factory, method, args)).get(
                    self._timeout_s
                )
            except multiprocessing.TimeoutError:
                self._stop()
                msg = f"cser child exceeded {self._timeout_s}s on {method} — killed"
                raise TimeoutError(msg) from None
            finally:
                if self._pool is not None:
                    self._last_used = time.monotonic()
                    self._timer = threading.Timer(self._idle_s, self._idle_exit)
                    self._timer.daemon = True
                    self._timer.start()

    def _idle_exit(self) -> None:
        with self._lock:
            # A call may have run while this timer waited for the lock.
            if self._pool is not None and time.monotonic() - self._last_used >= self._idle_s:
                logger.info("cser_child_idle_exit", idle_seconds=self._idle_s)
                self._stop()

    def close(self) -> None:
        with self._lock:
            self._stop()

    def _stop(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self._pool is not None:
            self._pool.terminate()
            self._pool.join()
            self._pool = None
