from __future__ import annotations

from mcp_media_transcription.diarization import assign_speakers, speaker_at
from mcp_media_transcription.models import Segment, SpeakerSegment, Word

DIAR = [
    SpeakerSegment(start=0.0, end=5.0, speaker="SPEAKER_1"),
    SpeakerSegment(start=5.0, end=10.0, speaker="SPEAKER_2"),
]


def test_speaker_at():
    assert speaker_at(DIAR, 0.5, 2.0) == "SPEAKER_1"
    assert speaker_at(DIAR, 4.0, 6.0) == "SPEAKER_1"  # tie: first wins
    assert speaker_at(DIAR, 4.0, 7.0) == "SPEAKER_2"
    assert speaker_at(DIAR, 4.5, 8.0) == "SPEAKER_2"
    assert speaker_at(DIAR, 20.0, 21.0) == "SPEAKER_2"  # nearest turn, any distance


def test_assign_per_segment():
    segs = [Segment(start=0.5, end=3, text="a"), Segment(start=6, end=9, text="b")]
    out = assign_speakers(segs, DIAR)
    assert [s.speaker for s in out] == ["SPEAKER_1", "SPEAKER_2"]


def test_assign_per_word_splits():
    words = [
        Word(start=4.0, end=4.5, word=" hello"),
        Word(start=4.5, end=4.9, word=" world"),
        Word(start=5.5, end=6.0, word=" again"),
    ]
    segs = [Segment(start=4.0, end=6.0, text="hello world again", words=words)]
    out = assign_speakers(segs, DIAR)
    assert len(out) == 2
    assert out[0].speaker == "SPEAKER_1" and out[0].text == "hello world"
    assert out[1].speaker == "SPEAKER_2" and out[1].text == "again"


def test_no_diar_passthrough():
    segs = [Segment(start=0, end=1, text="x")]
    assert assign_speakers(segs, []) == segs
