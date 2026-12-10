"""Path sandbox, URL validation, private-network checks, safe filenames."""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import unicodedata
from pathlib import Path
from urllib.parse import urlparse

from .config import Settings
from .errors import AccessDenied, InvalidInput

MAX_URL_LENGTH = 2048
EXPORT_EXTENSIONS = {"md": ".md", "txt": ".txt", "json": ".json", "srt": ".srt", "vtt": ".vtt"}


def _norm(path: Path) -> str:
    s = str(path)
    return s.lower() if os.name == "nt" else s


def _inside(path: Path, root: Path) -> bool:
    if os.name == "nt":
        try:
            return _norm(path).startswith(_norm(root) + os.sep) or _norm(path) == _norm(root)
        except ValueError:
            return False
    try:
        return path.is_relative_to(root)
    except ValueError:
        return False


def resolve_allowed_path(raw: str, settings: Settings) -> Path:
    """Resolve a user-supplied path; it must be a regular file inside an allowed dir."""
    if not settings.allow_local_files:
        raise AccessDenied(
            "Local file access is disabled",
            hint="Set MMT_ALLOW_LOCAL_FILES=true or use a URL source",
        )
    p = Path(raw).expanduser()
    try:
        resolved = p.resolve()
    except OSError as exc:
        raise InvalidInput(f"Cannot resolve path: {raw}") from exc
    if not resolved.exists():
        from .errors import SourceNotFound

        raise SourceNotFound(f"File not found: {raw}")
    if not resolved.is_file():
        raise InvalidInput(f"Not a regular file: {raw}")
    for root in settings.allowed_dirs:
        try:
            rroot = root.resolve()
        except OSError:
            continue
        if _inside(resolved, rroot):
            return resolved
    raise AccessDenied(
        f"Path is outside the allowed directories: {resolved}",
        hint="Add the directory to MMT_ALLOWED_DIRS",
    )


def validate_url(url: str, settings: Settings) -> str:
    """Validate scheme/length/credentials; optionally block private networks."""
    if len(url) > MAX_URL_LENGTH:
        raise InvalidInput("URL is too long (max 2048 characters)")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise InvalidInput(f"Unsupported URL scheme: {parsed.scheme or '(none)'}")
    if not parsed.hostname:
        raise InvalidInput(f"URL has no host: {url}")
    if parsed.username or parsed.password:
        raise AccessDenied("URLs with embedded credentials are not allowed")
    check_private_network(parsed.hostname, settings)
    return url


def check_private_network(hostname: str, settings: Settings) -> None:
    if not settings.block_private_networks:
        return
    try:
        ip = ipaddress.ip_address(hostname)
        addrs = [ip]
    except ValueError:
        try:
            infos = socket.getaddrinfo(hostname, None)
        except OSError as exc:
            raise InvalidInput(f"Cannot resolve host: {hostname}") from exc
        addrs = []
        for info in infos:
            try:
                addrs.append(ipaddress.ip_address(info[4][0]))
            except ValueError:
                continue
    for ip in addrs:
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            raise AccessDenied(
                f"URL resolves to a private/local address: {hostname}",
                hint="Blocked because this server does not fetch from private networks",
            )


def sanitize_filename(name: str, default: str = "transcript") -> str:
    """Make a safe single-component filename (no path separators)."""
    s = unicodedata.normalize("NFKC", name).strip().lower()
    s = re.sub(r"[\\/:*?\"<>|\x00-\x1f]", " ", s)
    s = re.sub(r"[^a-z0-9._ -]+", "", s)
    s = re.sub(r"[\s.]+", "-", s).strip("-.")
    if not s or s in (".", "..") or s.upper() in _WINDOWS_RESERVED:
        s = default
    return s[:120]


_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def resolve_export_path(
    raw: str | None,
    fmt: str,
    title: str,
    transcript_id: str,
    settings: Settings,
    overwrite: bool = False,
) -> Path:
    """Decide the export path and enforce the export rules.

    `raw` may be None (default <home>/exports), a directory, or a file path.
    The result must carry the format's extension, live inside an allowed
    directory or the data dir, and never overwrite unless `overwrite`.
    """
    ext = EXPORT_EXTENSIONS[fmt]
    default_name = f"{sanitize_filename(title)}-{transcript_id}{ext}"
    if raw is None:
        out_dir = settings.home / "exports"
        out_dir.mkdir(parents=True, exist_ok=True)
        return out_dir / default_name

    p = Path(raw).expanduser()
    if (p.exists() and p.is_dir()) or raw.endswith(("/", "\\")) or not p.suffix:
        if not p.exists():
            p.mkdir(parents=True, exist_ok=True)
        p = p / default_name
    try:
        resolved = p.resolve()
    except OSError as exc:
        raise InvalidInput(f"Cannot resolve output path: {raw}") from exc
    if resolved.suffix.lower() != ext:
        raise InvalidInput(f"Export file must have the {ext} extension for format {fmt}")
    roots = [settings.home]
    roots.extend(settings.allowed_dirs)
    ok = False
    for root in roots:
        try:
            rroot = root.resolve()
        except OSError:
            continue
        if _inside(resolved, rroot) or _inside(resolved.parent, rroot):
            ok = True
            break
    if not ok:
        raise AccessDenied(
            f"Export path is outside the allowed directories: {resolved}",
            hint="Write inside an allowed directory or the data directory",
        )
    if resolved.exists() and not overwrite:
        raise InvalidInput(f"File exists (use overwrite=true): {resolved}")
    return resolved
