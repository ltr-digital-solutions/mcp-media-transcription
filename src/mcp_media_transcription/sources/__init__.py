"""resolve(input) -> Source: classify a user-supplied path or URL."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlparse

from ..config import Settings
from ..errors import InvalidInput
from ..security import validate_url
from .base import CancelToken, ProgressFn, Source
from .direct import DirectSource
from .feed import FeedSource, apple_feed_url, looks_like_feed
from .local import LocalSource
from .platform import PlatformSource
from .youtube import YouTubeSource, is_youtube_host

__all__ = [
    "CancelToken",
    "DirectSource",
    "FeedSource",
    "LocalSource",
    "PlatformSource",
    "ProgressFn",
    "Source",
    "YouTubeSource",
    "resolve",
]

SNIFF_BYTES = 64 * 1024


def resolve(text: str, settings: Settings) -> Source:
    """Classify `text` into a concrete Source. See architecture.md table."""
    text = text.strip()
    if not text:
        raise InvalidInput("Empty source")

    # local path / file://
    if text.startswith("file://"):
        from urllib.request import url2pathname

        p = Path(url2pathname(urlparse(text).path))
        return LocalSource(_checked_path(p, text, settings), settings)
    if "://" in text:
        scheme = text.split("://", 1)[0]
        if scheme.lower() not in ("http", "https") and not text.startswith("file://"):
            raise InvalidInput(f"Unsupported URL scheme: {scheme}")
    expanded = Path(text).expanduser()
    if _looks_like_path(text) and expanded.exists():
        return LocalSource(_checked_path(expanded, text, settings), settings)

    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https"):
        if _looks_like_path(text):
            # doesn't exist: still try as a local file for a good error
            from ..security import resolve_allowed_path

            resolve_allowed_path(text, settings)
        raise InvalidInput(f"Not a URL or existing local path: {text}")

    url = validate_url(text, settings)
    host = (parsed.hostname or "").lower()

    if is_youtube_host(host):
        return YouTubeSource(url, settings)
    if host.endswith("podcasts.apple.com") or host == "podcasts.apple.com":
        feed_url = apple_feed_url(url)
        if feed_url:
            return FeedSource(feed_url, settings)
        return PlatformSource(url, settings)

    # sniff the response to distinguish feed / direct media / platform page
    kind, final_url, feed_bytes = _sniff(url, settings)
    if kind == "feed":
        src = FeedSource(final_url, settings)
        if feed_bytes:
            import feedparser

            src._parsed = feedparser.parse(feed_bytes)
        return src
    if kind == "direct":
        return DirectSource(final_url, settings)
    return PlatformSource(url, settings)


def _looks_like_path(text: str) -> bool:
    if text.startswith(("~/", "~\\", ".", "/")):
        return True
    if os.name == "nt" and len(text) > 2 and text[1] == ":" and text[2] in ("\\", "/"):
        return True
    return bool(os.sep in text or (os.altsep and os.altsep in text))


def _checked_path(p: Path, raw: str, settings: Settings) -> Path:
    from ..security import resolve_allowed_path

    return resolve_allowed_path(str(p), settings)


def _sniff(url: str, settings: Settings) -> tuple[str, str, bytes | None]:
    """Small GET to classify an unknown URL.

    Returns ("feed" | "direct" | "platform", final_url, feed_bytes).
    """
    from .http import stream_get

    try:
        with stream_get(url, settings, timeout=15) as (resp, final):
            if resp.status_code != 200:
                return "platform", url, None
            ctype = resp.headers.get("content-type", "").lower()
            content = b""
            for chunk in resp.iter_bytes(SNIFF_BYTES):
                content += chunk
                if len(content) >= SNIFF_BYTES:
                    break
            url = final
    except Exception:  # network errors and blocked hosts both mean "platform"
        return "platform", url, None
        return "platform", url, None

    if ctype.startswith(("audio/", "video/")) or ctype.split(";")[0].strip() in (
        "application/ogg",
        "application/x-mpegurl",
        "application/vnd.apple.mpegurl",
    ):
        return "direct", url, None
    if ("xml" in ctype or "rss" in ctype or "atom" in ctype) and looks_like_feed(content):
        return "feed", url, content
    if content and looks_like_feed(content):
        return "feed", url, content
    return "platform", url, None


def source_for_entry(url: str, settings: Settings, parent_kind: str | None = None) -> Source:
    """Resolve a collection entry URL to a concrete source."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if is_youtube_host(host):
        return YouTubeSource(url, settings)
    if parsed.scheme in ("http", "https") and parent_kind == "feed":
        return DirectSource(url, settings)
    if parsed.scheme in ("http", "https"):
        return PlatformSource(url, settings)
    return resolve(url, settings)
