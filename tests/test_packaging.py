"""Distribution manifests stay consistent with each other and with the host rules."""

from __future__ import annotations

import json
import os
import re
import tomllib
from pathlib import Path

import pytest

import mcp_media_transcription

REPO = Path(__file__).resolve().parent.parent
SERVER = "media-transcription"


def load(path: str) -> dict:
    return json.loads((REPO / path).read_text(encoding="utf-8"))


def project_version() -> str:
    return tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def test_versions_match_everywhere() -> None:
    version = project_version()
    assert mcp_media_transcription.__version__ == version
    assert load("plugin.json")["version"] == version
    assert load(".claude-plugin/plugin.json")["version"] == version
    assert load("manifest.json")["version"] == version
    assert f"## [{version}]" in (REPO / "CHANGELOG.md").read_text(encoding="utf-8")


def test_release_tag_matches_version() -> None:
    tag = os.environ.get("RELEASE_TAG")
    if not tag:
        pytest.skip("RELEASE_TAG is only set by the release workflow")
    assert tag == f"v{project_version()}"


def test_agent_plugin_manifest() -> None:
    manifest = load("plugin.json")
    assert manifest["$schema"] == "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
    assert re.fullmatch(r"[a-z0-9][a-z0-9.-]*", manifest["name"])
    assert manifest["name"] == SERVER
    assert (REPO / "skills" / SERVER / "SKILL.md").is_file()


def test_codex_mcp_config_follows_agent_plugin_rules() -> None:
    config = load("mcp.json")
    assert config["$schema"] == "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json"
    assert set(config) == {"$schema", "mcpServers"}
    server = config["mcpServers"][SERVER]
    assert set(server) <= {"type", "command", "args", "env", "cwd"}
    assert server["type"] == "stdio"
    # Codex accepts only a bare executable name or a contained ./ path.
    assert "/" not in server["command"] and "\\" not in server["command"]
    assert "${PLUGIN_ROOT}" in server["args"]
    assert "--frozen" in server["args"] and "--no-dev" in server["args"]
    assert not {"PLUGIN_ROOT", "PLUGIN_DATA"} & set(server.get("env", {}))


def test_repo_marketplaces_point_at_the_repository_root() -> None:
    codex = load(".agents/plugins/marketplace.json")
    (entry,) = codex["plugins"]
    assert entry["name"] == SERVER
    assert entry["source"] == {"source": "local", "path": "./"}
    assert entry["policy"]["installation"] in {"AVAILABLE", "INSTALLED_BY_DEFAULT", "NOT_AVAILABLE"}
    assert entry["policy"]["authentication"] in {"ON_INSTALL", "ON_USE"}
    assert entry["category"]

    claude = load(".claude-plugin/marketplace.json")
    (entry,) = claude["plugins"]
    assert entry["name"] == SERVER == load(".claude-plugin/plugin.json")["name"]
    assert entry["source"] == "./"
    assert claude["owner"]["name"]


def test_claude_code_plugin_uses_its_own_placeholders() -> None:
    server = load(".claude-plugin/plugin.json")["mcpServers"][SERVER]
    assert "${CLAUDE_PLUGIN_ROOT}" in server["args"]
    assert all("${PLUGIN_" not in arg for arg in server["args"])
    # A root .mcp.json would also be loaded as a project config for contributors.
    assert not (REPO / ".mcp.json").exists()


def test_launch_arguments_are_identical_across_hosts() -> None:
    def normalised(args: list[str]) -> list[str]:
        return [re.sub(r"\$\{[A-Z_]*PLUGIN_ROOT\}|\$\{__dirname\}", "<root>", a) for a in args]

    codex = load("mcp.json")["mcpServers"][SERVER]["args"]
    claude = load(".claude-plugin/plugin.json")["mcpServers"][SERVER]["args"]
    mcpb = load("manifest.json")["server"]["mcp_config"]["args"]
    assert normalised(codex) == normalised(claude) == normalised(mcpb)


def test_mcpb_manifest() -> None:
    manifest = load("manifest.json")
    assert manifest["manifest_version"] == "0.4"
    assert manifest["server"]["type"] == "uv"
    assert (REPO / manifest["server"]["entry_point"]).is_file()
    assert {"darwin", "win32", "linux"} == set(manifest["compatibility"]["platforms"])


def test_mcpb_tool_list_matches_server() -> None:
    from mcp_media_transcription.server import create_server

    declared = {tool["name"] for tool in load("manifest.json")["tools"]}
    server = create_server()
    registered = {tool.name for tool in server._tool_manager.list_tools()}
    assert declared == registered
