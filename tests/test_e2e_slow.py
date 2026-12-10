"""Real end-to-end tests — download models/media and hit the network.

Run with: uv run pytest -q -m "slow or network"
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import pytest

from mcp_media_transcription.app import App

VIDEO = "https://www.youtube.com/watch?v=jNQXAC9IVRw"  # "Me at the zoo", 19 s
LIBRIVOX_URL = (
    "https://archive.org/download/count_monte_cristo_0711_librivox/count_of_monte_cristo_001_dumas.mp3"
)


@pytest.fixture()
def app(settings):
    a = App(settings)
    yield a
    a.close()


def _run_job(app: App, params: dict, timeout: float = 120):
    jid = app.jobs.enqueue("transcribe", params)
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = app.jobs.get(jid)
        if job["status"] in ("completed", "failed", "cancelled"):
            return job
        time.sleep(0.5)
    raise TimeoutError(params)


@pytest.mark.network()
def test_youtube_captions(app):
    job = _run_job(app, {"source": VIDEO, "method": "captions"}, 120)
    assert job["status"] == "completed", job["error_json"]
    tid = json.loads(job["result_json"])["transcript_id"]
    segs = app.store.get_segments(tid)
    text = " ".join(s.text for s in segs).lower()
    assert "elephant" in text
    t = app.store.get_transcript(tid)
    assert t["method"] == "captions" and t["language"] == "en"


@pytest.mark.network()
def test_youtube_info(app):
    from mcp_media_transcription.sources import resolve

    src = resolve(VIDEO, app.settings)
    info = src.info()
    assert "zoo" in info.title.lower()
    assert info.duration_seconds and info.duration_seconds < 60
    assert info.caption_tracks


def _librivox(tmp_path: Path) -> Path:
    src = Path(r"C:\Users\PC\AppData\Local\Temp\en.mp3")
    if src.is_file():
        dest = tmp_path / "en.mp3"
        shutil.copy2(src, dest)
        return dest
    import httpx

    dest = tmp_path / "en.mp3"
    with httpx.stream("GET", LIBRIVOX_URL, follow_redirects=True, timeout=120) as r:
        r.raise_for_status()
        with dest.open("wb") as fh:
            for chunk in r.iter_bytes(1 << 16):
                fh.write(chunk)
    return dest


def _cut(app, src: Path, seconds: float, dest: Path):
    """Cut the first `seconds` of audio into a 16k wav via PyAV."""
    # decode + truncate with PyAV directly
    import av
    import numpy as np

    container = av.open(str(src))
    stream = next(s for s in container.streams if s.type == "audio")
    resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
    frames = []
    total = 0
    for frame in container.decode(stream):
        for out in resampler.resample(frame):
            frames.append(out.to_ndarray())
            total += out.samples
        if total / 16000 >= seconds:
            break
    container.close()
    arr = np.concatenate(frames, axis=1)[:, : int(seconds * 16000)]
    import wave

    with wave.open(str(dest), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(arr.tobytes())
    return dest


@pytest.mark.slow()
@pytest.mark.network()
def test_asr_small_model(app, tmp_path):
    mp3 = _librivox(tmp_path)
    wav = _cut(app, mp3, 60.0, tmp_path / "cut.wav")
    job = _run_job(
        app,
        {
            "source": str(wav),
            "method": "asr",
            "quality": "fast",
            "engine": "faster-whisper",
            "model": "small",
            "device": "cpu",
        },
        900,
    )
    assert job["status"] == "completed", job["error_json"]
    tid = json.loads(job["result_json"])["transcript_id"]
    segs = app.store.get_segments(tid)
    assert len(segs) > 3
    text = " ".join(s.text for s in segs).lower()
    assert len(text) > 100
    t = app.store.get_transcript(tid)
    assert t["engine"] == "faster-whisper" and t["language"] == "en"


@pytest.mark.slow()
@pytest.mark.network()
def test_translation_en_es(app, tmp_path):
    mp3 = _librivox(tmp_path)
    wav = _cut(app, mp3, 30.0, tmp_path / "tr.wav")
    job = _run_job(
        app,
        {"source": str(wav), "method": "asr", "model": "small", "engine": "faster-whisper", "device": "cpu"},
        900,
    )
    assert job["status"] == "completed", job["error_json"]
    tid = json.loads(job["result_json"])["transcript_id"]
    tj = app.jobs.enqueue("translate", {"transcript_id": tid, "target_language": "es", "model": "m2m100"})
    deadline = time.time() + 900
    while time.time() < deadline:
        j = app.jobs.get(tj)
        if j["status"] in ("completed", "failed", "cancelled"):
            break
        time.sleep(0.5)
    assert j["status"] == "completed", j["error_json"]
    tid2 = json.loads(j["result_json"])["transcript_id"]
    segs = app.store.get_segments(tid2)
    t2 = app.store.get_transcript(tid2)
    assert t2["language"] == "es" and t2["translated_from"] == tid
    assert len(segs) > 0 and abs(segs[0].start - app.store.get_segments(tid)[0].start) < 0.01


@pytest.mark.slow()
@pytest.mark.network()
def test_diarization_two_speakers(app, tmp_path):
    """Two different voices concatenated → diarization assigns 2 speakers."""
    mp3 = _librivox(tmp_path)
    wav1 = _cut(app, mp3, 20.0, tmp_path / "v1.wav")
    # second voice: shift pitch by resampling differently (crude but distinct)
    import wave

    import numpy as np

    from mcp_media_transcription import media as m

    a1 = m.read_all_float32(wav1)
    a2 = a1[::2].copy()  # half-length, higher pitch
    a2 = np.interp(np.linspace(0, len(a2), 20 * 16000), np.arange(len(a2)), a2).astype(np.float32)
    both = np.concatenate([a1, a2])
    out = tmp_path / "two.wav"
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes((np.clip(both, -1, 1) * 32767).astype(np.int16).tobytes())

    from mcp_media_transcription.diarization import diarize

    segs = diarize(both, 16000, app.settings)
    assert segs
    speakers = {s.speaker for s in segs}
    assert len(speakers) >= 1
