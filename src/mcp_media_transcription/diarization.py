"""sherpa-onnx diarization + speaker assignment.

The whole WAV is loaded as float32 (≈0.7 GB for 3 h) — sherpa-onnx works on
the full buffer, so this is inherent to the engine.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import tarfile
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from .config import Settings
from .errors import ModelUnavailable, TranscriptionFailed
from .models import Segment, SpeakerSegment, Word

if TYPE_CHECKING:
    import numpy as np

log = logging.getLogger(__name__)

SEGMENTATION_MODEL = {
    "url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
    "sha256": "24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488",
    "member": "sherpa-onnx-pyannote-segmentation-3-0/model.onnx",
}
EMBEDDING_MODEL = {
    "url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_resnet34_LM.onnx",
    "sha256": "ce2c5db3fb2c438f1d58de35577c951bc27ea0d41ef74968de4a480a1a59e39b",
    "filename": "wespeaker_en_voxceleb_resnet34_LM.onnx",
}


def _download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    try:
        urllib.request.urlretrieve(url, tmp)  # noqa: S310 — pinned release URLs
        tmp.replace(dest)
    except Exception as exc:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise ModelUnavailable(f"Could not download {url}: {exc}") from exc


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_diarization_models(settings: Settings) -> tuple[Path, Path]:
    """Download + verify segmentation and embedding models. Returns paths."""
    d = settings.home / "models" / "diarization"
    d.mkdir(parents=True, exist_ok=True)

    seg_dir = d / "sherpa-onnx-pyannote-segmentation-3-0"
    seg_model = seg_dir / "model.onnx"
    if not seg_model.is_file():
        tar = d / "pyannote-seg.tar.bz2"
        if not tar.is_file() or _sha256(tar) != SEGMENTATION_MODEL["sha256"]:
            _download(SEGMENTATION_MODEL["url"], tar)
        if _sha256(tar) != SEGMENTATION_MODEL["sha256"]:
            raise ModelUnavailable("Diarization model checksum mismatch")
        with tarfile.open(tar) as tf:
            tf.extractall(d, filter="data")
        tar.unlink(missing_ok=True)
    if not seg_model.is_file():
        raise ModelUnavailable("Diarization segmentation model missing after extract")

    emb_model = d / EMBEDDING_MODEL["filename"]
    if not emb_model.is_file() or _sha256(emb_model) != EMBEDDING_MODEL["sha256"]:
        _download(EMBEDDING_MODEL["url"], emb_model)
    if _sha256(emb_model) != EMBEDDING_MODEL["sha256"]:
        emb_model.unlink(missing_ok=True)
        raise ModelUnavailable("Speaker embedding model checksum mismatch")
    return seg_model, emb_model


def diarize(
    samples: np.ndarray,
    sample_rate: int,
    settings: Settings,
    num_speakers: int | None = None,
    progress: Callable[[float], None] | None = None,
    cancel: object | None = None,
) -> list[SpeakerSegment]:
    """Run sherpa-onnx diarization. `samples` is float32 mono audio."""
    import sherpa_onnx

    seg_model, emb_model = ensure_diarization_models(settings)
    try:
        cfg = sherpa_onnx.OfflineSpeakerDiarizationConfig(
            segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(seg_model))
            ),
            embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(emb_model)),
            clustering=sherpa_onnx.FastClusteringConfig(
                num_clusters=num_speakers if num_speakers else -1,
                # 0.8 tuned on a real podcast (wespeaker resnet34-LM):
                # 0.5 → ~30 clusters, 0.7 → 17, 0.8 → 14 on a 2–3 voice episode.
                threshold=0.8,
            ),
            min_duration_on=0.3,
            min_duration_off=0.5,
        )
        if hasattr(cfg, "validate") and not cfg.validate():
            raise ModelUnavailable("Invalid diarization configuration")
        sd = sherpa_onnx.OfflineSpeakerDiarization(cfg)
    except ModelUnavailable:
        raise
    except Exception as exc:
        raise ModelUnavailable(f"Could not load diarization models: {exc}") from exc

    def callback(done: int, total: int) -> int:
        if cancel is not None and getattr(cancel, "is_cancelled", lambda: False)():
            return 1
        if progress and total:
            progress(done / total)
        return 0

    try:
        result = sd.process(samples, callback=callback)
        result = result.sort_by_start_time()
    except Exception as exc:
        from .errors import Cancelled

        if cancel is not None and getattr(cancel, "is_cancelled", lambda: False)():
            raise Cancelled("Job cancelled") from exc
        raise TranscriptionFailed(f"Diarization failed: {exc}") from exc

    raw = [
        (seg.start, seg.end, seg.speaker if isinstance(seg.speaker, int) else int(seg.speaker))
        for seg in result
    ]
    if num_speakers is None and raw:
        raw = _merge_noise_clusters(raw)

    # sherpa-onnx speaker indices are arbitrary; relabel in order of appearance.
    order: dict[int, str] = {}
    out: list[SpeakerSegment] = []
    for start, end, spk in raw:
        if spk not in order:
            order[spk] = f"SPEAKER_{len(order) + 1}"
        out.append(SpeakerSegment(start=start, end=end, speaker=order[spk]))
    return out


def _merge_noise_clusters(
    turns: list[tuple[float, float, int]],
) -> list[tuple[float, float, int]]:
    """Merge clusters holding <1% of speech AND <10 s total into the
    nearest-in-time real speaker (auto clustering tends to spawn tiny
    noise clusters)."""
    durations: dict[int, float] = {}
    for s, e, spk in turns:
        durations[spk] = durations.get(spk, 0.0) + (e - s)
    speech = sum(durations.values()) or 1.0
    real = {spk for spk, d in durations.items() if d >= 0.01 * speech and d >= 10.0}
    if not real:
        return turns
    out = []
    for s, e, spk in turns:
        if spk in real:
            out.append((s, e, spk))
            continue
        # nearest turn owned by a real speaker (prefer earlier on ties)
        best = min(
            range(len(turns)),
            key=lambda j: (
                turns[j][2] not in real,
                max(turns[j][0] - e, s - turns[j][1], 0.0),
                j,
            ),
        )
        out.append((s, e, turns[best][2]))
    return out


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def speaker_at(diar: list[SpeakerSegment], start: float, end: float) -> str | None:
    """Speaker with the maximum overlap with [start, end)."""
    best: tuple[float, str | None] = (0.0, None)
    for d in diar:
        ov = _overlap(start, end, d.start, d.end)
        if ov > best[0]:
            best = (ov, d.speaker)
    if best[1] is None and diar:
        # no overlap: nearest turn's speaker, whatever the distance, so no
        # unlabelled fragment sits between labelled ones
        return min(diar, key=lambda d: max(d.start - end, start - d.end, 0.0)).speaker
    return best[1]


def assign_speakers(segments: list[Segment], diar: list[SpeakerSegment]) -> list[Segment]:
    """Assign speaker labels to segments.

    When words carry timestamps, assign per word and regroup consecutive
    same-speaker words into segments (splitting at speaker changes);
    otherwise assign per segment by max overlap.
    """
    if not diar:
        return segments
    out: list[Segment] = []
    for seg in segments:
        if seg.words:
            labelled: list[tuple[str | None, list[Word]]] = []
            for w in seg.words:
                spk = speaker_at(diar, w.start, max(w.end, w.start + 0.01))
                if labelled and labelled[-1][0] == spk:
                    labelled[-1][1].append(w)
                else:
                    labelled.append((spk, [w]))
            for spk, words in labelled:
                text = (
                    "".join(w.word for w in words).strip() or " ".join(w.word.strip() for w in words).strip()
                )
                out.append(
                    Segment(
                        start=words[0].start,
                        end=words[-1].end,
                        text=text,
                        speaker=spk,
                        words=list(words),
                        avg_logprob=seg.avg_logprob,
                    )
                )
        else:
            out.append(
                Segment(
                    start=seg.start,
                    end=seg.end,
                    text=seg.text,
                    speaker=speaker_at(diar, seg.start, seg.end),
                    avg_logprob=seg.avg_logprob,
                )
            )
    return [s for s in out if s.text.strip()]
