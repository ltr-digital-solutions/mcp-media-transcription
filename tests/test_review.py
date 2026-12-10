"""Regression tests for the consolidated review fix-list."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import ClassVar

import pytest
from conftest import FakeEngine, FakeSource, make_wav

from mcp_media_transcription.errors import (
    AccessDenied,
    Cancelled,
    DownloadFailed,
    SourceNotFound,
)
from mcp_media_transcription.jobs import JobManager
from mcp_media_transcription.models import CaptionTrack, MediaEntry, Segment
from mcp_media_transcription.pipeline import run_collection, run_transcribe
from mcp_media_transcription.sources.youtube import collection_url
from mcp_media_transcription.sources.ytdlp import BOT_HINT, _map_error
from mcp_media_transcription.storage import request_key


def _jm(store, settings, workers=True):
    handlers = {"transcribe": run_transcribe, "collection": run_collection}
    return JobManager(store, settings, handlers=handlers, start_workers=workers)


# ----------------------------------------------------------- captions (2,3)


def test_choose_track_foreign_manual_rejected():
    from mcp_media_transcription.pipeline import _choose_track

    tracks = [CaptionTrack(language="de", kind="manual")]
    # spoken=en (info.language), only manual de, auto not accepted -> None
    assert _choose_track(tracks, None, accept_auto=False, original="en") is None


def test_choose_track_unknown_spoken_uses_auto():
    from mcp_media_transcription.pipeline import _choose_track

    tracks = [
        CaptionTrack(language="en", kind="auto"),
        CaptionTrack(language="de", kind="manual"),
    ]
    chosen = _choose_track(tracks, None, accept_auto=True, original=None)
    assert chosen is not None and chosen.kind == "auto" and chosen.language == "en"


def test_ytdlp_tracks_only_original(settings):
    from mcp_media_transcription.sources.youtube import YouTubeSource

    src = YouTubeSource("https://youtu.be/x", settings)
    src._json = lambda: {  # type: ignore[attr-defined]
        "language": "en",
        "automatic_captions": {"en-orig": [{"x": 1}], "de": [{"x": 1}], "fr": [{"x": 1}]},
        "subtitles": {},
    }
    tracks = src._ytdlp_tracks()
    assert [t.ref for t in tracks] == ["en-orig"]
    assert tracks[0].language == "en" and tracks[0].kind == "auto"


# ------------------------------------------------------- error mapping (12)


def test_error_mapping():
    err = _map_error("u", "ERROR: Sign in to confirm you're not a bot")
    assert isinstance(err, DownloadFailed) and err.hint == BOT_HINT
    err = _map_error("u", "ERROR: HTTP Error 404: Not Found")
    assert isinstance(err, SourceNotFound)
    err = _map_error("u", "ERROR: This video is not available in your country")
    assert isinstance(err, AccessDenied)
    err = _map_error("u", "Sign in to confirm your age")
    assert isinstance(err, AccessDenied)
    err = _map_error("u", "ERROR: [vimeo] 1084537: The web client only works when logged-in")
    assert isinstance(err, AccessDenied)
    err = _map_error("u", "some random extractor crash")
    assert isinstance(err, DownloadFailed)


# ---------------------------------------------------------------- URLs (15)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("https://www.youtube.com/@handle", "https://www.youtube.com/@handle/videos"),
        ("https://www.youtube.com/@handle/videos", "https://www.youtube.com/@handle/videos"),
        ("https://www.youtube.com/channel/UCabc", "https://www.youtube.com/channel/UCabc/videos"),
        ("https://www.youtube.com/c/name/", "https://www.youtube.com/c/name/videos"),
        ("https://www.youtube.com/user/u", "https://www.youtube.com/user/u/videos"),
        ("https://youtu.be/jNQXAC9IVRw", "https://youtu.be/jNQXAC9IVRw"),
    ],
)
def test_collection_url_videos_tab(raw, expected):
    assert collection_url(raw) == expected


# --------------------------------------------------- transactions (19)


def test_writes_leave_no_open_transaction(store, settings, tmp_path):
    conn = store.conn()
    jm = _jm(store, settings, workers=False)
    f = tmp_path / "blob.bin"
    f.write_bytes(b"x")
    jid = jm.enqueue("transcribe", {"source": "x"})

    calls = [
        lambda: jm.update_job(jid, progress=0.5),
        lambda: store.cache_put("k", f, 1),
        lambda: store.cache_get("k"),
        lambda: store.cache_touch("k"),
        lambda: store.cache_remove("k"),
        lambda: store.cache_prune(10, set()),
        lambda: store.delete_transcript("nope"),
    ]
    for call in calls:
        call()
        assert conn.in_transaction is False, call
    jm.stop()


# ------------------------------------------------- request_key cache (8)


def test_request_key_stored_and_hit(store, settings, monkeypatch):
    src = FakeSource(captions=[Segment(start=0, end=1, text="hi there")])
    monkeypatch.setattr("mcp_media_transcription.pipeline.resolve", lambda s, c: src)
    jm = _jm(store, settings)
    params = {"source": "https://x", "method": "captions", "language": "en"}
    jid = jm.enqueue("transcribe", params)
    job = jm.wait(jid, 10)
    assert job["status"] == "completed"
    tid = json.loads(job["result_json"])["transcript_id"]
    found = store.find_cached_transcript(request_key(src.canonical_id(), params))
    assert found and found["id"] == tid
    # job title is stored for get_job_status/list_jobs (25)
    assert json.loads(jm.get(jid)["params_json"])["title"] == "Fake media"
    jm.stop()


# ------------------------------------------- captions->ASR fallback (9c,10)


def _fake_asr(monkeypatch):
    eng = FakeEngine(lambda off: [Segment(start=off, end=off + 1, text=f"asr {off}")])
    monkeypatch.setattr("mcp_media_transcription.engines.acquire_engine", lambda *a, **k: eng)
    monkeypatch.setattr("mcp_media_transcription.engines.release_engine", lambda *a, **k: None)
    from mcp_media_transcription.hardware import AsrPlan

    monkeypatch.setattr(
        "mcp_media_transcription.hardware.plan_asr",
        lambda *a, **k: AsrPlan(engine="fake", model="m", device="cpu"),
    )
    monkeypatch.setattr("mcp_media_transcription.components.ensure_engine", lambda *a, **k: True)


def test_local_source_skips_captions_in_auto(store, settings, tmp_path, monkeypatch):
    wav = make_wav(tmp_path / "in.wav", seconds=2.0)
    src = FakeSource(audio=wav, captions=[Segment(start=0, end=1, text="sidecar")])
    src.kind = "local"
    monkeypatch.setattr("mcp_media_transcription.pipeline.resolve", lambda s, c: src)
    _fake_asr(monkeypatch)
    jm = _jm(store, settings)
    jid = jm.enqueue("transcribe", {"source": str(wav), "method": "auto"})
    job = jm.wait(jid, 20)
    assert job["status"] == "completed", job.get("error_json")
    tid = json.loads(job["result_json"])["transcript_id"]
    assert store.get_transcript(tid)["method"] == "asr"
    jm.stop()


def test_caption_failure_falls_back_to_asr(store, settings, tmp_path, monkeypatch):
    wav = make_wav(tmp_path / "in.wav", seconds=2.0)

    class FailCaps(FakeSource):
        def fetch_captions(self, track):
            raise DownloadFailed("blocked by site")

    src = FailCaps(audio=wav, captions=[Segment(start=0, end=1, text="x")])
    monkeypatch.setattr("mcp_media_transcription.pipeline.resolve", lambda s, c: src)
    _fake_asr(monkeypatch)
    jm = _jm(store, settings)
    jid = jm.enqueue("transcribe", {"source": "https://x", "method": "auto"})
    job = jm.wait(jid, 20)
    assert job["status"] == "completed", job.get("error_json")
    tid = json.loads(job["result_json"])["transcript_id"]
    assert store.get_transcript(tid)["method"] == "asr"
    jm.stop()


# -------------------------------------------------------- local files (9)


def test_local_source_id_and_bracket_sidecars(tmp_path, settings):
    from mcp_media_transcription.sources.local import LocalSource

    f = tmp_path / "clip [v1].mp3"
    f.write_bytes(b"\x00" * 1024)
    (tmp_path / "clip [v1].en.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", encoding="utf-8")
    src = LocalSource(f, settings)
    assert src.canonical_id() == src.canonical_id()  # cached
    tracks = src.caption_tracks()
    assert tracks and tracks[0].language == "en"


# ------------------------------------------------- graceful shutdown (22)


def test_stop_hands_running_job_back(store, settings):
    started = []

    def handler(ctx):
        started.append(ctx.job_id)
        while not ctx.cancel.is_cancelled():
            time.sleep(0.02)
        raise Cancelled("shutdown")

    jm = JobManager(store, settings, handlers={"transcribe": handler})
    jid = jm.enqueue("transcribe", {"source": "x"})
    deadline = time.time() + 10
    while not started and time.time() < deadline:
        time.sleep(0.02)
    assert started, "handler never ran"
    jm.stop()
    status = jm.get(jid)["status"]
    assert status in ("queued", "interrupted"), status


# ------------------------------------------------- collection resume (20)


class _FakeCollection(FakeSource):
    def is_collection(self) -> bool:
        return True

    def entries(self, limit: int, start: int = 0) -> list[MediaEntry]:
        return [MediaEntry(index=i, title=f"t{i}", url=f"https://x/{i}") for i in range(start, start + limit)]


def test_collection_resume_keeps_children(store, settings, monkeypatch):
    from types import SimpleNamespace

    src = _FakeCollection()
    monkeypatch.setattr("mcp_media_transcription.pipeline.resolve", lambda s, c: src)
    jm = _jm(store, settings, workers=False)
    parent = jm.enqueue("collection", {"source": "https://x", "limit": 2})
    ctx = SimpleNamespace(
        params=json.loads(jm.get(parent)["params_json"]),
        job_id=parent,
        set_stage=lambda *a: None,
        store=store,
        settings=settings,
        manager=jm,
    )
    run_collection(ctx)
    kids = store.conn().execute("SELECT id FROM jobs WHERE parent_id=?", (parent,)).fetchall()
    assert len(kids) == 2
    # a second expansion pass (resume) adds nothing
    res = run_collection(ctx)
    kids2 = store.conn().execute("SELECT id FROM jobs WHERE parent_id=?", (parent,)).fetchall()
    assert len(kids2) == 2 and res["child_jobs"] == [r["id"] for r in kids]
    jm.stop()


# ------------------------------------------------------- codex setup (38)


def test_setup_codex_idempotent(tmp_path, monkeypatch):
    from mcp_media_transcription import cli

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    cfg = tmp_path / ".codex" / "config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text('[profiles.default]\nmodel = "x"\n', encoding="utf-8")
    cli._setup_codex(["uvx", "--from", "pkg", "srv"])
    once = cfg.read_text(encoding="utf-8")
    cli._setup_codex(["uvx", "--from", "pkg", "srv"])
    twice = cfg.read_text(encoding="utf-8")
    assert once == twice
    assert once.count("[mcp_servers.media-transcription]") == 1
    assert '[profiles.default]\nmodel = "x"' in once


def test_setup_json_refuses_invalid(tmp_path, monkeypatch, capsys):
    from mcp_media_transcription import cli

    cfg = tmp_path / ".cursor" / "mcp.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("{invalid json", encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    rc = cli._setup_json_client("cursor", ["uvx"])
    assert rc == 1
    assert cfg.read_text(encoding="utf-8") == "{invalid json"


# ------------------------------------------- atomic completion (review A)


def test_completed_and_failed_are_atomic(store, settings):
    import threading

    def ok(ctx):
        return {"transcript_id": "t1"}

    def boom(ctx):
        raise DownloadFailed("nope")

    jm = JobManager(store, settings, handlers={"transcribe": ok, "boom": boom})
    bad: list[tuple[str, str]] = []
    stop = threading.Event()

    def reader():
        c = store.conn()
        while not stop.is_set():
            for r in c.execute("SELECT id, status, result_json, error_json FROM jobs"):
                if r["status"] == "completed" and not r["result_json"]:
                    bad.append((r["id"], "completed-no-result"))
                if r["status"] == "failed" and not r["error_json"]:
                    bad.append((r["id"], "failed-no-error"))
            time.sleep(0.001)

    rt = threading.Thread(target=reader, daemon=True)
    rt.start()
    jids = []
    for i in range(30):
        jids.append(jm.enqueue("transcribe" if i % 3 else "boom", {}))
    for jid in jids:
        jm.wait(jid, 20)
    jm.record_completed("transcribe", {}, {"transcript_id": "cached"})
    stop.set()
    rt.join(5)
    jm.stop()
    assert bad == []


def test_record_completed_never_queued(store, settings):
    jm = _jm(store, settings, workers=False)
    jid = jm.record_completed("transcribe", {"source": "x"}, {"transcript_id": "t", "cached": True})
    job = jm.get(jid)
    assert job["status"] == "completed" and job["result_json"] is not None
    assert job["stage"] == "done" and job["finished_at"] is not None
    jm.stop()


# ---------------------------------------------- JSON vs stderr (review B)


def test_json_dump_ignores_stderr_warnings(monkeypatch, settings):
    import sys

    code = "; ".join(
        [
            "import sys, json",
            "sys.stderr.write(" + repr("WARNING: noisy" + chr(10)) + ")",
            "sys.stdout.write(json.dumps({'id': 'vid123', 'title': 'T'}))",
        ]
    )
    monkeypatch.setattr(
        "mcp_media_transcription.sources.ytdlp._base_cmd",
        lambda s: [sys.executable, "-c", code],
    )
    from mcp_media_transcription.sources import ytdlp

    data = ytdlp.dump_single(settings, "https://youtu.be/vid123")
    assert data["id"] == "vid123"


# ---------------------------------------------- engine eviction (in-use)


def test_evict_idle_skips_in_use_engines(settings, monkeypatch):
    from conftest import FakeEngine

    import mcp_media_transcription.engines as engines

    eng = FakeEngine()
    monkeypatch.setattr(engines, "get_engine", lambda *a, **k: eng)
    monkeypatch.setattr(FakeEngine, "load", lambda self, *a, **k: setattr(self, "_loaded", True))
    unloaded = []
    monkeypatch.setattr(FakeEngine, "unload", lambda self: unloaded.append(1))

    got = engines.acquire_engine("fake", "m", "cpu", None, settings)
    assert got is eng
    # simulate >IDLE_UNLOAD_S since acquire while still in use
    for v in engines._cache.values():
        v.last_used -= engines.IDLE_UNLOAD_S + 1
    engines.evict_idle()
    assert not unloaded, "in-use engine was evicted mid-job"
    engines.release_engine("fake", "m", "cpu", None)
    for v in engines._cache.values():
        v.last_used -= engines.IDLE_UNLOAD_S + 1
    engines.evict_idle()
    assert unloaded == [1], "idle engine was not evicted after release"


def test_sniff_application_ogg_is_direct(monkeypatch, settings):
    import contextlib

    import mcp_media_transcription.sources as sources

    class R:
        status_code = 200
        headers: ClassVar[dict] = {"content-type": "application/ogg"}

        def iter_bytes(self, n):
            yield b"OggS" * 100

    @contextlib.contextmanager
    def fake_get(*a, **k):
        yield R(), "https://upload.wikimedia.org/f.ogg"

    monkeypatch.setattr("mcp_media_transcription.sources.http.stream_get", fake_get)
    kind, _url, feed = sources._sniff("https://upload.wikimedia.org/f.ogg", settings)
    assert kind == "direct" and feed is None


def test_job_info_survives_interrupted_stage(store, settings):
    jm = _jm(store, settings, workers=False)
    jid = jm.enqueue("transcribe", {"source": "x"})
    jm.update_job(jid, status="interrupted", stage="interrupted", message="shutdown")
    info = jm.job_info(jid)
    assert info.status == "interrupted" and info.stage == "interrupted"
    jm.stop()


def test_merge_noise_clusters():
    from mcp_media_transcription.diarization import _merge_noise_clusters

    # 1000 s of speaker 1 + 1000 s of speaker 2 + 5 s noise blips of 3
    turns = (
        [(i * 10.0, i * 10.0 + 10.0, 1) for i in range(100)]
        + [(1000.0 + i * 10.0, 1000.0 + i * 10.0 + 10.0, 2) for i in range(100)]
        + [(500.0, 502.0, 3), (1500.0, 1503.0, 3)]
    )
    out = _merge_noise_clusters(turns)
    speakers = {spk for _, _, spk in out}
    assert speakers == {1, 2}
    # blip at 500 goes to the nearest real turn (speaker 1 region)
    assert (500.0, 502.0, 1) in out
    assert (1500.0, 1503.0, 2) in out


def test_merge_noise_clusters_all_noise_kept():
    from mcp_media_transcription.diarization import _merge_noise_clusters

    turns = [(0.0, 1.0, 1), (2.0, 3.0, 2)]
    assert _merge_noise_clusters(turns) == turns
