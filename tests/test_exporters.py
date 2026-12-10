from __future__ import annotations

import json

import pytest

from mcp_media_transcription import exporters
from mcp_media_transcription.models import Segment, TranscriptSummary, Word


def seg(i, start, end, text, speaker=None, words=None):
    return Segment(index=i, start=start, end=end, text=text, speaker=speaker, words=words)


SEGMENTS = [
    seg(0, 0.0, 2.5, "Hello there", "SPEAKER_1"),
    seg(1, 2.5, 5.0, "General Kenobi. You are a bold one.", "SPEAKER_2"),
    seg(2, 5.0, 9.0, "Kill him.", "SPEAKER_1"),
]


def summary():
    return TranscriptSummary(
        transcript_id="tr_x",
        title="Test",
        source_kind="youtube",
        source_url="https://youtu.be/x",
        language="en",
        method="asr",
        segment_count=3,
        word_count=10,
        char_count=50,
        speakers=["SPEAKER_1", "SPEAKER_2"],
    )


def texts_once(fmt, out, segments=SEGMENTS):
    import re

    flat = re.sub(r"\s+", " ", out)
    for s in segments:
        assert s.text in flat, f"{fmt} dropped segment: {s.text!r}"
        assert flat.count(s.text) == 1, f"{fmt} duplicated segment: {s.text!r}"


def test_txt():
    out = exporters.to_txt(SEGMENTS)
    texts_once("txt", out)
    assert "SPEAKER_1" in out


def test_md():
    out = exporters.to_md(summary(), SEGMENTS)
    texts_once("md", out)
    assert "**[00:00:02.500] SPEAKER_2:**" in out
    assert "Source: https://youtu.be/x" in out


def test_json():
    out = exporters.to_json(summary(), SEGMENTS)
    data = json.loads(out)
    assert len(data["segments"]) == 3
    texts_once("json", out)


def test_srt():
    out = exporters.to_srt(SEGMENTS)
    texts_once("srt", out)
    assert "00:00:02,500 --> 00:00:05,000" in out
    assert "[SPEAKER_1]" in out


def test_vtt():
    out = exporters.to_vtt(SEGMENTS)
    texts_once("vtt", out)
    assert out.startswith("WEBVTT")
    assert "00:00:02.500 --> 00:00:05.000" in out
    assert "<v SPEAKER_2>" in out


def test_long_segment_split_by_words():
    words = [Word(start=i * 1.0, end=i * 1.0 + 0.9, word=f"w{i} ", probability=0.9) for i in range(12)]
    s = seg(0, 0.0, 12.0, "".join(w.word for w in words).strip(), "SPEAKER_1", words)
    out = exporters.to_srt([s])
    assert "w0" in out and "w11" in out
    cues = [b for b in out.split("\n\n") if "-->" in b]
    assert len(cues) == 2  # 12 s → two ≤7 s cues


def test_long_segment_split_by_chars():
    s = seg(0, 0.0, 20.0, " ".join(f"word{i}" for i in range(40)))
    out = exporters.to_vtt([s])
    cues = [b for b in out.split("\n\n")[1:] if "-->" in b]
    assert len(cues) >= 3
    joined = " ".join(b.split("\n", 1)[1].replace("\n", " ") for b in cues)
    assert joined.split() == s.text.split()  # every word exactly once
    for b in cues:
        for line in b.split("\n")[1:]:
            assert len(line) <= 42


def test_vtt_escapes():
    s = seg(0, 0.0, 1.0, "a < b & c > d")
    out = exporters.to_vtt([s])
    assert "a &lt; b &amp; c &gt; d" in out


def test_export_dispatch_unknown():
    from mcp_media_transcription.errors import InvalidInput

    with pytest.raises(InvalidInput):
        exporters.export("pdf", summary(), SEGMENTS)
