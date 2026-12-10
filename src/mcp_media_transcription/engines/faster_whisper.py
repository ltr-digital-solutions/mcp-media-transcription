"""faster-whisper (CTranslate2) ASR engine. Heavy imports are lazy."""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING

from ..errors import ModelUnavailable, TranscriptionFailed
from ..models import Segment, Word
from ..sources.base import CancelToken
from .base import WindowResult

if TYPE_CHECKING:
    import numpy as np

    from ..config import Settings

log = logging.getLogger(__name__)

_CUDA_LIB = "cublas64_12.dll" if os.name == "nt" else "libcublas.so.12"
_CUDA_LIB_ERRORS = ("cublas", "cudnn", "cudart", "cuda", "cublaslt")


def _cpu_threads() -> int:
    """CTranslate2's default (4) beat all physical cores in the local
    benchmark: `small` int8 on 120 s of speech took 20.8 s with the default
    vs 23.4 s pinned to 16 physical cores — more threads lose to contention
    on this class of CPU. Keep 0 (= CT2 default)."""
    return 0


def _cublas_loadable() -> bool:
    import ctypes

    try:
        ctypes.CDLL(_CUDA_LIB)
        return True
    except OSError:
        return False


def _is_cuda_lib_error(exc: BaseException) -> bool:
    s = str(exc).lower()
    return any(k in s for k in _CUDA_LIB_ERRORS)


class FasterWhisperEngine:
    name = "faster-whisper"

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings
        self._model = None
        self._key: tuple[str, str, str | None] | None = None
        self.device = "cpu"
        self.compute_type: str | None = None

    def _settings_or_default(self) -> Settings:
        if self._settings is None:
            from ..config import load_settings

            self._settings = load_settings()
        return self._settings

    def _prepare_cuda(self) -> bool:
        """Ensure the pip-installed CUDA runtime is loadable."""
        from ..components import cuda_runtime_dir, ensure_cuda_runtime, preload_cuda_libraries

        settings = self._settings_or_default()
        if cuda_runtime_dir(settings).is_dir():
            preload_cuda_libraries(settings)
        if _cublas_loadable():
            return True
        if settings.gpu != "off" and ensure_cuda_runtime(settings):
            preload_cuda_libraries(settings)
        return _cublas_loadable()

    def _open(self, model: str, device: str, compute_type: str | None) -> None:
        from faster_whisper import WhisperModel

        settings = self._settings_or_default()
        self._model = WhisperModel(
            model,
            device=device,
            compute_type=compute_type or "int8",
            cpu_threads=_cpu_threads(),
            download_root=str(settings.models_dir) if settings.models_dir else None,
        )
        self.device, self.compute_type = device, compute_type or "int8"

    def load(self, model: str, device: str, compute_type: str | None) -> None:
        try:
            import faster_whisper  # noqa: F401
        except ImportError as exc:
            raise ModelUnavailable(
                "faster-whisper is not installed",
                hint="The engine extra is installed on first use; retry the operation",
            ) from exc

        if device == "cuda" and not self._prepare_cuda():
            log.warning("CUDA libraries not loadable; using CPU")
            device, compute_type = "cpu", "int8"
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        try:
            self._open(model, device, compute_type)
        except Exception as exc:
            if device != "cuda":
                raise ModelUnavailable(f"Could not load model {model}: {exc}") from exc
            log.warning("CUDA model load failed (%s); retrying on CPU", exc)
            self._open(model, "cpu", "int8")
        self._key = (model, device, compute_type)

    def _cpu_reload(self) -> None:
        """Reload on CPU int8 after a CUDA runtime failure (keeps download_root)."""
        assert self._key is not None
        self._open(self._key[0], "cpu", "int8")
        self._key = (self._key[0], "cpu", "int8")

    def unload(self) -> None:
        self._model = None
        self._key = None

    def transcribe_window(
        self,
        audio: np.ndarray,
        *,
        offset: float,
        language: str | None,
        initial_prompt: str | None,
        word_timestamps: bool,
        cancel: CancelToken,
    ) -> WindowResult:
        if self._model is None:
            raise TranscriptionFailed("Engine not loaded")
        cancel.throw_if_cancelled()
        kwargs = dict(
            offset=offset,
            language=language,
            initial_prompt=initial_prompt,
            word_timestamps=word_timestamps,
            cancel=cancel,
        )
        try:
            try:
                return self._transcribe(audio, **kwargs)
            except Exception as exc:
                from ..errors import Cancelled

                if isinstance(exc, Cancelled):
                    raise
                if self.device == "cuda" and _is_cuda_lib_error(exc):
                    log.warning("CUDA transcription failed (%s); falling back to CPU", exc)
                    self._cpu_reload()
                    return self._transcribe(audio, **kwargs)
                raise
        except Cancelled:
            raise
        except Exception as exc:
            raise TranscriptionFailed(f"faster-whisper failed: {exc}") from exc

    def _transcribe(
        self,
        audio: np.ndarray,
        *,
        offset: float,
        language: str | None,
        initial_prompt: str | None,
        word_timestamps: bool,
        cancel: CancelToken,
    ) -> WindowResult:
        assert self._model is not None
        segments_iter, info = self._model.transcribe(
            audio,
            language=language,
            vad_filter=True,
            word_timestamps=word_timestamps,
            initial_prompt=initial_prompt,
            condition_on_previous_text=True,
            beam_size=5,
        )
        segments: list[Segment] = []
        for s in segments_iter:
            cancel.throw_if_cancelled()
            words = (
                [
                    Word(
                        start=w.start + offset,
                        end=w.end + offset,
                        word=w.word,
                        probability=w.probability,
                    )
                    for w in (s.words or [])
                ]
                if s.words
                else None
            )
            segments.append(
                Segment(
                    start=s.start + offset,
                    end=s.end + offset,
                    text=s.text.strip(),
                    words=words,
                    avg_logprob=getattr(s, "avg_logprob", None),
                )
            )
        return WindowResult(
            segments=segments,
            language=getattr(info, "language", None),
            language_probability=getattr(info, "language_probability", None),
        )
