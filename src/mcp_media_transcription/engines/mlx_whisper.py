"""mlx-whisper ASR engine (Apple Silicon only). Heavy imports are lazy."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from ..errors import ModelUnavailable, TranscriptionFailed
from ..models import Segment, Word
from ..sources.base import CancelToken
from .base import WindowResult

if TYPE_CHECKING:
    import numpy as np

log = logging.getLogger(__name__)


MLX_MODEL_REPOS = {
    "tiny": "mlx-community/whisper-tiny",
    "base": "mlx-community/whisper-base-mlx",
    "small": "mlx-community/whisper-small-mlx",
    "medium": "mlx-community/whisper-medium-mlx",
    "large-v3": "mlx-community/whisper-large-v3-mlx",
    "large-v3-turbo": "mlx-community/whisper-large-v3-turbo",
    "turbo": "mlx-community/whisper-large-v3-turbo",
}


class MlxWhisperEngine:
    name = "mlx-whisper"

    def __init__(self, settings: Any = None) -> None:
        self._settings = settings
        self._repo: str | None = None

    def load(self, model: str, device: str, compute_type: str | None) -> None:
        try:
            import mlx_whisper  # noqa: F401
        except ImportError as exc:
            raise ModelUnavailable(
                "mlx-whisper is only available on Apple Silicon",
                hint="Use engine=faster-whisper on this machine",
            ) from exc
        # accept faster-whisper style names and full HF repos alike
        self._repo = MLX_MODEL_REPOS.get(model, model)  # loads lazily per transcribe call

    def unload(self) -> None:
        self._repo = None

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
        if not self._repo:
            raise TranscriptionFailed("Engine not loaded")
        import mlx_whisper

        cancel.throw_if_cancelled()
        try:
            result = mlx_whisper.transcribe(
                audio,
                path_or_hf_repo=self._repo,
                language=language,
                word_timestamps=word_timestamps,
                initial_prompt=initial_prompt,
            )
        except Exception as exc:
            raise TranscriptionFailed(f"mlx-whisper failed: {exc}") from exc
        cancel.throw_if_cancelled()
        segments: list[Segment] = []
        for s in result.get("segments", []):
            words = [
                Word(
                    start=w["start"] + offset,
                    end=w["end"] + offset,
                    word=w["word"],
                    probability=w.get("probability"),
                )
                for w in s.get("words") or []
            ] or None
            segments.append(
                Segment(
                    start=s["start"] + offset,
                    end=s["end"] + offset,
                    text=s["text"].strip(),
                    words=words,
                    avg_logprob=s.get("avg_logprob"),
                )
            )
        return WindowResult(segments=segments, language=result.get("language"))
