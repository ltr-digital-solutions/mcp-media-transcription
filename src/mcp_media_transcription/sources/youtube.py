"""YouTube source: IDs, youtube-transcript-api captions, yt-dlp fallback."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from ..captions import parse_caption_file
from ..config import Settings
from ..errors import DownloadFailed, MediaError, NoCaptions
from ..models import CaptionTrack, Chapter, MediaEntry, MediaInfo, Segment, SourceKind
from . import ytdlp
from .base import CancelToken, ProgressFn

log = logging.getLogger(__name__)

_YT_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def is_youtube_host(host: str) -> bool:
    return host.lower() in _YT_HOSTS


def video_id_from_url(url: str) -> str | None:
    from urllib.parse import parse_qs, urlparse

    p = urlparse(url)
    host = p.hostname or ""
    if host in ("youtu.be", "www.youtu.be"):
        vid = p.path.strip("/").split("/")[0]
        return vid if _ID_RE.match(vid) else None
    if is_youtube_host(host):
        qs = parse_qs(p.query)
        if "v" in qs and _ID_RE.match(qs["v"][0]):
            return qs["v"][0]
        m = re.match(r"^/(shorts|live|embed|v)/([A-Za-z0-9_-]{11})", p.path)
        if m:
            return m.group(2)
    return None


def collection_url(url: str) -> str:
    """Channel pages without a tab list the tabs, not the videos."""
    from urllib.parse import urlparse

    p = urlparse(url)
    path = p.path.rstrip("/")
    if re.search(r"/(@[^/]+|channel/[^/]+|c/[^/]+|user/[^/]+)$", path):
        return url.rstrip("/") + "/videos"
    return url


def is_collection_url(url: str) -> bool:
    from urllib.parse import parse_qs, urlparse

    p = urlparse(url)
    qs = parse_qs(p.query)
    if "list" in qs:
        return True
    path = p.path.rstrip("/")
    return bool(
        re.search(
            r"/(playlist|channel/[^/]+|c/[^/]+|user/[^/]+|@[^/]+)"
            r"(/videos|/uploads|/streams)?$",
            path,
        )
    )


class YouTubeSource:
    kind: SourceKind = "youtube"

    def __init__(self, url: str, settings: Settings) -> None:
        self.url = url
        self.settings = settings
        self._info: MediaInfo | None = None
        self._dump: dict[str, Any] | None = None
        self._video_id = video_id_from_url(url)

    def _json(self) -> dict[str, Any]:
        if self._dump is None:
            self._dump = ytdlp.dump_single(self.settings, self.url)
        return self._dump

    def canonical_id(self) -> str:
        if self._video_id:
            return f"youtube:{self._video_id}"
        d = self._json()
        vid = d.get("id") or self._video_id or self.url
        return f"youtube:{vid}"

    def is_collection(self) -> bool:
        return is_collection_url(self.url) and self._video_id is None

    def entries(self, limit: int, start: int = 0) -> list[MediaEntry]:
        data = ytdlp.dump_collection(self.settings, collection_url(self.url), limit, start)
        out = []
        for i, e in enumerate(data.get("entries") or []):
            if not e:
                continue
            url = e.get("url") or e.get("webpage_url") or ""
            if url and not url.startswith("http"):
                url = f"https://www.youtube.com/watch?v={url}"
            out.append(
                MediaEntry(
                    index=start + i,
                    title=e.get("title") or "",
                    url=url,
                    duration_seconds=_f(e.get("duration")),
                    published=e.get("upload_date"),
                )
            )
        return out

    def info(self, entries_limit: int = 50) -> MediaInfo:
        if self._info is not None:
            return self._info
        if self.is_collection():
            d = ytdlp.dump_collection(self.settings, collection_url(self.url), entries_limit)
            self._dump = d
            entries = [
                MediaEntry(
                    index=i,
                    title=e.get("title") or "",
                    url=e.get("url") or e.get("webpage_url") or "",
                    duration_seconds=_f(e.get("duration")),
                )
                for i, e in enumerate(d.get("entries") or [])
                if e
            ]
            for e in entries:
                if e.url and not e.url.startswith("http"):
                    e.url = f"https://www.youtube.com/watch?v={e.url}"
            self._info = MediaInfo(
                source_kind="youtube",
                source_id=f"youtube:{d.get('id') or self.url}",
                url=self.url,
                title=d.get("title") or "",
                description=_clip(d.get("description")),
                uploader=d.get("uploader"),
                channel=d.get("channel"),
                is_collection=True,
                entries=entries,
                entry_count=d.get("playlist_count") or len(entries),
            )
            return self._info
        try:
            d = self._json()
        except DownloadFailed:
            if not self._video_id:
                raise
            # yt-dlp is blocked (e.g. bot check); oEmbed gives title/author
            # and the transcript API still supplies caption tracks.
            self._info = self._oembed_info()
            return self._info
        chapters = [
            Chapter(
                title=c.get("title") or "",
                start=_f(c.get("start_time")) or 0.0,
                end=_f(c.get("end_time")) or 0.0,
            )
            for c in (d.get("chapters") or [])
        ]
        self._info = MediaInfo(
            source_kind="youtube",
            source_id=self.canonical_id(),
            url=d.get("webpage_url") or self.url,
            title=d.get("title") or "",
            description=_clip(d.get("description")),
            duration_seconds=_f(d.get("duration")),
            uploader=d.get("uploader"),
            channel=d.get("channel"),
            upload_date=d.get("upload_date"),
            language=d.get("language"),
            license=d.get("license"),
            is_live=bool(d.get("is_live")),
            chapters=chapters,
            caption_tracks=self.caption_tracks(),
        )
        return self._info

    def _oembed_info(self) -> MediaInfo:
        import httpx

        try:
            r = httpx.get(
                "https://www.youtube.com/oembed",
                params={"url": self.url, "format": "json"},
                timeout=15,
            )
            r.raise_for_status()
            data = r.json()
        except Exception:
            data = {}
        return MediaInfo(
            source_kind="youtube",
            source_id=f"youtube:{self._video_id}",
            url=self.url,
            title=data.get("title") or "",
            uploader=data.get("author_name"),
            caption_tracks=self.caption_tracks(),
        )

    # -- captions ---------------------------------------------------------

    def caption_tracks(self) -> list[CaptionTrack]:
        """Tracks from youtube-transcript-api (manual + generated)."""
        if not self._video_id:
            return self._ytdlp_tracks()
        try:
            from youtube_transcript_api import YouTubeTranscriptApi

            api = YouTubeTranscriptApi()
            tl = api.list(self._video_id)
            tracks = [
                CaptionTrack(
                    language=t.language_code,
                    name=t.language,
                    kind="auto" if t.is_generated else "manual",
                    ref=t.language_code,
                )
                for t in tl
            ]
            if tracks:
                return tracks
        except MediaError:
            raise
        except Exception as exc:
            log.info("youtube-transcript-api failed for %s: %s", self._video_id, exc)
        return self._ytdlp_tracks()

    def _ytdlp_tracks(self) -> list[CaptionTrack]:
        d = self._json()
        tracks: list[CaptionTrack] = []
        for lang, fmts in (d.get("subtitles") or {}).items():
            if isinstance(fmts, list) and fmts:
                tracks.append(CaptionTrack(language=lang, kind="manual", ref=lang))
        # automatic_captions holds ~100 machine translations; only the
        # original (`<lang>-orig`, or the declared language) is the transcript.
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
        """Fetch a caption track via the transcript API, falling back to
        yt-dlp subtitle download."""
        if self._video_id:
            segs = self._api_captions(track)
            if segs is not None:
                return segs
        return self._ytdlp_captions(track)

    def _api_captions(self, track: CaptionTrack) -> list[Segment] | None:
        try:
            from youtube_transcript_api import YouTubeTranscriptApi

            api = YouTubeTranscriptApi()
            tl = api.list(self._video_id or "")
            want_auto = track.kind == "auto"
            candidates = [t for t in tl if t.is_generated == want_auto]
            chosen = next(
                (t for t in candidates if t.language_code in (track.ref, track.language)),
                None,
            ) or next(
                (t for t in candidates if t.language_code.split("-")[0] == track.language.split("-")[0]),
                None,
            )
            if chosen is None:
                return None
            fetched = chosen.fetch()
            return [Segment(start=s.start, end=s.start + s.duration, text=s.text) for s in fetched.snippets]
        except Exception as exc:
            log.info("youtube-transcript-api fetch failed for %s/%s: %s", self._video_id, track.ref, exc)
            return None

    def _ytdlp_captions(self, track: CaptionTrack) -> list[Segment]:
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            files = ytdlp.download_subtitles(self.settings, self.url, track.ref or track.language, Path(td))
            if not files:
                raise NoCaptions(f"No captions found for {self.url} ({track.ref})")
            # prefer json3 (correct YouTube auto-caption segmentation), then vtt, srt
            for ext in ("json3", "vtt", "srt"):
                for f in files:
                    if f.suffix == f".{ext}":
                        return parse_caption_file(f.read_text(errors="replace"), ext)
            return parse_caption_file(files[0].read_text(errors="replace"), files[0].suffix.lstrip("."))

    # -- audio --------------------------------------------------------------

    def fetch_audio(self, dest_dir: Path, progress: ProgressFn, cancel: CancelToken) -> Path:
        return ytdlp.download_audio(self.settings, self.url, dest_dir, progress, cancel)


def _f(v: object) -> float | None:
    if not isinstance(v, (int, float, str)):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _clip(text: str | None) -> str | None:
    if not text:
        return None
    return text[:2000]
