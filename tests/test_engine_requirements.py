from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from mcp_media_transcription.components import requirements_path

REPO = Path(__file__).resolve().parent.parent


def test_requirements_file_is_pinned_and_committed():
    text = requirements_path().read_text()
    assert "faster-whisper==" in text
    assert "ctranslate2==" in text
    assert "sherpa-onnx==" in text
    # env markers keep one file valid on every OS
    assert "sys_platform" in text or "platform_machine" in text


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv not on PATH")
def test_requirements_in_sync_with_lockfile():
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "req.txt"
        subprocess.run(
            [
                "uv",
                "export",
                "--frozen",
                "--no-hashes",
                "--no-dev",
                "--extra",
                "engine",
                "--no-emit-project",
                "--no-header",
                "-o",
                str(out),
            ],
            cwd=REPO,
            check=True,
        )
        assert out.read_text() == requirements_path().read_text()


def test_server_imports_and_lists_tools_without_engine():
    """In a subprocess where engine modules are unimportable, the server still
    works — that's the whole point of the light base install."""
    code = r"""
import sys
import importlib.abc

BLOCKED = {"numpy", "av", "faster_whisper", "ctranslate2", "sherpa_onnx",
           "sentencepiece", "huggingface_hub", "mlx_whisper"}

class Blocker(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name.split(".")[0] in BLOCKED:
            raise ImportError(f"blocked for test: {name}")
        return None

sys.meta_path.insert(0, Blocker())

import mcp_media_transcription.server as s
srv = s.create_server()
tools = [t.name for t in srv._tool_manager.list_tools()]
assert len(tools) == 14, tools
print("OK", len(tools))
"""
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    assert "OK 14" in res.stdout
