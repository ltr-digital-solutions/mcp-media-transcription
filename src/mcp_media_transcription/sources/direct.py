"""Direct media URL source: resumable download with redirect validation."""

from __future__ import annotations

import hashlib
from pathlib import Path
from urllib.parse import urlparse

import httpx

from ..config import Settings
from ..errors import Cancelled, DownloadFailed, SourceNotFound
from ..models import CaptionTrack, MediaEntry, MediaInfo, Segment, SourceKind
from .base import CancelToken, ProgressFn

MAX_REDIRECTS = 5
CHUNK = 1 << 16


def _safe_name(name: str) -> str:
    """Strip characters illegal in Windows filenames from a URL-derived name."""
    return "".join(c if c not in '<>:"/\\|?*' and ord(c) > 31 else "_" for c in name) or "download"


AUDIO_EXT = {".mp3", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".wav", ".wma", ".aiff"}
VIDEO_EXT = {".mp4", ".mkv", ".webm", ".mov", ".avi"}


class DirectSource:
    kind: SourceKind = "direct"

    def __init__(self, url: str, settings: Settings, title: str | None = None) -> None:
        self.url = url
        self.settings = settings
        self._title = title
        self._info: MediaInfo | None = None

    def canonical_id(self) -> str:
        return "url:" + hashlib.sha256(self.url.encode()).hexdigest()[:16]

    def is_collection(self) -> bool:
        return False

    def entries(self, limit: int, start: int = 0) -> list[MediaEntry]:
        return []

    def caption_tracks(self) -> list[CaptionTrack]:
        return []

    def fetch_captions(self, track: CaptionTrack) -> list[Segment]:
        return []

    def info(self, entries_limit: int = 50) -> MediaInfo:
        if self._info is not None:
            return self._info
        name = Path(urlparse(self.url).path).name
        info = MediaInfo(
            source_kind="direct",
            source_id=self.canonical_id(),
            url=self.url,
            title=self._title or name or self.url,
        )
        # probe via ranged download of the head is unreliable; defer duration
        # to post-download probing in the pipeline.
        self._info = info
        return info

    def fetch_audio(self, dest_dir: Path, progress: ProgressFn, cancel: CancelToken) -> Path:
        dest_dir.mkdir(parents=True, exist_ok=True)
        name = _safe_name(Path(urlparse(self.url).path).name or "download")
        dest = dest_dir / name
        max_bytes = int(self.settings.max_download_gb * 1024**3)
        downloaded = dest.stat().st_size if dest.exists() else 0
        headers = {"Range": f"bytes={downloaded}-"} if downloaded else {}
        from .http import stream_get

        with stream_get(
            self.url,
            self.settings,
            headers=headers,
            timeout=httpx.Timeout(30.0, read=120.0),
        ) as (resp, url):
            if resp.status_code == 416 and downloaded:
                # range unsatisfiable: the partial file is already complete
                return dest
            if resp.status_code == 404:
                raise SourceNotFound(f"Not found: {url}")
            if resp.status_code in (401, 403):
                from ..errors import AccessDenied

                raise AccessDenied(f"Access denied: {url}")
            if resp.status_code not in (200, 206):
                raise DownloadFailed(f"HTTP {resp.status_code} for {url}")
            if resp.status_code == 200 and downloaded:
                # server ignored the Range header: restart
                downloaded = 0
            total = None
            if resp.headers.get("content-length"):
                total = int(resp.headers["content-length"]) + downloaded
            if total and total > max_bytes:
                raise DownloadFailed(f"File exceeds the download limit ({self.settings.max_download_gb} GB)")
            mode = "ab" if downloaded else "wb"
            with dest.open(mode) as fh:
                for chunk in resp.iter_bytes(CHUNK):
                    if cancel.is_cancelled():
                        raise Cancelled("Job cancelled")
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if downloaded > max_bytes:
                        limit_gb = self.settings.max_download_gb
                        raise DownloadFailed(f"File exceeds the download limit ({limit_gb} GB)")
                    progress(float(downloaded), float(total) if total else None)
            return dest
