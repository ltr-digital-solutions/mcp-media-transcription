from __future__ import annotations

from pathlib import Path

import av
import numpy as np
import pytest
from conftest import make_wav

from mcp_media_transcription import media
from mcp_media_transcription.errors import MediaDecodeError


def _encode(
    path: Path,
    codec: str,
    seconds: float = 0.5,
    container: str | None = None,
    with_video: bool = False,
    rate: int = 44100,
) -> Path:
    """Generate a small audio file with PyAV."""
    n = int(seconds * rate)
    t = np.arange(n) / rate
    samples = (np.sin(2 * np.pi * 440 * t) * 0.3).astype(np.float32)
    fmt = "flt"
    if codec == "libopus":
        fmt = "s16"
        samples = (samples * 32767).astype(np.int16)
    container_obj = av.open(str(path), "w", format=container)
    try:
        stream = container_obj.add_stream(codec, rate=rate)
        layout = "mono"
        stream.layout = layout
        if with_video:
            vs = container_obj.add_stream("mpeg4", rate=24)
            vs.width, vs.height = 64, 64
            vs.pix_fmt = "yuv420p"
            for i in range(3):
                frame = av.VideoFrame(64, 64, "yuv420p")
                frame.pts = i
                for pkt in vs.encode(frame):
                    container_obj.mux(pkt)
            for pkt in vs.encode(None):
                container_obj.mux(pkt)
        frame = av.AudioFrame.from_ndarray(samples.reshape(1, -1), format=fmt, layout=layout)
        frame.sample_rate = rate
        for pkt in stream.encode(frame):
            container_obj.mux(pkt)
        for pkt in stream.encode(None):
            container_obj.mux(pkt)
    finally:
        container_obj.close()
    return path


def test_probe_wav(tmp_path):
    wav = make_wav(tmp_path / "a.wav", seconds=2.0)
    p = media.probe(wav)
    assert p.has_audio and abs(p.duration - 2.0) < 0.1 and p.audio_codec


def test_probe_and_convert_mp3(tmp_path):
    mp3 = _encode(tmp_path / "a.mp3", "mp3", 0.5)
    p = media.probe(mp3)
    assert p.has_audio
    wav = tmp_path / "out.wav"
    secs = media.to_wav(mp3, wav)
    assert 0.4 < secs < 0.7
    r = media.WavWindowReader(wav)
    try:
        assert abs(r.duration - secs) < 0.01
        w = r.window(0.1, 0.2)
        assert w.dtype == np.float32 and len(w) == 3200
        assert np.abs(w).max() < 1.0
    finally:
        r.close()


def test_convert_m4a_ogg(tmp_path):
    for codec, name, rate in (("aac", "a.m4a", 44100), ("libopus", "a.ogg", 48000)):
        src = _encode(tmp_path / name, codec, 0.5, rate=rate)
        wav = tmp_path / f"{name}.wav"
        secs = media.to_wav(src, wav)
        assert secs > 0.3


def test_no_audio_stream(tmp_path):
    # a media file without audio must raise media_error
    v = av.open(str(tmp_path / "v.mp4"), "w")
    vs = v.add_stream("mpeg4", rate=24)
    vs.width, vs.height, vs.pix_fmt = 64, 64, "yuv420p"
    for pkt in vs.encode(av.VideoFrame(64, 64, "yuv420p")):
        v.mux(pkt)
    for pkt in vs.encode(None):
        v.mux(pkt)
    v.close()
    with pytest.raises(MediaDecodeError):
        media.to_wav(tmp_path / "v.mp4", tmp_path / "v.wav")


def test_corrupt_file(tmp_path):
    bad = tmp_path / "bad.mp3"
    bad.write_bytes(b"not a media file")
    with pytest.raises(MediaDecodeError):
        media.probe(bad)


def test_read_all_float32(tmp_path):
    wav = make_wav(tmp_path / "b.wav", seconds=1.0)
    data = media.read_all_float32(wav)
    assert data.dtype == np.float32 and len(data) == 16000
