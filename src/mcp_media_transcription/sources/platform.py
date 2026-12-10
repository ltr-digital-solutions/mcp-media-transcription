"""Generic yt-dlp source for other platforms (Vimeo, Twitch VODs, ...)."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Any

from ..captions import parse_caption_file
from ..config import Settings
from ..errors import NoCaptions
from ..models import CaptionTrack, Chapter, MediaEntry, MediaInfo, Segment, SourceKind
from . import ytdlp
from .base import CancelToken, ProgressFn

log = logging.getLogger(__name__)


class PlatformSource:
    kind: SourceKind = "platform"

    def __init__(self, url: str, settings: Settings) -> None:
        self.url = url
        self.settings = settings
        self._info: MediaInfo | None = None
        self._dump: dict[str, Any] | None = None

    def _json(self) -> dict[str, Any]:
        if self._dump is None:
            self._dump = ytdlp.dump_single(self.settings, self.url)
        return self._dump

    def canonical_id(self) -> str:
        try:
            d = self._json()
            if d.get("id") and d.get("extractor_key"):
                return f"{d['extractor_key'].lower()}:{d['id']}"
        except Exception:
            log.debug("canonical_id fell back to URL hash", exc_info=True)
        return "url:" + hashlib.sha256(self.url.encode()).hexdigest()[:16]

    def is_collection(self) -> bool:
        try:
            d = ytdlp.dump_collection(self.settings, self.url, 1)
            return bool(d.get("entries"))
        except Exception:
            return False

    def entries(self, limit: int, start: int = 0) -> list[MediaEntry]:
        data = ytdlp.dump_collection(self.settings, self.url, limit, start)
        return [
            MediaEntry(
                index=start + i,
                title=e.get("title") or "",
                url=e.get("url") or e.get("webpage_url") or "",
                duration_seconds=_f(e.get("duration")),
            )
            for i, e in enumerate(data.get("entries") or [])
            if e
        ]

    def info(self, entries_limit: int = 50) -> MediaInfo:
        if self._info is not None:
            return self._info
        d = self._json()
        is_coll = d.get("_type") == "playlist" or bool(d.get("entries"))
        entries = []
        if is_coll:
            d2 = ytdlp.dump_collection(self.settings, self.url, entries_limit)
            entries = [
                MediaEntry(
                    index=i,
                    title=e.get("title") or "",
                    url=e.get("url") or e.get("webpage_url") or "",
                    duration_seconds=_f(e.get("duration")),
                )
                for i, e in enumerate(d2.get("entries") or [])
                if e
            ]
        chapters = [
            Chapter(
                title=c.get("title") or "",
                start=_f(c.get("start_time")) or 0.0,
                end=_f(c.get("end_time")) or 0.0,
            )
            for c in (d.get("chapters") or [])
        ]
        self._info = MediaInfo(
            source_kind="platform",
            source_id=self.canonical_id(),
            url=d.get("webpage_url") or self.url,
            title=d.get("title") or "",
            description=(d.get("description") or "")[:2000] or None,
            duration_seconds=_f(d.get("duration")),
            uploader=d.get("uploader"),
            channel=d.get("channel"),
            upload_date=d.get("upload_date"),
            language=d.get("language"),
            license=d.get("license"),
            is_live=bool(d.get("is_live")),
            chapters=chapters,
            caption_tracks=self.caption_tracks() if not is_coll else [],
            is_collection=is_coll,
            entries=entries,
            entry_count=(d.get("playlist_count") or len(entries)) if is_coll else None,
        )
        return self._info

    def caption_tracks(self) -> list[CaptionTrack]:
        d = self._json()
        tracks: list[CaptionTrack] = []
        for lang, fmts in (d.get("subtitles") or {}).items():
            if isinstance(fmts, list) and fmts:
                tracks.append(CaptionTrack(language=lang, kind="manual", ref=lang))
        # same as YouTube: automatic_captions holds machine translations;
        # only the original is a faithful transcript.
        caps = d.get("automatic_captions") or {}
        info_lang = (d.get("language") or "").split("-")[0]
        origs = sorted(k for k, v in caps.items() if k.endswith("-orig") and isinstance(v, list) and v)
        if origs:
            for k in origs:
                tracks.append(CaptionTrack(language=k[: -len("-orig")], kind="auto", ref=k))
        elif info_lang and isinstance(caps.get(info_lang), list) and caps[info_lang]:
            tracks.append(CaptionTrack(language=info_lang, kind="auto", ref=info_lang))
        return tracks

    def fetch_captions(self, track: CaptionTrack) -> list[Segment]:
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            files = ytdlp.download_subtitles(self.settings, self.url, track.ref or track.language, Path(td))
            if not files:
                raise NoCaptions(f"No captions found for {self.url} ({track.ref})")
            for ext in ("json3", "vtt", "srt"):
                for f in files:
                    if f.suffix == f".{ext}":
                        return parse_caption_file(f.read_text(errors="replace"), ext)
            return parse_caption_file(files[0].read_text(errors="replace"), files[0].suffix.lstrip("."))

    def fetch_audio(self, dest_dir: Path, progress: ProgressFn, cancel: CancelToken) -> Path:
        return ytdlp.download_audio(self.settings, self.url, dest_dir, progress, cancel)


def _f(v: object) -> float | None:
    if not isinstance(v, (int, float, str)):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None
