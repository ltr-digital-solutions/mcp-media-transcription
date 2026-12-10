from __future__ import annotations

import json

from conftest import FakeEngine, FakeSource, make_wav

from mcp_media_transcription.jobs import JobManager
from mcp_media_transcription.models import CaptionTrack, Segment
from mcp_media_transcription.pipeline import _choose_track, run_collection, run_transcribe


def _jm(store, settings):
    handlers = {"transcribe": run_transcribe, "collection": run_collection}
    return JobManager(store, settings, handlers=handlers)


def test_captions_pipeline(store, settings, monkeypatch):
    src = FakeSource(captions=[Segment(start=0, end=1, text="hello captions")])
    monkeypatch.setattr("mcp_media_transcription.pipeline.resolve", lambda s, c: src)
    jm = _jm(store, settings)
    jid = jm.enqueue("transcribe", {"source": "https://x", "method": "captions"})
    job = jm.wait(jid, 10)
    assert job["status"] == "completed"
    tid = json.loads(job["result_json"])["transcript_id"]
    segs = store.get_segments(tid)
    assert segs[0].text == "hello captions"
    jm.stop()


def test_captions_method_fails_without_tracks(store, settings, monkeypatch):
    src = FakeSource(captions=None)
    monkeypatch.setattr("mcp_media_transcription.pipeline.resolve", lambda s, c: src)
    jm = _jm(store, settings)
    jid = jm.enqueue("transcribe", {"source": "https://x", "method": "captions"})
    job = jm.wait(jid, 10)
    assert job["status"] == "failed"
    assert json.loads(job["error_json"])["code"] == "no_captions"
    jm.stop()


def test_asr_pipeline(store, settings, tmp_path, monkeypatch):
    wav = make_wav(tmp_path / "in.wav", seconds=2.0)
    src = FakeSource(audio=wav, duration=2.0)
    monkeypatch.setattr("mcp_media_transcription.pipeline.resolve", lambda s, c: src)
    eng = FakeEngine(lambda off: [Segment(start=off, end=off + 1, text=f"asr {off}")])
    monkeypatch.setattr("mcp_media_transcription.engines.acquire_engine", lambda *a, **k: eng)
    monkeypatch.setattr("mcp_media_transcription.engines.release_engine", lambda *a, **k: None)
    from mcp_media_transcription.hardware import AsrPlan

    monkeypatch.setattr(
        "mcp_media_transcription.hardware.plan_asr",
        lambda *a, **k: AsrPlan(engine="fake", model="m", device="cpu"),
    )
    monkeypatch.setattr("mcp_media_transcription.components.ensure_engine", lambda *a, **k: True)
    jm = _jm(store, settings)
    jid = jm.enqueue("transcribe", {"source": "https://x", "method": "asr"})
    job = jm.wait(jid, 20)
    assert job["status"] == "completed", job.get("error_json")
    tid = json.loads(job["result_json"])["transcript_id"]
    assert store.get_segments(tid)
    jm.stop()


def test_collection_expands_children(store, settings, monkeypatch):
    from mcp_media_transcription.models import MediaEntry

    src = FakeSource()
    entries = [MediaEntry(index=i, title=f"e{i}", url=f"https://x/{i}") for i in range(3)]
    monkeypatch.setattr("mcp_media_transcription.pipeline.resolve", lambda s, c: src)
    monkeypatch.setattr(type(src), "is_collection", lambda self: True)
    monkeypatch.setattr(type(src), "entries", lambda self, limit, start=0: entries[start : start + limit])
    # children should fail (FakeSource can't fetch real entries as sources)
    monkeypatch.setattr(
        "mcp_media_transcription.pipeline.source_for_entry",
        lambda url, cfg, kind=None: FakeSource(url=url, captions=[Segment(start=0, end=1, text="x")]),
    )
    settings.workers = 2
    jm = _jm(store, settings)
    jid = jm.enqueue("collection", {"source": "https://x/feed", "limit": 3, "method": "captions"})
    job = jm.wait(jid, 20)
    assert job["status"] == "completed"
    children = store.conn().execute("SELECT * FROM jobs WHERE parent_id=?", (jid,)).fetchall()
    assert len(children) == 3
    assert all(c["status"] == "completed" for c in children)
    info = jm.job_info(jid)
    assert info.children_summary and info.children_summary.completed == 3
    jm.stop()


def test_choose_track():
    manual_en = CaptionTrack(language="en", kind="manual")
    manual_de = CaptionTrack(language="de", kind="manual")
    auto_en = CaptionTrack(language="en", kind="auto")
    assert _choose_track([manual_en, manual_de], None, True, "en") == manual_en
    assert _choose_track([manual_en, manual_de], "de", True, "en") == manual_en  # original first
    assert _choose_track([auto_en], None, True, "en") == auto_en
    assert _choose_track([auto_en], None, False, "en") is None
    assert _choose_track([manual_de], "fr", True, "de") == manual_de
