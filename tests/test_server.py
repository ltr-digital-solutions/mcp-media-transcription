from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from conftest import make_wav
from mcp.client import Client

from mcp_media_transcription.app import App
from mcp_media_transcription.server import create_server

EXPECTED_TOOLS = [
    "get_media_info",
    "transcribe",
    "transcribe_collection",
    "get_job_status",
    "list_jobs",
    "cancel_job",
    "resume_job",
    "list_transcripts",
    "read_transcript",
    "search_transcripts",
    "translate_transcript",
    "export_transcript",
    "delete_transcript",
    "get_system_info",
]


@pytest.fixture()
def app(settings):
    a = App(settings)
    yield a
    a.close()


@pytest.fixture()
def client(app):
    async def make():
        return create_server(app)

    return app


def run(coro):
    return asyncio.run(coro)


def result_json(res):
    if res.structured_content is not None:
        return res.structured_content
    return json.loads(res.content[0].text)


def test_tool_list(app):
    async def go():
        async with Client(create_server(app)) as c:
            tools = await c.list_tools()
            names = [t.name for t in tools.tools]
            assert names == EXPECTED_TOOLS
            for t in tools.tools:
                assert t.input_schema and t.output_schema, t.name

    run(go())


def _make_media(tmp_path: Path):
    wav = make_wav(tmp_path / "talk.wav", seconds=1.0)
    (tmp_path / "talk.en.vtt").write_text(
        "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nhello from captions\n", encoding="utf-8"
    )
    return wav


def test_transcribe_captions_end_to_end(app, tmp_path):
    wav = _make_media(tmp_path)

    async def go():
        async with Client(create_server(app)) as c:
            res = await c.call_tool(
                "transcribe", {"source": str(wav), "method": "captions", "wait_seconds": 30}
            )
            assert not res.is_error
            job = result_json(res)
            assert job["status"] == "completed", job
            tid = job["result"]["transcript_id"]

            page = result_json(await c.call_tool("read_transcript", {"transcript_id": tid}))
            assert "hello from captions" in page["text"]
            assert page["content_notice"]

            hits = result_json(
                await c.call_tool("search_transcripts", {"query": "captions", "transcript_id": tid})
            )
            assert hits["total_hits"] >= 1

            exp = result_json(await c.call_tool("export_transcript", {"transcript_id": tid, "format": "srt"}))
            assert Path(exp["path"]).read_text().startswith("1\n")

            deleted = result_json(await c.call_tool("delete_transcript", {"transcript_id": tid}))
            assert deleted["deleted"] == [tid]

    run(go())


def test_error_paths(app):
    async def go():
        async with Client(create_server(app)) as c:
            res = await c.call_tool("get_job_status", {"job_id": "job_nope"})
            assert res.is_error
            assert "[job_not_found]" in res.content[0].text

            res = await c.call_tool("read_transcript", {"transcript_id": "tr_nope"})
            assert res.is_error
            assert "[transcript_not_found]" in res.content[0].text

            res = await c.call_tool("get_media_info", {"source": "ftp://x"})
            assert res.is_error
            assert "[invalid_input]" in res.content[0].text

            res = await c.call_tool("transcribe", {"source": "ftp://x", "wait_seconds": 2})
            assert res.is_error  # invalid scheme is raised synchronously

    run(go())


def test_system_info(app):
    async def go():
        async with Client(create_server(app)) as c:
            res = await c.call_tool("get_system_info", {})
            assert not res.is_error
            info = result_json(res)
            assert info["version"]
            assert "engine_installed" in info
            assert info["config"]["http_token"] is None or info["config"]["http_token"] == "***"

    run(go())


def test_list_transcripts_and_jobs(app, tmp_path):
    wav = _make_media(tmp_path)

    async def go():
        async with Client(create_server(app)) as c:
            await c.call_tool("transcribe", {"source": str(wav), "method": "captions", "wait_seconds": 30})
            lst = result_json(await c.call_tool("list_transcripts", {}))
            assert len(lst["transcripts"]) == 1
            jobs = result_json(await c.call_tool("list_jobs", {}))
            assert jobs["jobs"]

    run(go())
