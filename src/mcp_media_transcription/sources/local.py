"""Local media file source."""

from __future__ import annotations

import hashlib
from pathlib import Path

from .. import media
from ..config import Settings
from ..errors import MediaDecodeError
from ..models import CaptionTrack, MediaEntry, MediaInfo, Segment, SourceKind
from .base import CancelToken, ProgressFn

CAPTION_EXTS = {".vtt", ".srt", ".json3", ".srv3"}


class LocalSource:
    kind: SourceKind = "local"

    def __init__(self, path: Path, settings: Settings) -> None:
        self.path = path
        self.settings = settings
        self._info: MediaInfo | None = None
        self._cid: str | None = None

    def canonical_id(self) -> str:
        """Content key: sha256 of size + first/last 4 MiB (once per instance)."""
        if self._cid is None:
            size = self.path.stat().st_size
            h = hashlib.sha256(str(size).encode())
            head = 4 << 20
            with self.path.open("rb") as fh:
                h.update(fh.read(head))
                if size > head:
                    fh.seek(max(head, size - head))
                    h.update(fh.read(head))
            self._cid = f"file:{h.hexdigest()[:16]}"
        return self._cid

    def is_collection(self) -> bool:
        return False

    def entries(self, limit: int, start: int = 0) -> list[MediaEntry]:
        return []

    def _probe(self) -> media.Probe:
        return media.probe(self.path)

    def info(self, entries_limit: int = 50) -> MediaInfo:
        if self._info is None:
            try:
                p = self._probe()
            except MediaDecodeError:
                raise
            self._info = MediaInfo(
                source_kind="local",
                source_id=self.canonical_id(),
                url=str(self.path),
                title=p.title or self.path.name,
                duration_seconds=p.duration,
                caption_tracks=self.caption_tracks(),
            )
        return self._info

    def caption_tracks(self) -> list[CaptionTrack]:
        tracks: list[CaptionTrack] = []
        siblings = [
            s for s in self.path.parent.iterdir() if s.is_file() and s.name.startswith(self.path.stem + ".")
        ]
        for sib in sorted(siblings):
            if sib.suffix.lower() in CAPTION_EXTS:
                # name like talk.en.vtt → language is the middle part
                parts = sib.name.split(".")
                lang = parts[-2] if len(parts) > 2 else "und"
                tracks.append(CaptionTrack(language=lang, kind="manual", ref=str(sib)))
        return tracks

    def fetch_captions(self, track: CaptionTrack) -> list[Segment]:
        from ..captions import parse_caption_file

        if not track.ref:
            return []
        p = Path(track.ref)
        return parse_caption_file(p.read_text(errors="replace"), p.suffix.lstrip("."))

    def fetch_audio(self, dest_dir: Path, progress: ProgressFn, cancel: CancelToken) -> Path:
        # The file is already local; the pipeline decodes it directly.
        return self.path
