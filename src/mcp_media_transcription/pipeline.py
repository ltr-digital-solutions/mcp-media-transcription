"""Transcription pipeline: captions -> audio -> windowed ASR -> diarization."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from . import components, engines, media
from .captions import normalize_segments
from .engines.base import AsrEngine
from .errors import InvalidInput, MediaError, NoCaptions
from .jobs import JobContext, JobHandler
from .models import CaptionTrack, Segment
from .sources import resolve, source_for_entry
from .sources.base import Source
from .storage import request_key

log = logging.getLogger(__name__)

LOOKAHEAD_S = 30.0

# language codes whisper reports differently from ISO 639-1
LANGUAGE_FIXUPS = {"jw": "jv"}


def run_transcribe(ctx: JobContext) -> dict[str, Any]:
    p = ctx.params
    ctx.set_stage("resolving", "Resolving the source")
    entry_url = p.get("entry_url")
    if entry_url:
        source = source_for_entry(str(entry_url), ctx.settings, p.get("parent_kind"))
    else:
        source = resolve(str(p["source"]), ctx.settings)
    ctx.params.setdefault("source", getattr(source, "url", p.get("source")))

    diarize = bool(p.get("diarize"))
    method = p.get("method", "auto")
    language = p.get("language")

    info = source.info()
    ctx.manager.update_job(ctx.job_id, duration_seconds=info.duration_seconds)
    if info.title and not ctx.params.get("title"):
        ctx.params["title"] = info.title
        ctx.manager.update_job(ctx.job_id, params_json=json.dumps(ctx.params))

    segments: list[Segment] | None = None
    used_method = "asr"
    track = None
    # local sidecar subtitles may be translations: only trusted with captions
    want_captions = method == "captions" or (method == "auto" and source.kind != "local")
    if want_captions:
        track = _choose_track(
            source.caption_tracks(),
            language,
            bool(p.get("accept_auto_captions", True)),
            original=info.language,
        )
        if track is not None:
            ctx.set_stage("captions", "Fetching captions")
            try:
                segments = normalize_segments(source.fetch_captions(track))
                used_method = "captions"
            except MediaError as exc:
                if method != "auto":
                    raise
                log.info("captions failed for %s, falling back to ASR: %s", source.kind, exc)
                track = None
                ctx.manager.update_job(
                    ctx.job_id, message=f"Captions failed ({exc.message}); using local ASR"
                )
        elif method == "captions":
            raise NoCaptions(
                "No usable caption tracks for this media",
                hint="Use method='asr' to transcribe the audio locally",
            )

    wav_path: Path | None = None
    if segments is None or diarize:
        wav_path = _get_wav(ctx, source)

    engine_name = model_used = None
    language_out = language if language and language != "multi" else None
    if used_method == "captions" and track is not None:
        language_out = track.language.split("-")[0]
    lang_prob = None
    if segments is None:
        segments, engine_name, model_used, language_out, lang_prob = _run_asr(ctx, wav_path, language, p)
        used_method = "asr"

    if diarize and wav_path is not None:
        ctx.set_stage("diarizing", "Identifying speakers")
        segments = _diarize(ctx, wav_path, segments, p.get("num_speakers"))

    if language_out:
        language_out = LANGUAGE_FIXUPS.get(language_out, language_out)
    segments = normalize_segments(segments)
    ctx.set_stage("saving", "Saving the transcript")
    tid = ctx.store.save_transcript(
        {
            "source_kind": source.kind,
            "source_id": source.canonical_id(),
            "source_url": getattr(source, "url", p.get("source")),
            "title": p.get("title") or info.title or getattr(source, "url", ""),
            "language": language_out,
            "language_probability": lang_prob,
            "method": used_method,
            "engine": engine_name,
            "model": model_used,
            "duration": info.duration_seconds or (segments[-1].end if segments else 0.0),
            "metadata": {
                "diarize": diarize,
                "caption_track": track.model_dump() if track else None,
                "word_timestamps": bool(p.get("word_timestamps", True)),
                "device": ctx.params.get("device_used"),
            },
            "request_key": request_key(source.canonical_id(), p),
        },
        segments,
    )
    ctx.store.clear_job_segments(ctx.job_id)
    if wav_path is not None:
        _cleanup_media(ctx, source, wav_path, success=True)
    return {"transcript_id": tid, "method": used_method, "language": language_out, "cached": False}


def _choose_track(
    tracks: list[CaptionTrack],
    language: str | None,
    accept_auto: bool,
    original: str | None = None,
) -> CaptionTrack | None:
    """Pick a caption track in the SPOKEN language only — a manual track in
    another language is a translation, not a transcript.

    Spoken language: the media's declared language, else an auto track's
    language (auto captions are generated in the spoken language), else the
    user's `language` parameter.
    Order: manual(spoken) -> auto(spoken, if accepted) -> only when the
    spoken language is unknown: the single manual track / manual matching
    `language` / first manual -> otherwise None (ASR or no_captions).
    """
    if not tracks:
        return None
    manual = [t for t in tracks if t.kind == "manual"]
    auto = [t for t in tracks if t.kind == "auto"]
    spoken = (original or "").split("-")[0]
    if not spoken and auto:
        spoken = auto[0].language.split("-")[0]
    if not spoken and language and language != "multi":
        spoken = language.split("-")[0]
    if spoken:
        for t in manual:
            if t.language.split("-")[0] == spoken:
                return t
        if accept_auto:
            for t in auto:
                if t.language.split("-")[0] == spoken:
                    return t
        return None
    if len(manual) == 1:
        return manual[0]
    if language and language != "multi":
        req = language.split("-")[0]
        for t in manual:
            if t.language.split("-")[0] == req:
                return t
    return manual[0] if manual else None


def _media_key(source: Source, suffix: str) -> str:
    return hashlib.sha256(f"{source.canonical_id()}|{suffix}".encode()).hexdigest()


def _register_cache_keys(ctx: JobContext, *keys: str) -> None:
    """Persist the media-cache keys a job is using so pruning keeps them."""
    existing = ctx.params.setdefault("cache_keys", [])
    added = [k for k in keys if k not in existing]
    if added:
        existing.extend(added)
        ctx.manager.update_job(ctx.job_id, params_json=json.dumps(ctx.params))


def _get_wav(ctx: JobContext, source: Source) -> Path:
    """Return the cached 16 kHz WAV, downloading + converting as needed."""
    wav_key = _media_key(source, "wav")
    cached = ctx.store.cache_get(wav_key)
    if cached:
        return cached

    cache_dir = ctx.settings.data_dirs["media_cache"]
    job_dir = ctx.settings.data_dirs["tmp"] / ctx.job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    wav_key = _media_key(source, "wav")
    src_key = _media_key(source, "src")
    _register_cache_keys(ctx, wav_key, src_key)
    src = ctx.store.cache_get(src_key)
    if src is None:
        ctx.set_stage("downloading", "Downloading audio")

        def prog(downloaded: float, total: float | None) -> None:
            pct = downloaded / total if total else 0.0
            ctx.progress(round(pct, 3), message=f"Downloaded {downloaded / 1e6:.0f} MB")

        src = source.fetch_audio(job_dir, prog, ctx.cancel)
        if src.parent == job_dir or src.parent.parent == job_dir:
            keep = cache_dir / f"{_media_key(source, 'src')}{src.suffix}"
            keep.parent.mkdir(parents=True, exist_ok=True)
            if src != keep:
                src.replace(keep)
            src = keep
            ctx.store.cache_put(src_key, src, src.stat().st_size)

    ctx.set_stage("converting", "Converting to 16 kHz WAV")
    wav = cache_dir / f"{_media_key(source, 'wav')}.wav"
    written = media.to_wav(
        src,
        wav,
        progress=lambda t, total: ctx.progress(
            round(t / total, 3) if total else 0.0, message="Converting audio"
        ),
        cancel=ctx.cancel,
    )
    ctx.store.cache_put(wav_key, wav, wav.stat().st_size)
    ctx.manager.update_job(ctx.job_id, duration_seconds=written)
    # original download is only needed until the WAV exists
    if src != wav and source.kind != "local":
        ctx.store.cache_remove(src_key)
    return wav


def _run_asr(
    ctx: JobContext, wav_path: Path | None, language: str | None, params: dict[str, Any]
) -> tuple[list[Segment], str, str, str | None, float | None]:
    """Windowed ASR with SQLite checkpoints (job_segments)."""
    assert wav_path is not None
    from .hardware import plan_asr

    if not components.engine_installed():
        ctx.set_stage(
            "installing_engine",
            "Installing the local transcription engine (one-time download, about 400 MB)",
        )
    components.ensure_engine(ctx.settings, ctx.cancel)

    plan = plan_asr(
        quality=params.get("quality") or ctx.settings.default_quality,
        engine=params.get("engine", "auto"),
        model=params.get("model"),
        device=params.get("device", "auto"),
        gpu=ctx.settings.gpu,
    )
    ctx.set_stage("loading_model", f"Loading {plan.model}")
    with _inference_slot(ctx):
        engine = engines.acquire_engine(plan.engine, plan.model, plan.device, plan.compute_type, ctx.settings)
        try:
            segs, lang, prob = _transcribe_windows(ctx, wav_path, engine, language, params)
            ctx.params["device_used"] = getattr(engine, "device", plan.device)
            return segs, plan.engine, plan.model, lang, prob
        finally:
            engines.release_engine(plan.engine, plan.model, plan.device, plan.compute_type)


@contextlib.contextmanager
def _inference_slot(ctx: JobContext) -> Iterator[None]:
    """Hold the inference semaphore; cancellable while waiting."""
    first = True
    while not ctx.manager.inference_sem.acquire(timeout=1.0):
        ctx.cancel.throw_if_cancelled()
        if first:
            ctx.manager.update_job(ctx.job_id, message="Waiting for another transcription to finish")
            first = False
    try:
        yield
    finally:
        ctx.manager.inference_sem.release()


def _transcribe_windows(
    ctx: JobContext, wav_path: Path, engine: AsrEngine, language: str | None, params: dict[str, Any]
) -> tuple[list[Segment], str | None, float | None]:
    reader = media.WavWindowReader(wav_path)
    try:
        duration = reader.duration
        window = float(ctx.settings.asr_window_seconds)
        word_ts = bool(params.get("word_timestamps", True))
        pin_language = None if language == "multi" else language

        done_segments = ctx.store.job_segments(ctx.job_id)
        offset = done_segments[-1].end if done_segments else 0.0
        committed = list(done_segments)
        lang_prob: float | None = None

        ctx.set_stage("transcribing", "Transcribing audio", progress=offset / duration if duration else 0)
        while offset < duration - 0.05:
            ctx.cancel.throw_if_cancelled()
            span = min(window + LOOKAHEAD_S, duration - offset)
            audio = reader.window(offset, span)
            prompt = _tail_prompt(committed)
            res = engine.transcribe_window(
                audio,
                offset=offset,
                language=pin_language,
                initial_prompt=prompt,
                word_timestamps=word_ts,
                cancel=ctx.cancel,
            )
            if pin_language is None and res.language:
                pin_language = res.language
                lang_prob = res.language_probability
            last_window = offset + span >= duration - 0.05
            window_end = offset + window
            commit = [s for s in res.segments if last_window or s.end <= window_end]
            commit = [s for s in commit if s.end > offset]
            if not commit and not last_window:
                # nothing ended inside the window: advance anyway to avoid a stall
                offset += window
                continue
            ctx.store.append_job_segments(ctx.job_id, commit, len(committed))
            committed.extend(commit)
            prev = offset
            offset = committed[-1].end if committed else offset + window
            if offset <= prev + 0.01:
                # Engine produced nothing beyond the committed tail: don't spin.
                if last_window:
                    break
                offset = prev + window
            ctx.progress(
                min(0.99, offset / duration) if duration else 0.0,
                processed=offset,
                duration=duration,
            )
        return committed, pin_language, lang_prob
    finally:
        reader.close()


def _tail_prompt(committed: list[Segment]) -> str | None:
    if not committed:
        return None
    text = committed[-1].text
    i = len(committed) - 1
    while len(text) < 200 and i > 0:
        i -= 1
        text = committed[i].text + " " + text
    return text[-200:]


def _diarize(
    ctx: JobContext, wav_path: Path, segments: list[Segment], num_speakers: int | None
) -> list[Segment]:
    from .diarization import assign_speakers, diarize

    samples = media.read_all_float32(wav_path)
    with _inference_slot(ctx):
        diar = diarize(
            samples,
            media.SAMPLE_RATE,
            ctx.settings,
            num_speakers=num_speakers,
            progress=lambda f: ctx.progress(f),
            cancel=ctx.cancel,
        )
    return assign_speakers(segments, diar)


def _cleanup_media(ctx: JobContext, source: Source, wav: Path, success: bool) -> None:
    if ctx.settings.keep_audio or not success:
        return
    ctx.store.cache_remove(_media_key(source, "wav"))


def run_collection(ctx: JobContext) -> dict[str, Any]:
    p = ctx.params
    ctx.set_stage("expanding", "Listing collection entries")
    source = resolve(str(p["source"]), ctx.settings)
    if not source.is_collection():
        raise MediaError(f"Not a collection: {p['source']}")
    existing = [
        r["id"]
        for r in ctx.store.conn().execute("SELECT id FROM jobs WHERE parent_id=?", (ctx.job_id,)).fetchall()
    ]
    if existing:
        # resumed collection: children were already enqueued
        return {"child_jobs": existing, "empty": False}
    limit = int(p.get("limit", 25))
    start = int(p.get("start", 0))
    entries = source.entries(limit, start)
    child_ids: list[str] = []
    for e in entries:
        params = {k: v for k, v in p.items() if k in CHILD_OPTION_KEYS}
        params.update(
            {
                "source": e.url,
                "entry_url": e.url,
                "title": e.title,
                "parent_kind": source.kind,
            }
        )
        child_ids.append(ctx.manager.enqueue("transcribe", params, parent_id=ctx.job_id))
    ctx.manager.update_job(
        ctx.job_id, stage="transcribing", message=f"{len(child_ids)} items queued", progress=0.0
    )
    # The parent returns immediately; the sweeper keeps its heartbeat fresh
    # and finalises its status once all children are terminal, so workers are
    # never blocked waiting on a collection.
    return {"child_jobs": child_ids, "empty": not child_ids}


CHILD_OPTION_KEYS = {
    "method",
    "language",
    "quality",
    "model",
    "engine",
    "device",
    "accept_auto_captions",
    "diarize",
    "num_speakers",
    "word_timestamps",
    "force",
}


def run_translate(ctx: JobContext) -> dict[str, Any]:
    p = ctx.params
    from .errors import TranscriptNotFound
    from .translation import Translator

    ctx.set_stage("resolving", "Loading the transcript")
    src = ctx.store.get_transcript(str(p["transcript_id"]))
    if not src:
        raise TranscriptNotFound(f"Unknown transcript: {p['transcript_id']}")
    segments = ctx.store.get_segments(str(p["transcript_id"]))
    if not components.engine_installed():
        ctx.set_stage("installing_engine", "Installing the local translation engine")
    components.ensure_engine(ctx.settings, ctx.cancel)
    src_lang = src["language"]
    if not src_lang:
        raise InvalidInput(
            "Source language unknown — cannot translate",
            hint="Set the transcript language first or transcribe with language detection",
        )
    ctx.set_stage("translating", "Translating")
    translator = Translator(ctx.settings, model=p.get("model", "m2m100"))
    with _inference_slot(ctx):
        out = translator.translate_segments(
            segments,
            source_lang=src_lang,
            target_lang=str(p["target_language"]),
            progress=lambda f: ctx.progress(f),
            cancel=ctx.cancel,
        )
    ctx.set_stage("saving", "Saving the translation")
    tid = ctx.store.save_transcript(
        {
            "source_kind": src["source_kind"],
            "source_id": src["source_id"],
            "source_url": src["source_url"],
            "title": src["title"],
            "language": str(p["target_language"]),
            "method": "translate",
            "engine": "ctranslate2",
            "model": p.get("model", "m2m100"),
            "duration": src["duration"],
            "parent_id": src["id"],
            "translated_from": src["id"],
            "metadata": {
                "source_language": src_lang,
                "diarize": any(s.speaker for s in out),
            },
        },
        out,
    )
    return {"transcript_id": tid, "method": "translate", "language": p["target_language"], "cached": False}


HANDLERS: dict[str, JobHandler] = {
    "transcribe": run_transcribe,
    "collection": run_collection,
    "translate": run_translate,
}
