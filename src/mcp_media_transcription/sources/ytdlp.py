"""yt-dlp subprocess wrapper: metadata, subtitles, audio downloads."""

from __future__ import annotations

import collections
import contextlib
import json
import logging
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import components
from ..config import Settings
from ..errors import (
    AccessDenied,
    Cancelled,
    DownloadFailed,
    MediaError,
    SourceNotFound,
)
from .base import CancelToken, ProgressFn

log = logging.getLogger(__name__)


def _base_cmd(settings: Settings) -> list[str]:
    cmd = [
        sys.executable,
        "-m",
        "yt_dlp",
        "--ignore-config",
        "--socket-timeout",
        "30",
        "--retries",
        "10",
        "--fragment-retries",
        "10",
    ]
    deno = components.deno_path()
    if deno:
        cmd += ["--js-runtimes", f"deno:{deno}"]
    if settings.block_private_networks:
        cmd += ["--use-extractors", "default,-generic"]
    return cmd


BOT_HINT = (
    "YouTube is rate-limiting this network; wait and retry, or use another network. Captions may still work."
)


def _map_error(url: str, stderr: str) -> MediaError:
    s = stderr.lower()
    if "not a bot" in s or "confirm that you" in s:
        return DownloadFailed(f"YouTube bot check for {url}", hint=BOT_HINT)
    if any(
        k in s
        for k in (
            "private video",
            "sign in",
            "logged-in",
            "log in",
            "login",
            "members-only",
            "members only",
            "drm",
            "login required",
            "premium",
            "not available in your country",
            "geo restrict",
            "geo-restrict",
        )
    ):
        return AccessDenied(
            f"The platform refused access to {url}",
            hint=(
                "Content requires login, membership or is geo/DRM restricted; "
                "this server does not bypass access controls"
            ),
        )
    if any(k in s for k in ("video unavailable", "http error 404", "not found", "does not exist", "removed")):
        return SourceNotFound(f"Media not found: {url}")
    last = stderr.strip().splitlines()[-1][:300] if stderr.strip() else "unknown error"
    return DownloadFailed(f"yt-dlp failed for {url}: {last}")


def _run(
    settings: Settings,
    args: list[str],
    cancel: CancelToken | None = None,
    on_line: Callable[[str], None] | None = None,
    timeout: int | None = None,
) -> subprocess.CompletedProcess[str]:
    for attempt in (1, 2):
        try:
            return _run_once(settings, args, cancel, on_line, timeout)
        except DownloadFailed as exc:
            # bot checks are transient network issues, not extractor bugs
            if attempt == 2 or exc.hint == BOT_HINT or not _auto_update(settings):
                raise
    raise AssertionError("unreachable")


def _auto_update(settings: Settings) -> bool:
    try:
        return components.maybe_auto_update_ytdlp(settings)
    except Exception:
        log.debug("yt-dlp auto-update check failed", exc_info=True)
        return False


def _run_once(
    settings: Settings,
    args: list[str],
    cancel: CancelToken | None,
    on_line: Callable[[str], None] | None,
    timeout: int | None,
) -> subprocess.CompletedProcess[str]:
    cmd = _base_cmd(settings) + args
    env = components.ytdlp_env(settings)
    log.debug("yt-dlp: %s", " ".join(cmd))
    # Streaming path: stderr merged into stdout — an undrained stderr pipe
    # deadlocks yt-dlp once it fills, so we keep a tail of lines for error
    # mapping. Non-streaming path (`-J` dumps): separate pipes drained by
    # communicate() so WARNING lines can't corrupt the JSON on stdout.
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE if on_line is None else subprocess.STDOUT,
        text=True,
        env=env,
        errors="replace",
    )
    try:
        if on_line is None:
            out, err = proc.communicate(timeout=timeout)
        else:
            lines: list[str] = []
            tail: collections.deque[str] = collections.deque(maxlen=200)
            assert proc.stdout is not None
            deadline = time.monotonic() + timeout if timeout else None
            for line in proc.stdout:
                stripped = line.rstrip("\n")
                if "MMTPROGRESS" not in stripped:
                    tail.append(stripped)
                on_line(stripped)
                if cancel is not None and cancel.is_cancelled():
                    _kill_tree(proc)
                    raise Cancelled("Job cancelled")
                if deadline and time.monotonic() > deadline:
                    _kill_tree(proc)
                    raise DownloadFailed("yt-dlp timed out")
            proc.wait()
            lines.extend(tail)
            out = "".join(lines)
            err = "\n".join(tail)
    except Cancelled:
        raise
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        raise DownloadFailed("yt-dlp timed out") from None
    if proc.returncode != 0:
        raise _map_error(args[-1] if args else "", err)
    return subprocess.CompletedProcess(cmd, 0, out, err)


def _kill_tree(proc: subprocess.Popen[str]) -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=10,
            )
        else:
            proc.kill()
    except Exception:
        with contextlib.suppress(Exception):
            proc.kill()


def dump_single(settings: Settings, url: str) -> dict[str, Any]:
    """yt-dlp -J --no-playlist metadata for one media item."""
    res = _run(settings, ["-J", "--no-playlist", "--", url], timeout=120)
    try:
        data = json.loads(res.stdout)
    except json.JSONDecodeError as exc:
        raise DownloadFailed(f"Could not parse yt-dlp output for {url}") from exc
    return dict(data)


def dump_collection(settings: Settings, url: str, limit: int, start: int = 0) -> dict[str, Any]:
    """Flat playlist metadata, entries `start+1 .. start+limit`."""
    items = f"{start + 1}:{start + limit}"
    res = _run(
        settings,
        ["-J", "--flat-playlist", "--playlist-items", items, "--", url],
        timeout=300,
    )
    try:
        data = json.loads(res.stdout)
    except json.JSONDecodeError as exc:
        raise DownloadFailed(f"Could not parse yt-dlp playlist output for {url}") from exc
    return dict(data)


def download_subtitles(
    settings: Settings, url: str, lang: str, dest_dir: Path, cancel: CancelToken | None = None
) -> list[Path]:
    """Download manual + auto caption tracks for `lang` into dest_dir."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    tmpl = str(dest_dir / "subs.%(ext)s")
    _run(
        settings,
        [
            "--skip-download",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs",
            lang,
            "--sub-format",
            "json3/vtt/srt/best",
            "--no-playlist",
            "-o",
            tmpl,
            "--",
            url,
        ],
        cancel=cancel,
        timeout=300,
    )
    return sorted(dest_dir.glob("subs.*"))


_PROGRESS_RE = re.compile(r"MMTPROGRESS (\d+) (\S+) (\S+)")


def download_audio(
    settings: Settings,
    url: str,
    dest_dir: Path,
    progress: ProgressFn,
    cancel: CancelToken,
) -> Path:
    """Download best audio ≤128 kbps. Returns the file path."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    max_bytes = int(settings.max_download_gb * 1024**3)
    out_tmpl = str(dest_dir / "audio.%(ext)s")

    def on_line(line: str) -> None:
        m = _PROGRESS_RE.search(line)
        if m:
            downloaded = float(m.group(1))
            total = float(m.group(2)) if m.group(2) not in ("NA", "None") else None
            est = float(m.group(3)) if m.group(3) not in ("NA", "None") else None
            progress(downloaded, total or est)

    args = [
        "-f",
        "bestaudio[abr<=128]/bestaudio/worst",
        "--no-playlist",
        "--continue",
        "--newline",
        "--progress",
        "--progress-template",
        "download:MMTPROGRESS %(progress.downloaded_bytes)s "
        "%(progress.total_bytes)s %(progress.total_bytes_estimate)s",
        "--max-filesize",
        str(max_bytes),
        "--print",
        "after_move:filepath",
        "-o",
        out_tmpl,
        "--",
        url,
    ]
    cmd = _base_cmd(settings) + args
    env = components.ytdlp_env(settings)
    printed: list[str] = []
    tail: collections.deque[str] = collections.deque(maxlen=200)
    for attempt in (1, 2):
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
            errors="replace",
        )
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                line = line.rstrip("\n")
                if "MMTPROGRESS" in line:
                    on_line(line)
                elif Path(line).suffix and (dest_dir in Path(line).parents or Path(line).parent == dest_dir):
                    printed.append(line)
                else:
                    tail.append(line)
                if cancel is not None and cancel.is_cancelled():
                    _kill_tree(proc)
                    raise Cancelled("Job cancelled")
            proc.wait()
        except Cancelled:
            raise
        if proc.returncode == 0:
            for line in reversed(printed):
                p = Path(line.strip())
                if p.is_file():
                    return p
            files = sorted(dest_dir.glob("audio.*"), key=lambda f: f.stat().st_mtime)
            if files:
                return files[-1]
            raise DownloadFailed(f"yt-dlp produced no file for {url}")
        err = "\n".join(tail)
        try:
            raise _map_error(url, err)
        except DownloadFailed as exc:
            if attempt == 2 or exc.hint == BOT_HINT or not _auto_update(settings):
                raise
    raise AssertionError("unreachable")


def ytdlp_version(settings: Settings) -> str:
    return components.installed_ytdlp_version(settings)
