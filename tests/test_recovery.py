from __future__ import annotations

import time

from conftest import FakeEngine, FakeSource, make_wav

from mcp_media_transcription.jobs import JobManager
from mcp_media_transcription.models import Segment
from mcp_media_transcription.pipeline import run_transcribe


def test_crash_requeue_and_resume(store, settings, tmp_path, monkeypatch):
    """A job whose worker died mid-ASR is requeued and resumes from checkpoint."""
    wav = make_wav(tmp_path / "talk.wav", seconds=8.0)
    settings.asr_window_seconds = 3
    settings.keep_audio = True

    fake_source = FakeSource(url="https://x/v.mp4", audio=wav, duration=8.0)
    monkeypatch.setattr("mcp_media_transcription.pipeline.resolve", lambda s, cfg: fake_source)

    eng = FakeEngine(lambda off: [Segment(start=off, end=off + 1.0, text=f"seg {off}")])
    monkeypatch.setattr(
        "mcp_media_transcription.engines.acquire_engine",
        lambda *a, **k: eng,
    )
    monkeypatch.setattr("mcp_media_transcription.engines.release_engine", lambda *a, **k: None)
    monkeypatch.setattr("mcp_media_transcription.hardware.plan_asr", lambda *a, **kw: _plan())
    monkeypatch.setattr("mcp_media_transcription.components.ensure_engine", lambda *a, **k: True)

    store.conn().execute(
        "INSERT INTO jobs (id, kind, status, stage, params_json, "
        "created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
        (
            "job_crash",
            "transcribe",
            "running",
            "transcribing",
            '{"source": "https://x/v.mp4", "method": "asr"}',
            time.time() - 200,
            time.time() - 200,
        ),
    ) and "job_crash"
    # simulate partial progress then a crash: 2 committed segments, stale heartbeat
    store.append_job_segments(
        "job_crash",
        [Segment(start=0.0, end=1.0, text="seg 0"), Segment(start=1.0, end=2.0, text="seg 1")],
        0,
    )
    store.conn().execute(
        "UPDATE jobs SET heartbeat_at=?, worker_id='dead' WHERE id=?",
        (time.time() - 200, "job_crash"),
    )
    store.conn().commit()

    jm = JobManager(store, settings, handlers={"transcribe": run_transcribe}, stale_after=0.1)
    try:
        # sweeper requeues; a worker claims and resumes
        deadline = time.time() + 30
        while time.time() < deadline:
            jm.sweep_once()
            job = jm.get("job_crash")
            if job["status"] == "completed":
                break
            time.sleep(0.25)
        job = jm.get("job_crash")
        assert job["status"] == "completed", job.get("error_json") or job.get("message")
        import json

        tid = json.loads(job["result_json"])["transcript_id"]
        segs = store.get_segments(tid)
        texts = [s.text for s in segs]
        assert texts[0] == "seg 0" and texts[1] == "seg 1"
        assert len(texts) == len(set(texts))  # no duplicates from restart
    finally:
        jm.stop()


def _plan():
    from mcp_media_transcription.hardware import AsrPlan

    return AsrPlan(engine="fake", model="fake-model", device="cpu", compute_type=None)
