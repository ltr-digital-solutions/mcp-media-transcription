from __future__ import annotations

import asyncio
import os
import sys

import pytest
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_stdio_smoke(tmp_path, mode):
    env = dict(os.environ)
    env["MMT_HOME"] = str(tmp_path / "home")

    async def go():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "mcp_media_transcription"],
            env=env,
        )
        async with Client(params, mode=mode, read_timeout_seconds=120) as c:
            tools = await c.list_tools()
            names = [t.name for t in tools.tools]
            assert "transcribe" in names and "get_system_info" in names
            res = await c.call_tool("get_system_info", {})
            assert not res.is_error

    asyncio.run(go())
