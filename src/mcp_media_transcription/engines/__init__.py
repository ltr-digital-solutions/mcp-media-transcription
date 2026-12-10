"""Engine registry: name -> factory. Models cached per (engine, model, device,
compute_type) in-process and unloaded after 10 min idle."""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from .base import AsrEngine, WindowResult

if TYPE_CHECKING:
    from ..config import Settings

log = logging.getLogger(__name__)

_registry: dict[str, Callable[..., AsrEngine]] = {}

IDLE_UNLOAD_S = 600


def register_engine(name: str, factory: Callable[..., AsrEngine]) -> None:
    _registry[name] = factory


def available_engines() -> list[str]:
    if not _registry:
        _register_builtin()
    return sorted(_registry)


def get_engine(name: str, settings: Settings | None = None) -> AsrEngine:
    if not _registry:
        _register_builtin()
    if name not in _registry:
        from ..errors import InvalidInput

        raise InvalidInput(f"Unknown ASR engine: {name}", hint=f"Available: {', '.join(sorted(_registry))}")
    return _registry[name](settings)


def _register_builtin() -> None:
    from .faster_whisper import FasterWhisperEngine
    from .mlx_whisper import MlxWhisperEngine

    _registry.setdefault("faster-whisper", FasterWhisperEngine)
    _registry.setdefault("mlx-whisper", MlxWhisperEngine)


# -- model instance cache ---------------------------------------------------


class _Cached:
    def __init__(self, engine: AsrEngine) -> None:
        self.engine = engine
        self.last_used = time.monotonic()
        self.lock = threading.Lock()
        self.in_use = 0


_cache: dict[tuple[str, str, str, str | None], _Cached] = {}
_cache_lock = threading.Lock()


def acquire_engine(
    name: str,
    model: str,
    device: str,
    compute_type: str | None,
    settings: Settings | None = None,
) -> AsrEngine:
    """Get a loaded engine, creating and loading it if needed."""
    key = (name, model, device, compute_type)
    with _cache_lock:
        _evict_idle_locked()
        if key not in _cache:
            eng = get_engine(name, settings)
            eng.load(model, device, compute_type)
            _cache[key] = _Cached(eng)
        entry = _cache[key]
        entry.last_used = time.monotonic()
        entry.in_use += 1
        return entry.engine


def release_engine(name: str, model: str, device: str, compute_type: str | None) -> None:
    key = (name, model, device, compute_type)
    with _cache_lock:
        if key in _cache:
            _cache[key].in_use = max(0, _cache[key].in_use - 1)
            _cache[key].last_used = time.monotonic()


def _evict_idle_locked() -> None:
    now = time.monotonic()
    for key in [k for k, v in _cache.items() if v.in_use == 0 and now - v.last_used > IDLE_UNLOAD_S]:
        entry = _cache.pop(key)
        try:
            entry.engine.unload()
        except Exception:
            log.exception("failed to unload engine %s", key)


def evict_idle() -> None:
    """Unload models idle for >IDLE_UNLOAD_S. Engines currently acquired by a
    job are never evicted — last_used is only refreshed on acquire/release, so
    a long-running transcription must not lose its model mid-job."""
    with _cache_lock:
        _evict_idle_locked()


def unload_all() -> None:
    with _cache_lock:
        for entry in _cache.values():
            with contextlib.suppress(Exception):
                entry.engine.unload()
        _cache.clear()


__all__ = [
    "AsrEngine",
    "WindowResult",
    "acquire_engine",
    "available_engines",
    "evict_idle",
    "get_engine",
    "register_engine",
    "release_engine",
    "unload_all",
]
