"""Media probing and conversion to 16 kHz mono WAV via PyAV.

PyAV and numpy are imported lazily: they belong to the optional `engine`
extra and are installed on demand by components.ensure_engine().
"""

from __future__ import annotations

import contextlib
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .errors import Cancelled, MediaDecodeError

if TYPE_CHECKING:
    import numpy as np

SAMPLE_RATE = 16000
ProgressFn = Callable[[float, float], None]  # (processed_seconds, total_seconds)


@dataclass
class Probe:
    duration: float | None
    has_audio: bool
    audio_codec: str | None
    has_video: bool
    title: str | None
    metadata: dict[str, str]


def probe(path: Path) -> Probe:
    import av

    try:
        container = av.open(str(path))
    except Exception as exc:
        raise MediaDecodeError(f"Cannot open media file: {path} ({exc})") from exc
    try:
        audio = next((s for s in container.streams if s.type == "audio"), None)
        video = next((s for s in container.streams if s.type == "video"), None)
        duration = None
        if container.duration is not None:
            duration = container.duration / 1_000_000
        elif audio is not None and audio.duration is not None and audio.time_base:
            duration = float(audio.duration * audio.time_base)
        meta = dict(container.metadata or {})
        return Probe(
            duration=duration,
            has_audio=audio is not None,
            audio_codec=audio.codec_context.name if audio else None,
            has_video=video is not None,
            title=meta.get("title"),
            metadata={str(k): str(v) for k, v in meta.items()},
        )
    finally:
        container.close()


def to_wav(
    src: Path,
    dest: Path,
    progress: ProgressFn | None = None,
    cancel: object | None = None,
) -> float:
    """Decode `src` and write 16 kHz mono s16 WAV to `dest`. Returns seconds."""
    import av

    def cancelled() -> bool:
        return bool(cancel is not None and getattr(cancel, "is_cancelled", lambda: False)())

    try:
        container = av.open(str(src))
    except Exception as exc:
        raise MediaDecodeError(f"Cannot open media file: {src} ({exc})") from exc

    try:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise MediaDecodeError(f"No audio stream in {src}", hint="The media must contain audio")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
        total = container.duration / 1_000_000 if container.duration else 0.0
        dest.parent.mkdir(parents=True, exist_ok=True)
        written = 0.0
        with wave.open(str(dest), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            try:
                for frame in container.decode(audio=0):
                    if cancelled():
                        raise Cancelled("Job cancelled")
                    for out in resampler.resample(frame):
                        data = out.to_ndarray().tobytes()
                        wf.writeframes(data)
                        written += out.samples / SAMPLE_RATE
                    if progress and total > 0:
                        t = (
                            float(frame.pts * stream.time_base)
                            if frame.pts is not None and stream.time_base is not None
                            else written
                        )
                        progress(min(t, total), total)
                for out in resampler.resample(None):
                    wf.writeframes(out.to_ndarray().tobytes())
                    written += out.samples / SAMPLE_RATE
            except av.error.FFmpegError as exc:
                raise MediaDecodeError(f"Failed to decode audio in {src}: {exc}") from exc
        return written
    finally:
        container.close()


class WavWindowReader:
    """Memory-mapped reader over a 16 kHz mono s16 WAV.

    `window(start, seconds)` returns a float32 array (values -1..1).
    """

    def __init__(self, path: Path) -> None:
        import numpy as np

        self.path = path
        with wave.open(str(path), "rb") as wf:
            if wf.getframerate() != SAMPLE_RATE or wf.getnchannels() != 1:
                raise MediaDecodeError(f"Unexpected WAV format in {path}")
            n = wf.getnframes()
        self._offset = _wav_data_offset(path)
        self.n_samples = n
        self.duration = n / SAMPLE_RATE
        self._pcm = np.memmap(path, dtype=np.int16, mode="r", offset=self._offset, shape=(n,))

    def window(self, start: float, seconds: float) -> np.ndarray:
        import numpy as np

        s = max(0, int(start * SAMPLE_RATE))
        e = min(self.n_samples, int((start + seconds) * SAMPLE_RATE))
        if e <= s:
            return np.zeros(0, dtype=np.float32)
        return self._pcm[s:e].astype(np.float32) / 32768.0

    def read_all(self) -> np.ndarray:
        return self.window(0.0, self.duration)

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._pcm._mmap.close()  # type: ignore[attr-defined]


def read_all_float32(path: Path) -> np.ndarray:
    r = WavWindowReader(path)
    try:
        return r.read_all()
    finally:
        r.close()


def _wav_data_offset(path: Path) -> int:
    """Locate the byte offset of the `data` chunk payload in a WAV file."""
    with path.open("rb") as fh:
        header = fh.read(12)
        if len(header) < 12 or header[:4] != b"RIFF" or header[8:12] != b"WAVE":
            raise MediaDecodeError(f"Not a WAV file: {path}")
        while True:
            chunk = fh.read(8)
            if len(chunk) < 8:
                raise MediaDecodeError(f"WAV data chunk not found in {path}")
            cid, size = chunk[:4], int.from_bytes(chunk[4:], "little")
            if cid == b"data":
                return fh.tell()
            fh.seek(size + (size % 2), 1)
