from __future__ import annotations

from mcp_media_transcription.captions import (
    normalize_segments,
    parse_json3,
    parse_srt,
    parse_timestamp,
    parse_vtt,
)
from mcp_media_transcription.models import Segment


def test_json3():
    data = {
        "events": [
            {"tStartMs": 1000, "dDurationMs": 2000, "segs": [{"utf8": "Hello "}, {"utf8": "world"}]},
            {"tStartMs": 3000, "tOffsetMs": 5, "dDurationMs": 1000, "segs": [{"utf8": "next &amp; more"}]},
            {"tStartMs": 4000, "dDurationMs": 500, "segs": [{"utf8": "   "}]},
        ]
    }
    segs = parse_json3(__import__("json").dumps(data))
    assert len(segs) == 2
    assert segs[0].start == 1.0 and segs[0].end == 3.0 and segs[0].text == "Hello world"
    assert segs[1].start == 3.005 and segs[1].text == "next & more"


def test_vtt_rollover_and_tags():
    # YouTube auto-caption shape: inline timestamp tags => rolling dedupe
    vtt = """WEBVTT

00:00:01.000 --> 00:00:03.000
hello <00:00:01.500>world

00:00:03.000 --> 00:00:05.000
hello world
and more

00:00:05.000 --> 00:00:07.000
and more
final bit
"""
    segs = parse_vtt(vtt)
    texts = [s.text for s in segs]
    # each spoken line appears exactly once, in order
    assert texts == ["hello world", "and more", "final bit"]
    assert segs[0].start == 1.0


def test_vtt_plain_never_deduped():
    vtt = """WEBVTT

00:00:01.000 --> 00:00:03.000
<b>different</b> line &amp; entities

00:00:03.000 --> 00:00:05.000
same

00:00:05.000 --> 00:00:07.000
same
"""
    segs = parse_vtt(vtt)
    assert [s.text for s in segs] == ["different line & entities", "same", "same"]


def test_srt():
    srt = """1
00:00:01,000 --> 00:00:02,500
First line
second row

2
00:00:03,000 --> 00:00:04,000
[Music]
"""
    segs = parse_srt(srt)
    assert len(segs) == 2
    assert segs[0].text == "First line second row"
    assert segs[0].end == 2.5
    # bracketed sound tags are kept — faithful transcript
    assert segs[1].text == "[Music]"


def test_normalize_no_drift():
    # overlapping cues (transcript-API/auto-caption shape): starts are kept
    # as published and ends clamped to the next start — no cumulative drift
    segs = [Segment(start=i, end=i + 4, text=f"cue{i}") for i in range(100)]
    out = normalize_segments(segs)
    assert [s.start for s in out] == [float(i) for i in range(100)]
    assert all(s.end == s.start + 1 for s in out[:-1])


def test_normalize():
    segs = [
        Segment(start=1, end=2, text="  spaced  "),
        Segment(start=1.5, end=1.4, text="reversed"),
        Segment(start=2, end=3, text="   "),
    ]
    out = normalize_segments(segs)
    assert [s.text for s in out] == ["spaced", "reversed"]
    # starts kept as published; overlap clamped to the next cue's start
    assert out[0].start == 1.0 and out[0].end == 1.5
    assert out[1].start == 1.5 and out[1].end == 1.51
    assert [s.index for s in out] == [0, 1]


def test_parse_timestamp():
    assert parse_timestamp("01:02:03.500") == 3723.5
    assert parse_timestamp("02:03,250") == 123.25
