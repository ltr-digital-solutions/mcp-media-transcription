"""Shared streaming GET with validated redirects (used by sniff, feed, direct)."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from urllib.parse import urlparse

import httpx

from ..config import Settings
from ..errors import DownloadFailed
from ..security import check_private_network

REDIRECT_CODES = (301, 302, 303, 307, 308)
MAX_REDIRECTS = 5


@contextlib.contextmanager
def stream_get(
    url: str,
    settings: Settings,
    *,
    headers: dict[str, str] | None = None,
    timeout: httpx.Timeout | float = 30.0,
    max_redirects: int = MAX_REDIRECTS,
) -> Iterator[tuple[httpx.Response, str]]:
    """GET `url`, following up to `max_redirects` validated redirects.

    Every redirect target is re-checked against the private-network blocklist.
    Yields (response, final_url); the body must be consumed inside the context.
    """
    from .. import __version__

    # sites like Wikimedia reject generic library user agents
    ua = f"mcp-media-transcription/{__version__} (+https://github.com/ltr-digital-solutions/mcp-media-transcription)"
    headers = {"User-Agent": ua, **(headers or {})}
    with contextlib.ExitStack() as stack:
        client = stack.enter_context(httpx.Client(follow_redirects=False, timeout=timeout))
        current = url
        for _ in range(max_redirects + 1):
            check_private_network(urlparse(current).hostname or "", settings)
            try:
                resp = stack.enter_context(client.stream("GET", current, headers=headers))
            except httpx.HTTPError as exc:
                raise DownloadFailed(f"HTTP request failed for {current}: {exc}") from exc
            if resp.status_code in REDIRECT_CODES:
                loc = resp.headers.get("location")
                if not loc:
                    raise DownloadFailed(f"Redirect without Location for {current}")
                current = str(httpx.URL(current).join(loc))
                continue
            yield resp, current
            return
        raise DownloadFailed(f"Too many redirects for {url}")
