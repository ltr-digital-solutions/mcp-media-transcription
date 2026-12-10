"""Launch the server exactly as a plugin host would and list its tools.

Reads ``mcp.json`` (Codex / Agent Plugins) or ``.claude-plugin/plugin.json``
(Claude Code), copies the repository into a temporary plugin root the way the
hosts install plugins, expands the host placeholders and talks to the server
over STDIO with the official MCP client.

    uv run python scripts/check_plugin_launch.py --host codex
    uv run python scripts/check_plugin_launch.py --host claude-code
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from mcp.client import Client
from mcp.client.stdio import StdioServerParameters

REPO = Path(__file__).resolve().parent.parent
IGNORED = shutil.ignore_patterns(".git", ".venv", "dist", "__pycache__", ".*_cache")
HOSTS = {
    "codex": ("mcp.json", "PLUGIN_ROOT", "PLUGIN_DATA"),
    "claude-code": (".claude-plugin/plugin.json", "CLAUDE_PLUGIN_ROOT", "CLAUDE_PLUGIN_DATA"),
}


def expand(value: str, root: Path, data: Path, root_var: str, data_var: str) -> str:
    return value.replace("${" + root_var + "}", str(root)).replace("${" + data_var + "}", str(data))


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", choices=sorted(HOSTS), default="codex")
    parser.add_argument(
        "--fresh-uv-cache", action="store_true", help="start with an empty uv cache (true cold start)"
    )
    parser.add_argument("--max-startup-seconds", type=float, default=0, help="fail if slower (0 = no limit)")
    args = parser.parse_args()

    manifest, root_var, data_var = HOSTS[args.host]
    server = json.loads((REPO / manifest).read_text(encoding="utf-8"))["mcpServers"]["media-transcription"]

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "plugin"
        data = Path(tmp) / "data"
        shutil.copytree(REPO, root, ignore=IGNORED)
        data.mkdir()
        env = {k: expand(v, root, data, root_var, data_var) for k, v in server.get("env", {}).items()}
        env |= {"MMT_HOME": str(Path(tmp) / "home"), root_var: str(root), data_var: str(data)}
        if args.fresh_uv_cache:
            env["UV_CACHE_DIR"] = str(Path(tmp) / "uv-cache")
        params = StdioServerParameters(
            command=shutil.which(server["command"]) or server["command"],
            args=[expand(a, root, data, root_var, data_var) for a in server["args"]],
            env={**os.environ, **env},
            cwd=str(root),
        )
        started = time.monotonic()
        async with Client(params, read_timeout_seconds=300) as client:
            tools = await client.list_tools()
            elapsed = time.monotonic() - started
            info = await client.call_tool("get_system_info", {})
        names = sorted(tool.name for tool in tools.tools)
        print(f"host={args.host} startup={elapsed:.1f}s tools={len(names)}: {', '.join(names)}")
        if info.is_error:
            print("get_system_info failed:", info.content, file=sys.stderr)
            return 1
        if args.max_startup_seconds and elapsed > args.max_startup_seconds:
            print(f"startup took {elapsed:.1f}s, limit {args.max_startup_seconds}s", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
