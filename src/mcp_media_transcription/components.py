"""On-demand components: the ML engine stack, yt-dlp overlay, CUDA runtime.

The base install is light so MCP clients can start the server quickly.
`ensure_engine()` installs the pinned engine requirements into the running
interpreter's environment on first use.
"""

from __future__ import annotations

import importlib
import importlib.resources
import importlib.util
import logging
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING

from .errors import Cancelled, ModelUnavailable

if TYPE_CHECKING:
    from .config import Settings

log = logging.getLogger(__name__)

ENGINE_MODULES = ("numpy", "av", "faster_whisper", "ctranslate2", "sentencepiece", "huggingface_hub")

_LOCK_TIMEOUT_S = 30 * 60
_LOCK_STALE_S = 60 * 60


def engine_installed() -> bool:
    """True when every engine module can be imported."""
    return all(importlib.util.find_spec(name) is not None for name in ENGINE_MODULES)


def requirements_path() -> Path:
    return Path(str(importlib.resources.files("mcp_media_transcription") / "engine-requirements.txt"))


@contextmanager
def _install_lock(home: Path) -> Iterator[None]:
    """Cross-process exclusive lock so two servers never install at once.

    A lock file is created exclusively; a stale lock (older than an hour,
    which implies the holder died) is broken. Waiters poll up to 30 min.
    """
    home.mkdir(parents=True, exist_ok=True)
    lock = home / "engine-install.lock"
    deadline = time.monotonic() + _LOCK_TIMEOUT_S
    fd: int | None = None
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            break
        except FileExistsError:
            try:
                age = time.time() - lock.stat().st_mtime
            except OSError:
                age = 0
            if age > _LOCK_STALE_S:
                with suppress(OSError):
                    lock.unlink()
                continue
            if time.monotonic() > deadline:
                raise ModelUnavailable(
                    "Timed out waiting for another process to finish the engine install"
                ) from None
            time.sleep(2)
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)
        with suppress(OSError):
            lock.unlink()


def _uv_binary() -> str | None:
    return os.environ.get("UV") or shutil.which("uv")


def ensure_engine(settings: Settings, cancel: object | None = None) -> bool:
    """Install the engine requirements into this environment if missing.

    Returns True when the engine is usable afterwards. Raises
    ModelUnavailable when no installer (uv or pip) is available or the
    install fails.
    """
    if engine_installed():
        return True
    if cancel is not None and getattr(cancel, "is_cancelled", lambda: False)():
        raise Cancelled("Job cancelled")
    req = requirements_path()
    if not req.is_file():
        raise ModelUnavailable(f"Engine requirements file missing: {req}")

    with _install_lock(settings.home):
        if engine_installed():  # another process finished while we waited
            return True
        log.info("Installing engine requirements into %s", sys.executable)
        cmd: list[str] | None = None
        uv = _uv_binary()
        if uv:
            cmd = [uv, "pip", "install", "--python", sys.executable, "-r", str(req)]
        else:
            try:
                import pip
            except ImportError:
                pip = None
            if pip is not None:
                cmd = [sys.executable, "-m", "pip", "install", "-r", str(req)]
        if cmd is None:
            from .errors import EngineUnavailable

            raise EngineUnavailable(
                "The transcription engine is not installed and neither uv nor pip was found to install it",
                hint="Install uv (https://docs.astral.sh/uv/) and retry",
            )
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            log.error("engine install failed: %s", proc.stderr[-2000:])
            raise ModelUnavailable(
                "Failed to install the transcription engine",
                hint="See the server log for the pip/uv output",
            )
        importlib.invalidate_caches()
        # Reload sys.path state so freshly installed dist-info is visible.
        for name in list(sys.modules):
            if name.split(".")[0] in ENGINE_MODULES:
                del sys.modules[name]
        if not engine_installed():
            raise ModelUnavailable("Engine packages installed but still not importable; restart the server")
        return True


# ---------------------------------------------------------------- yt-dlp --


def ytdlp_overlay_dir(settings: Settings) -> Path:
    return settings.home / "components" / "ytdlp"


def _version_tuple(v: str) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in v.split(".") if x.isdigit() or x)
    except ValueError:
        return (0,)


def _overlay_version(settings: Settings) -> str | None:
    f = ytdlp_overlay_dir(settings) / "yt_dlp" / "version.py"
    if f.is_file():
        for line in f.read_text(errors="replace").splitlines():
            if line.startswith("__version__"):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


def _bundled_ytdlp_version() -> str | None:
    try:
        import yt_dlp

        return str(yt_dlp.version.__version__)
    except Exception:
        return None


def _overlay_newer(settings: Settings) -> bool:
    """The overlay shadows the bundled yt-dlp only when it is newer."""
    ov = _overlay_version(settings)
    bundled = _bundled_ytdlp_version()
    if ov is None:
        return False
    if bundled is None:
        return True
    return _version_tuple(ov) > _version_tuple(bundled)


def ytdlp_env(settings: Settings) -> dict[str, str]:
    """Subprocess environment with a newer yt-dlp overlay on PYTHONPATH."""
    env = os.environ.copy()
    overlay = ytdlp_overlay_dir(settings)
    if overlay.is_dir() and _overlay_newer(settings):
        prev = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(overlay) + (os.pathsep + prev if prev else "")
    return env


def installed_ytdlp_version(settings: Settings) -> str:
    """Version of yt-dlp that subprocesses will effectively use."""
    ov = _overlay_version(settings) if _overlay_newer(settings) else None
    if ov:
        return ov
    return _bundled_ytdlp_version() or "unknown"


def latest_ytdlp_version() -> str | None:
    import httpx

    try:
        r = httpx.get("https://pypi.org/pypi/yt-dlp/json", timeout=15)
        r.raise_for_status()
        return str(r.json()["info"]["version"])
    except Exception:
        return None


def update_ytdlp(settings: Settings) -> str | None:
    """Install the latest yt-dlp into the overlay dir. Returns the version."""
    target = ytdlp_overlay_dir(settings)
    target.mkdir(parents=True, exist_ok=True)
    cmd = None
    uv = _uv_binary()
    if uv:
        cmd = [
            uv,
            "pip",
            "install",
            "--target",
            str(target),
            "--upgrade",
            "yt-dlp[default]",
        ]
    else:
        cmd = [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--target",
            str(target),
            "--upgrade",
            "yt-dlp[default]",
        ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("yt-dlp update failed: %s", exc)
        return None
    if proc.returncode != 0:
        log.warning("yt-dlp update failed: %s", proc.stderr[-1000:])
        return None
    return installed_ytdlp_version(settings)


def _auto_update_stamp(settings: Settings) -> Path:
    return ytdlp_overlay_dir(settings) / ".last-update-check"


def maybe_auto_update_ytdlp(settings: Settings) -> bool:
    """At most once per 24h: update yt-dlp when a newer release exists."""
    if not settings.ytdlp_auto_update:
        return False
    stamp = _auto_update_stamp(settings)
    if stamp.exists() and time.time() - stamp.stat().st_mtime < 24 * 3600:
        return False
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.touch()
    latest = latest_ytdlp_version()
    if not latest:
        return False
    current = installed_ytdlp_version(settings)
    if latest == current:
        return False
    return update_ytdlp(settings) is not None


# ------------------------------------------------------------------ CUDA --

CUDA_PACKAGES = ["nvidia-cublas-cu12", "nvidia-cudnn-cu12==9.*"]


def cuda_runtime_dir(settings: Settings) -> Path:
    return settings.home / "components" / "cuda"


def ensure_cuda_runtime(settings: Settings) -> bool:
    """Install the cuBLAS/cuDNN wheels into components/cuda on demand."""
    target = cuda_runtime_dir(settings)
    if target.is_dir() and any(target.glob("nvidia/*")):
        return True
    uv = _uv_binary()
    if uv:
        cmd = [uv, "pip", "install", "--target", str(target), *CUDA_PACKAGES]
    else:
        cmd = [sys.executable, "-m", "pip", "install", "--target", str(target), *CUDA_PACKAGES]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def preload_cuda_libraries(settings: Settings) -> None:
    """Make CUDA DLLs/shared objects visible to CTranslate2."""
    import ctypes

    target = cuda_runtime_dir(settings)
    if not target.is_dir():
        return
    if os.name == "nt":
        for bindir in target.glob("nvidia/*/bin"):
            with suppress(OSError):
                os.add_dll_directory(str(bindir))
        if str(target) not in os.environ.get("PATH", ""):
            os.environ["PATH"] = str(target) + os.pathsep + os.environ.get("PATH", "")
    else:
        for libdir in target.glob("nvidia/*/lib"):
            for so in sorted(libdir.glob("lib*.so*")):
                name = so.name
                if name.startswith(("libcublas", "libcublasLt", "libcudnn")):
                    with suppress(OSError):
                        ctypes.CDLL(str(so), mode=ctypes.RTLD_GLOBAL)


def deno_path() -> str | None:
    """Path of the deno binary shipped by the `deno` PyPI package."""
    try:
        from deno import find_deno_bin

        return str(find_deno_bin())
    except Exception:
        return shutil.which("deno")


def pypi_json_version(package: str) -> str | None:
    import httpx

    try:
        r = httpx.get(f"https://pypi.org/pypi/{package}/json", timeout=15)
        return str(r.json()["info"]["version"])
    except Exception:
        return None
