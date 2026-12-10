"""Source protocol and shared types."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from ..models import CaptionTrack, MediaEntry, MediaInfo, Segment, SourceKind

if TYPE_CHECKING:
    from ..config import Settings

ProgressFn = Callable[[float, float | None], None]  # (downloaded_bytes, total_bytes|None)


class CancelToken:
    """Cooperative cancellation checked between units of work."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def throw_if_cancelled(self) -> None:
        from ..errors import Cancelled

        if self.is_cancelled():
            raise Cancelled("Job cancelled")


class Source(Protocol):
    kind: SourceKind
    settings: Settings

    def info(self, entries_limit: int = 50) -> MediaInfo: ...

    def is_collection(self) -> bool: ...

    def entries(self, limit: int, start: int = 0) -> list[MediaEntry]: ...

    def caption_tracks(self) -> list[CaptionTrack]: ...

    def fetch_captions(self, track: CaptionTrack) -> list[Segment]: ...

    def fetch_audio(self, dest_dir: Path, progress: ProgressFn, cancel: CancelToken) -> Path: ...

    def canonical_id(self) -> str: ...
