"""Settings: defaults < <home>/config.toml < MMT_* environment variables."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Literal

import platformdirs
from pydantic import BaseModel, Field, SecretStr, ValidationError

from .errors import InvalidInput

APP_NAME = "mcp-media-transcription"
ENV_PREFIX = "MMT_"


def default_home() -> Path:
    env = os.environ.get(f"{ENV_PREFIX}HOME")
    if env:
        return Path(env).expanduser()
    return Path(platformdirs.user_data_dir(APP_NAME, appauthor=False))


class Settings(BaseModel):
    """Runtime configuration. Everything has a sane default."""

    home: Path = Field(default_factory=default_home)
    models_dir: Path | None = None  # None = HF default cache for whisper
    allowed_dirs: list[Path] = Field(default_factory=list)  # filled below
    workers: int = 2
    auto_resume: bool = True
    gpu: Literal["auto", "on", "off"] = "auto"
    asr_window_seconds: int = 600
    media_cache_max_gb: float = 10
    keep_audio: bool = False
    max_download_gb: float = 8
    block_private_networks: bool = False
    ytdlp_auto_update: bool = True
    http_token: SecretStr | None = None
    log_level: str = "INFO"
    default_quality: Literal["fast", "balanced", "accurate"] = "balanced"
    allow_local_files: bool = True

    @property
    def data_dirs(self) -> dict[str, Path]:
        h = self.home
        return {
            "home": h,
            "media_cache": h / "cache" / "media",
            "tmp": h / "cache" / "tmp",
            "exports": h / "exports",
            "models": h / "models",
            "components": h / "components",
            "logs": h / "logs",
        }

    def ensure_dirs(self) -> None:
        for d in self.data_dirs.values():
            d.mkdir(parents=True, exist_ok=True)

    @property
    def db_path(self) -> Path:
        return self.home / "library.db"


def _toml_path(home: Path) -> Path:
    return home / "config.toml"


def _env_values() -> dict[str, object]:
    """All MMT_* variables; pydantic coerces strings, paths need no help."""
    out: dict[str, object] = {}
    for field in Settings.model_fields:
        key = ENV_PREFIX + field.upper()
        if key not in os.environ:
            continue
        raw = os.environ[key]
        if field == "allowed_dirs":
            out[field] = [Path(p).expanduser() for p in raw.split(os.pathsep) if p]
        else:
            out[field] = raw
    return out


def load_settings(for_http: bool = False) -> Settings:
    """Load settings with precedence env > config.toml > defaults.

    In HTTP serve mode, `block_private_networks` and `allow_local_files` are
    forced to safe values unless the user explicitly overrode them via env.
    """
    home = default_home()
    values: dict[str, object] = {}
    cfg = _toml_path(home)
    if cfg.is_file():
        with cfg.open("rb") as fh:
            data = tomllib.load(fh)
        if isinstance(data, dict):
            unknown = set(data) - set(Settings.model_fields)
            if unknown:
                names = ", ".join(sorted(unknown))
                raise InvalidInput(f"unknown keys in {cfg}: {names}")
            values.update(data)
    values.update(_env_values())
    try:
        settings = Settings.model_validate(values)
    except ValidationError as e:
        bad = "; ".join(f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors())
        raise InvalidInput(f"invalid configuration — {bad}") from e
    if not settings.allowed_dirs:
        settings.allowed_dirs = (
            [Path.home()]
            if settings.home == Path.home()
            else [
                Path.home(),
                settings.home,
            ]
        )
    if for_http:
        if f"{ENV_PREFIX}BLOCK_PRIVATE_NETWORKS" not in os.environ:
            settings.block_private_networks = True
        if f"{ENV_PREFIX}ALLOW_LOCAL_FILES" not in os.environ:
            settings.allow_local_files = False
    return settings
