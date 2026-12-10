from __future__ import annotations

import os
from pathlib import Path

from mcp_media_transcription.config import load_settings


def test_defaults(monkeypatch, tmp_path):
    monkeypatch.delenv("MMT_HOME", raising=False)
    monkeypatch.setenv("MMT_HOME", str(tmp_path / "h"))
    s = load_settings()
    assert s.home == tmp_path / "h"
    assert s.workers == 2
    assert s.asr_window_seconds == 600
    assert s.gpu == "auto"
    assert s.allowed_dirs == [Path.home(), tmp_path / "h"]


def test_env_precedence(monkeypatch, tmp_path):
    monkeypatch.setenv("MMT_HOME", str(tmp_path / "h"))
    monkeypatch.setenv("MMT_WORKERS", "4")
    monkeypatch.setenv("MMT_ALLOWED_DIRS", f"{tmp_path / 'a'}{os.pathsep}{tmp_path / 'b'}")
    monkeypatch.setenv("MMT_KEEP_AUDIO", "true")
    monkeypatch.setenv("MMT_BLOCK_PRIVATE_NETWORKS", "1")
    s = load_settings()
    assert s.workers == 4
    assert s.allowed_dirs == [tmp_path / "a", tmp_path / "b"]
    assert s.keep_audio is True
    assert s.block_private_networks is True


def test_toml_then_env(monkeypatch, tmp_path):
    home = tmp_path / "h"
    home.mkdir()
    (home / "config.toml").write_text('workers = 3\nlog_level = "DEBUG"\n')
    monkeypatch.setenv("MMT_HOME", str(home))
    s = load_settings()
    assert s.workers == 3 and s.log_level == "DEBUG"
    monkeypatch.setenv("MMT_WORKERS", "7")
    s = load_settings()
    assert s.workers == 7  # env wins
    assert s.log_level == "DEBUG"  # toml still applies


def test_http_mode_forces_safe_defaults(monkeypatch, tmp_path):
    monkeypatch.setenv("MMT_HOME", str(tmp_path / "h"))
    s = load_settings(for_http=True)
    assert s.block_private_networks is True
    assert s.allow_local_files is False
    monkeypatch.setenv("MMT_ALLOW_LOCAL_FILES", "true")
    s = load_settings(for_http=True)
    assert s.allow_local_files is True  # explicit env override respected


def test_secret_token(monkeypatch, tmp_path):
    monkeypatch.setenv("MMT_HOME", str(tmp_path / "h"))
    monkeypatch.setenv("MMT_HTTP_TOKEN", "s3cret")
    s = load_settings()
    assert s.http_token is not None
    assert s.http_token.get_secret_value() == "s3cret"
    assert "s3cret" not in repr(s)
