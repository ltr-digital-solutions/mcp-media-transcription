"""Caption parsing (json3, WebVTT, SRT) and segment normalisation.

Faithfulness rule: caption text is kept exactly as published — including
bracketed sound tags like "[Music]" — only whitespace is normalised and
truly empty cues are dropped.
"""

from __future__ import annotations

import html
import json
import re

from .models import Segment

_VTT_TS = re.compile(
    r"(\d{1,2}:)?(\d{1,2}):(\d{2})[.,](\d{3})\s*-->\s*"
    r"(\d{1,2}:)?(\d{1,2}):(\d{2})[.,](\d{3})"
)
_VTT_TAG = re.compile(r"</?[a-zA-Z][^>]*>")
_VTT_INLINE_TS = re.compile(r"<\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3}>")
_WS = re.compile(r"[ \t\r\f\v]+")


def parse_timestamp(ts: str) -> float:
    """Parse 'HH:MM:SS.mmm' / 'MM:SS,mmm' style timestamps to seconds."""
    total = 0.0
    for p in ts.strip().replace(",", ".").split(":"):
        total = total * 60 + float(p)
    return total


def parse_json3(data: str | bytes) -> list[Segment]:
    """YouTube json3 captions: events[].segs[] with tStartMs/tOffsetMs."""
    doc = json.loads(data)
    segments: list[Segment] = []
    for ev in doc.get("events", []):
        segs = ev.get("segs")
        if not segs:
            continue
        start_ms = ev.get("tStartMs", 0) + ev.get("tOffsetMs", 0)
        dur = ev.get("dDurationMs") or 0
        text = "".join(s.get("utf8", "") for s in segs)
        text = _clean(text)
        if not text:
            continue
        segments.append(Segment(start=start_ms / 1000.0, end=(start_ms + dur) / 1000.0, text=text))
    return segments


def _clean(text: str) -> str:
    text = html.unescape(text)
    text = text.replace("\n", " ")
    text = _WS.sub(" ", text).strip()
    return text


def _iter_vtt_blocks(data: str) -> list[tuple[tuple[float, float], list[str]]]:
    blocks: list[tuple[tuple[float, float], list[str]]] = []
    cur_times: tuple[float, float] | None = None
    cur_lines: list[str] = []
    for raw in data.splitlines():
        line = raw.rstrip("\n")
        if "-->" in line:
            m = _VTT_TS.search(line)
            if m:
                g = m.groups()

                # groups: h1,m1,s1,ms1, h2,m2,s2,ms2 where h optional
                def t(h: str | None, m2: str, s2: str, ms: str) -> float:
                    hh = int(h.rstrip(":")) if h else 0
                    return hh * 3600 + int(m2) * 60 + int(s2) + int(ms) / 1000

                start = t(g[0], g[1], g[2], g[3])
                end = t(g[4], g[5], g[6], g[7])
                cur_times = (start, end)
                cur_lines = []
                continue
        if not line.strip():
            if cur_times is not None:
                blocks.append((cur_times, cur_lines))
                cur_times = None
            continue
        if cur_times is not None:
            cur_lines.append(line)
    if cur_times is not None:
        blocks.append((cur_times, cur_lines))
    return blocks


def parse_vtt(data: str | bytes) -> list[Segment]:
    """WebVTT. Inline timestamp tags and markup are stripped.

    When the file contains inline timestamp tags (`<00:00:01.000>` — the
    signature of YouTube auto captions, whose cues roll previous lines
    forward), line-based dedupe is applied: a line identical to one of the
    last 3 emitted lines is dropped, and cues left empty are dropped.
    Plain VTTs are never deduplicated.
    """
    if isinstance(data, bytes):
        data = data.decode("utf-8", errors="replace")
    rolling = bool(_VTT_INLINE_TS.search(data))
    segments: list[Segment] = []
    recent: list[str] = []
    for (start, end), lines in _iter_vtt_blocks(data):
        lines = [_clean(_VTT_TAG.sub("", _VTT_INLINE_TS.sub("", line))) for line in lines]
        lines = [line for line in lines if line]
        if rolling:
            kept = [line for line in lines if line not in recent[-3:]]
            if not kept:
                continue
            recent.extend(kept)
            recent = recent[-8:]
            text = " ".join(kept)
        else:
            if not lines:
                continue
            text = " ".join(lines)
        segments.append(Segment(start=start, end=end, text=text))
    return segments


def parse_srt(data: str | bytes) -> list[Segment]:
    if isinstance(data, bytes):
        data = data.decode("utf-8-sig", errors="replace")
    segments: list[Segment] = []
    for (start, end), lines in _iter_vtt_blocks(data):
        text = _clean(" ".join(lines))
        if text:
            segments.append(Segment(start=start, end=end, text=text))
    return segments


def parse_caption_file(path_text: str, fmt: str) -> list[Segment]:
    fmt = fmt.lower()
    if fmt in ("json3", "srv3"):
        return parse_json3(path_text)
    if fmt in ("vtt", "webvtt"):
        return parse_vtt(path_text)
    if fmt in ("srt",):
        return parse_srt(path_text)
    # try json then srt/vtt by sniffing
    stripped = path_text.lstrip()
    if stripped.startswith("{"):
        return parse_json3(path_text)
    if "-->" in path_text:
        return parse_vtt(path_text)
    return parse_srt(path_text)


def normalize_segments(segments: list[Segment]) -> list[Segment]:
    """Trim, drop empties, stable-sort by start, keep published starts.

    Overlaps are trimmed by clamping each end to the next cue's start when
    that start is later — caption durations (YouTube auto captions,
    transcript-API snippets) routinely overlap the next cue, and pushing
    `start` forward would make timestamps drift cumulatively.
    """
    segs = sorted((s for s in segments if s.text.strip()), key=lambda s: s.start)
    out: list[Segment] = []
    for i, s in enumerate(segs):
        start = max(s.start, 0.0)
        end = max(s.end, 0.0)
        if i + 1 < len(segs) and segs[i + 1].start > start:
            end = min(end, segs[i + 1].start)
        end = max(end, start + 0.01)
        out.append(
            Segment(
                index=len(out),
                start=start,
                end=end,
                text=s.text.strip(),
                speaker=s.speaker,
                words=s.words,
                avg_logprob=s.avg_logprob,
            )
        )
    return out
