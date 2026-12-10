from __future__ import annotations

import pytest
from conftest import FakeEngine, make_wav

from mcp_media_transcription.errors import Cancelled
from mcp_media_transcription.jobs import JobContext, JobManager
from mcp_media_transcription.models import Segment
from mcp_media_transcription.pipeline import _transcribe_windows


def _ctx(manager, job_id):
    return JobContext(manager, manager.get(job_id))


def _manager(store, settings):
    return JobManager(store, settings, handlers={}, start_workers=False)


def test_windowed_commit_and_resume(store, settings, tmp_path):
    wav = make_wav(tmp_path / "a.wav", seconds=45.0)
    settings.asr_window_seconds = 4  # window=4 s + lookahead=30 s
    jm = _manager(store, settings)
    jid = jm.enqueue("transcribe", {"source": str(wav)})
    ctx = _ctx(jm, jid)

    # engine produces one segment in the window and one in the lookahead
    def script(offset):
        return [
            Segment(start=offset + 1.0, end=offset + 2.0, text=f"inside {offset}"),
            Segment(start=offset + 3.5, end=offset + 3.9, text=f"edge {offset}"),
            Segment(start=offset + 4.5, end=offset + 5.0, text=f"lookahead {offset}"),
        ]

    eng = FakeEngine(script)
    segs, lang, _prob = _transcribe_windows(ctx, wav, eng, "en", {})
    assert lang == "en"
    texts = [s.text for s in segs]
    # lookahead segments must never be committed twice
    assert len(texts) == len(set(texts)), texts
    assert store.job_segments(jid)

    # subsequent windows resume at the last committed segment end
    assert eng.calls[0] == 0.0
    assert eng.calls[1] == 3.9


def test_window_cancel(store, settings, tmp_path):
    wav = make_wav(tmp_path / "b.wav", seconds=10.0)
    settings.asr_window_seconds = 4
    jm = _manager(store, settings)
    jid = jm.enqueue("transcribe", {"source": str(wav)})
    ctx = _ctx(jm, jid)
    ctx.cancel.cancel()
    with pytest.raises(Cancelled):
        _transcribe_windows(ctx, wav, FakeEngine(), None, {})


def test_resume_uses_checkpoints(store, settings, tmp_path):
    wav = make_wav(tmp_path / "c.wav", seconds=8.0)
    settings.asr_window_seconds = 3
    jm = _manager(store, settings)
    jid = jm.enqueue("transcribe", {"source": str(wav)})
    ctx = _ctx(jm, jid)

    # seed two checkpoint segments as if a previous run produced them
    store.append_job_segments(
        jid,
        [Segment(start=0.5, end=1.5, text="a"), Segment(start=1.5, end=2.5, text="b")],
        0,
    )
    eng = FakeEngine(lambda off: [Segment(start=off, end=off + 1.0, text=f"s{off}")])
    segs, _, _ = _transcribe_windows(ctx, wav, eng, "en", {})
    assert segs[0].text == "a" and segs[1].text == "b"
    assert eng.calls[0] == 2.5  # resumed at last committed end, not 0
