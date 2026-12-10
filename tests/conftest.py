from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

import pytest

from mcp_media_transcription.config import Settings
from mcp_media_transcription.models import (
    CaptionTrack,
    MediaEntry,
    MediaInfo,
    Segment,
)
from mcp_media_transcription.sources.base import CancelToken, ProgressFn
from mcp_media_transcription.storage import Store

SAMPLE_RATE = 16000


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    home = tmp_path / "home"
    home.mkdir()
    return Settings(home=home, allowed_dirs=[home, tmp_path], workers=1)


@pytest.fixture()
def store(settings: Settings) -> Store:
    return Store(settings.db_path)


def make_wav(path: Path, seconds: float = 1.0, freq: float = 440.0, silence: bool = False) -> Path:
    n = int(seconds * SAMPLE_RATE)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        frames = bytearray()
        for i in range(n):
            v = 0 if silence else int(12000 * math.sin(2 * math.pi * freq * i / SAMPLE_RATE))
            frames += struct.pack("<h", v)
        wf.writeframes(bytes(frames))
    return path


class FakeSource:
    """In-memory source for pipeline tests."""

    kind = "direct"

    def __init__(
        self,
        url: str = "https://example.com/audio.mp3",
        title: str = "Fake media",
        captions: list[Segment] | None = None,
        audio: Path | None = None,
        duration: float = 1.0,
    ) -> None:
        self.url = url
        self._captions = captions
        self._audio = audio
        self._title = title
        self._duration = duration

    def canonical_id(self) -> str:
        return "fake:" + self.url

    def info(self) -> MediaInfo:
        tracks = [CaptionTrack(language="en", kind="manual")] if self._captions else []
        return MediaInfo(
            source_kind="direct",
            source_id=self.canonical_id(),
            url=self.url,
            title=self._title,
            duration_seconds=self._duration,
            caption_tracks=tracks,
        )

    def is_collection(self) -> bool:
        return False

    def entries(self, limit: int, start: int = 0) -> list[MediaEntry]:
        return []

    def caption_tracks(self) -> list[CaptionTrack]:
        return self.info().caption_tracks

    def fetch_captions(self, track: CaptionTrack) -> list[Segment]:
        return self._captions or []

    def fetch_audio(self, dest_dir: Path, progress: ProgressFn, cancel: CancelToken) -> Path:
        assert self._audio is not None
        dest = dest_dir / self._audio.name
        dest.write_bytes(self._audio.read_bytes())
        return dest


class FakeEngine:
    """Scriptable ASR engine for window tests."""

    name = "fake"

    def __init__(self, script=None) -> None:
        # script(offset, span) -> list[Segment] (relative to audio start = offset already added)
        self.script = script
        self.loaded_with = None
        self.calls: list[float] = []

    def load(self, model, device, compute_type) -> None:
        self.loaded_with = (model, device, compute_type)

    def unload(self) -> None:
        pass

    def transcribe_window(self, audio, *, offset, language, initial_prompt, word_timestamps, cancel):
        from mcp_media_transcription.engines.base import WindowResult

        self.calls.append(offset)
        cancel.throw_if_cancelled()
        if self.script:
            segs = self.script(offset)
        else:
            segs = [Segment(start=offset, end=offset + 1.0, text=f"seg at {offset}")]
        return WindowResult(segments=segs, language=language or "en", language_probability=0.9)
