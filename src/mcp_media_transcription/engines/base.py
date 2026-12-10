"""ASR engine protocol."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from ..models import Segment
from ..sources.base import CancelToken

if TYPE_CHECKING:
    import numpy as np


@dataclass
class WindowResult:
    """Segments with absolute (audio-file) timestamps."""

    segments: list[Segment] = field(default_factory=list)
    language: str | None = None
    language_probability: float | None = None


class AsrEngine(Protocol):
    name: str

    def load(self, model: str, device: str, compute_type: str | None) -> None: ...

    def unload(self) -> None: ...

    def transcribe_window(
        self,
        audio: np.ndarray,
        *,
        offset: float,
        language: str | None,
        initial_prompt: str | None,
        word_timestamps: bool,
        cancel: CancelToken,
    ) -> WindowResult: ...
