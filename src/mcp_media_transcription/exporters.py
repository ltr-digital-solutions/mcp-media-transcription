"""Transcript exporters: md, txt, json, srt, vtt.

Every format must contain each segment's text exactly once.
"""

from __future__ import annotations

import json

from .models import Segment, TranscriptSummary


def fmt_ts(seconds: float, sep: str = ".", always_hours: bool = True) -> str:
    ms = round(seconds * 1000)
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    if h or always_hours:
        return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"
    return f"{m:02d}:{s:02d}{sep}{ms:03d}"


def _line_prefix(seg: Segment, timestamps: bool, speakers: bool) -> str:
    out = ""
    if timestamps:
        out += f"[{fmt_ts(seg.start)}] "
    if speakers and seg.speaker:
        out += f"{seg.speaker}: "
    return out


def to_txt(segments: list[Segment], timestamps: bool = True, speakers: bool = True) -> str:
    lines = [_line_prefix(s, timestamps, speakers) + s.text for s in segments]
    return "\n".join(lines) + "\n"


def to_md(
    t: TranscriptSummary,
    segments: list[Segment],
    timestamps: bool = True,
    speakers: bool = True,
) -> str:
    out = [f"# {t.title or t.transcript_id}", ""]
    if t.source_url:
        out.append(f"Source: {t.source_url}")
    meta = [
        ("Transcript", t.transcript_id),
        ("Language", t.language),
        ("Method", t.method),
        ("Engine", t.engine),
        ("Model", t.model),
        ("Duration", f"{int(t.duration_seconds or 0)} s" if t.duration_seconds else None),
        ("Created", t.created_at),
    ]
    rows = [f"| {k} | {v} |" for k, v in meta if v]
    if rows:
        out += ["", "| Field | Value |", "| --- | --- |", *rows]
    out.append("")
    for seg in segments:
        if timestamps:
            prefix = f"**[{fmt_ts(seg.start)}]"
            if speakers and seg.speaker:
                prefix += f" {seg.speaker}:** "
            else:
                prefix += "** "
        elif speakers and seg.speaker:
            prefix = f"**{seg.speaker}:** "
        else:
            prefix = ""
        out.append(f"{prefix}{seg.text}")
        out.append("")
    return "\n".join(out)


def to_json(t: TranscriptSummary, segments: list[Segment]) -> str:
    return json.dumps(
        {
            "transcript": t.model_dump(),
            "segments": [s.model_dump() for s in segments],
        },
        ensure_ascii=False,
        indent=2,
    )


# ---- cue formats ----------------------------------------------------------

MAX_CUE_S = 7.0
MAX_LINE = 42
MAX_CUE_CHARS = 84  # 2 x 42


def _vtt_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _split_cues(seg: Segment) -> list[Segment]:
    """Split a segment into cues of <= MAX_CUE_S and <= MAX_CUE_CHARS, on word
    boundaries; word timings are used when available."""
    if seg.end - seg.start <= MAX_CUE_S and len(seg.text) <= MAX_CUE_CHARS:
        return [seg]
    if seg.words:
        cues: list[Segment] = []
        cur: Segment | None = None
        for w in seg.words:
            fits = (
                cur is not None
                and w.end - cur.start <= MAX_CUE_S
                and len(cur.text) + len(w.word) <= MAX_CUE_CHARS
            )
            if cur is None or not fits:
                if cur is not None:
                    cues.append(cur)
                cur = Segment(start=w.start, end=w.end, text=w.word.strip(), speaker=seg.speaker, words=[w])
            else:
                cur.end = w.end
                cur.text += w.word
                assert cur.words is not None
                cur.words.append(w)
        if cur is not None:
            cues.append(cur)
        return cues
    # no words: split on word boundaries, sharing the span proportionally
    words = seg.text.split()
    n = len(words)
    dur = seg.end - seg.start
    cues = []
    i = 0
    while i < n:
        j = i
        chars = 0
        while j < n:
            add = len(words[j]) + (1 if j > i else 0)
            over_chars = chars + add > MAX_CUE_CHARS
            over_time = dur * (j + 1 - i) / n > MAX_CUE_S
            if (over_chars or over_time) and j > i:
                break
            chars += add
            j += 1
        cues.append(
            Segment(
                start=seg.start + dur * i / n,
                end=seg.start + dur * j / n,
                text=" ".join(words[i:j]),
                speaker=seg.speaker,
            )
        )
        i = j
    return cues


def _wrap_lines(text: str) -> list[str]:
    words = text.split(" ")
    lines: list[str] = []
    cur = ""
    for w in words:
        if not cur:
            cur = w
        elif len(cur) + 1 + len(w) <= MAX_LINE:
            cur += " " + w
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _cues(segments: list[Segment]) -> list[tuple[float, float, str | None, str]]:
    return [
        (cue.start, cue.end, cue.speaker, cue.text.strip()) for seg in segments for cue in _split_cues(seg)
    ]


def to_srt(segments: list[Segment], speakers: bool = True) -> str:
    blocks = []
    for i, (start, end, speaker, text) in enumerate(_cues(segments), 1):
        body = (f"[{speaker}] " if speakers and speaker else "") + text
        blocks.append(f"{i}\n{fmt_ts(start, ',')} --> {fmt_ts(end, ',')}\n" + "\n".join(_wrap_lines(body)))
    return "\n\n".join(blocks) + "\n"


def to_vtt(segments: list[Segment], speakers: bool = True) -> str:
    blocks = []
    for start, end, speaker, text in _cues(segments):
        body = _vtt_escape(text)
        if speakers and speaker:
            body = f"<v {speaker}>{body}</v>"
        blocks.append(f"{fmt_ts(start)} --> {fmt_ts(end)}\n" + "\n".join(_wrap_lines(body)))
    return "WEBVTT\n\n" + "\n\n".join(blocks) + "\n"


def export(
    fmt: str,
    t: TranscriptSummary,
    segments: list[Segment],
    timestamps: bool = True,
    speakers: bool = True,
) -> str:
    if fmt == "txt":
        return to_txt(segments, timestamps, speakers)
    if fmt == "md":
        return to_md(t, segments, timestamps, speakers)
    if fmt == "json":
        return to_json(t, segments)
    if fmt == "srt":
        return to_srt(segments, speakers)
    if fmt == "vtt":
        return to_vtt(segments, speakers)
    from .errors import InvalidInput

    raise InvalidInput(f"Unknown export format: {fmt}")
