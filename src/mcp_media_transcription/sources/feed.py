"""RSS/Atom podcast feeds and Apple Podcasts lookup."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from urllib.parse import urlparse

import feedparser

from ..config import Settings
from ..errors import DownloadFailed, UnsupportedSource
from ..models import CaptionTrack, MediaEntry, MediaInfo, Segment, SourceKind
from ..security import validate_url
from .base import CancelToken, ProgressFn
from .direct import DirectSource

MAX_FEED_BYTES = 10 * 1024 * 1024

_APPLE_ID_RE = re.compile(r"/id(\d+)")


def apple_feed_url(url: str) -> str | None:
    """Resolve podcasts.apple.com/.../idNNN to the underlying RSS feed URL."""
    m = _APPLE_ID_RE.search(urlparse(url).path)
    if not m:
        return None
    import httpx as hx

    try:
        r = hx.get(
            f"https://itunes.apple.com/lookup?id={m.group(1)}&entity=podcast",
            timeout=15,
        )
        r.raise_for_status()
    except hx.HTTPError as exc:
        raise DownloadFailed(f"Apple Podcasts lookup failed: {exc}") from exc
    results = r.json().get("results") or []
    for item in results:
        if item.get("feedUrl"):
            return str(item["feedUrl"])
    return None


def looks_like_feed(content: bytes) -> bool:
    head = content[:4096].lstrip()
    if head.startswith(b"<?xml") or head.startswith(b"<rss") or head.startswith(b"<feed"):
        return b"<rss" in head or b"<feed" in head or b"rdf" in head
    return False


class FeedSource:
    kind: SourceKind = "feed"

    def __init__(self, url: str, settings: Settings) -> None:
        self.url = url
        self.settings = settings
        self._parsed: feedparser.FeedParserDict | None = None

    def _feed(self) -> feedparser.FeedParserDict:
        if self._parsed is None:
            validate_url(self.url, self.settings)
            from .http import stream_get

            with stream_get(self.url, self.settings, timeout=30) as (resp, _final):
                if resp.status_code != 200:
                    raise DownloadFailed(f"HTTP {resp.status_code} for feed {self.url}")
                content = b""
                for chunk in resp.iter_bytes(1 << 16):
                    content += chunk
                    if len(content) > MAX_FEED_BYTES:
                        raise DownloadFailed("Feed is too large")
            self._parsed = feedparser.parse(content)
            if self._parsed.bozo and not self._parsed.entries:
                raise UnsupportedSource(f"Not a valid feed: {self.url}")
        return self._parsed

    def canonical_id(self) -> str:
        f = self._feed()
        link = f.feed.get("link") or self.url
        return "feed:" + hashlib.sha256(str(link).encode()).hexdigest()[:16]

    def is_collection(self) -> bool:
        return True

    def _episode_entries(self) -> list[MediaEntry]:
        f = self._feed()
        out: list[MediaEntry] = []
        for i, e in enumerate(f.entries):
            audio_url = None
            for enc in e.get("enclosures") or []:
                href = enc.get("href") or enc.get("url")
                if href and str(enc.get("type", "")).startswith(("audio/", "video/")):
                    audio_url = href
                    break
            if not audio_url:
                for link in e.get("links") or []:
                    if link.get("type", "").startswith(("audio/", "video/")):
                        audio_url = link.get("href")
                        break
            if not audio_url:
                continue
            out.append(
                MediaEntry(
                    index=i,
                    title=e.get("title") or audio_url,
                    url=audio_url,
                    duration_seconds=_itunes_duration(e.get("itunes_duration")),
                    published=e.get("published") or e.get("updated"),
                )
            )
        return out

    def entries(self, limit: int, start: int = 0) -> list[MediaEntry]:
        eps = self._episode_entries()
        return eps[start : start + limit]

    def info(self, entries_limit: int = 50) -> MediaInfo:
        f = self._feed()
        entries = self._episode_entries()[:entries_limit]
        return MediaInfo(
            source_kind="feed",
            source_id=self.canonical_id(),
            url=self.url,
            title=f.feed.get("title") or self.url,
            description=(f.feed.get("subtitle") or f.feed.get("description") or "")[:2000] or None,
            uploader=f.feed.get("author"),
            language=f.feed.get("language"),
            is_collection=True,
            entries=entries,
            entry_count=len(self._episode_entries()),
        )

    def caption_tracks(self) -> list[CaptionTrack]:
        return []

    def fetch_captions(self, track: CaptionTrack) -> list[Segment]:
        return []

    def fetch_audio(self, dest_dir: Path, progress: ProgressFn, cancel: CancelToken) -> Path:
        # The feed itself is a collection; episodes are fetched as DirectSource.
        raise UnsupportedSource("A feed is a collection; transcribe an episode URL")

    def episode_source(self, entry: MediaEntry) -> DirectSource:
        return DirectSource(entry.url, self.settings, title=entry.title)


def _itunes_duration(v: object) -> float | None:
    if v is None:
        return None
    s = str(v)
    try:
        return float(s)
    except ValueError:
        pass
    parts = s.split(":")
    try:
        total = 0.0
        for p in parts:
            total = total * 60 + float(p)
        return total
    except ValueError:
        return None
