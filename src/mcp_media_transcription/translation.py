"""Local translation with CTranslate2 + sentencepiece (no transformers).

m2m100 (default): jncraton/m2m100_418M-ct2-int8 (MIT).
madlad400: Nextcloud-AI/madlad400-3b-mt-ct2-int8 (Apache-2.0).
Segments are translated 1:1 in batches so timestamps and speakers survive.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .config import Settings
from .errors import InvalidInput, ModelUnavailable
from .models import Segment

log = logging.getLogger(__name__)

MODELS = {
    "m2m100": "jncraton/m2m100_418M-ct2-int8",
    "madlad400": "Nextcloud-AI/madlad400-3b-mt-ct2-int8",
}

# M2M-100's 100 languages (ISO 639-1 codes as used in its __xx__ tokens).
M2M100_LANGS = {
    "af",
    "am",
    "ar",
    "ast",
    "az",
    "ba",
    "be",
    "bg",
    "bn",
    "br",
    "bs",
    "ca",
    "ceb",
    "cs",
    "cy",
    "da",
    "de",
    "el",
    "en",
    "es",
    "et",
    "fa",
    "ff",
    "fi",
    "fr",
    "fy",
    "ga",
    "gd",
    "gl",
    "gu",
    "ha",
    "he",
    "hi",
    "hr",
    "ht",
    "hu",
    "hy",
    "id",
    "ig",
    "ilo",
    "is",
    "it",
    "ja",
    "jv",
    "ka",
    "kk",
    "km",
    "kn",
    "ko",
    "lb",
    "lg",
    "ln",
    "lo",
    "lt",
    "lv",
    "mg",
    "mk",
    "ml",
    "mn",
    "mr",
    "ms",
    "my",
    "ne",
    "nl",
    "no",
    "ns",
    "oc",
    "or",
    "pa",
    "pl",
    "ps",
    "pt",
    "ro",
    "ru",
    "sd",
    "si",
    "sk",
    "sl",
    "so",
    "sq",
    "sr",
    "ss",
    "su",
    "sv",
    "sw",
    "ta",
    "th",
    "tl",
    "tn",
    "tr",
    "uk",
    "ur",
    "uz",
    "vi",
    "wo",
    "xh",
    "yi",
    "yo",
    "zh",
    "zu",
}

MAX_SEGMENT_TOKENS = 200
BATCH = 16

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?。！？\n])\s+")


def _model_dir(settings: Settings, model: str) -> Path:
    from huggingface_hub import snapshot_download

    repo = MODELS[model]
    cache = settings.home / "models" / "translation"
    try:
        return Path(snapshot_download(repo, cache_dir=str(cache)))
    except Exception as exc:
        raise ModelUnavailable(f"Could not download translation model {repo}: {exc}") from exc


class Translator:
    """Lazy CTranslate2 translator for one model."""

    def __init__(self, settings: Settings, model: str = "m2m100") -> None:
        if model not in MODELS:
            raise InvalidInput(f"Unknown translation model: {model}")
        self.settings = settings
        self.model = model
        self._translator: Any = None
        self._sp: Any = None

    def _ensure(self) -> None:
        if self._translator is not None:
            return
        try:
            import ctranslate2
            import sentencepiece
        except ImportError as exc:
            raise ModelUnavailable(
                "Translation requires the engine extra (ctranslate2, sentencepiece)"
            ) from exc
        d = _model_dir(self.settings, self.model)
        try:
            self._translator = ctranslate2.Translator(str(d), device="cpu")
            self._sp = sentencepiece.SentencePieceProcessor()
            sp_file = d / ("sentencepiece.bpe.model" if self.model == "m2m100" else "spiece.model")
            if not sp_file.is_file():
                alt = list(d.glob("*.model"))
                if not alt:
                    raise ModelUnavailable(f"SentencePiece model missing in {d}")
                sp_file = alt[0]
            self._sp.load(str(sp_file))
        except ModelUnavailable:
            raise
        except Exception as exc:
            raise ModelUnavailable(f"Could not load translation model: {exc}") from exc

    def _encode(self, text: str, src: str, tgt: str) -> tuple[list[str], list[str] | None]:
        assert self._sp is not None
        if self.model == "m2m100":
            tokens = [f"__{src}__", *self._sp.encode(text, out_type=str), "</s>"]
            return tokens, [f"__{tgt}__"]
        tokens = [*self._sp.encode(f"<2{tgt}> {text}", out_type=str), "</s>"]
        return tokens, None

    def _decode(self, tokens: list[str]) -> str:
        assert self._sp is not None
        if tokens and tokens[0].startswith("__") and tokens[0].endswith("__"):
            tokens = tokens[1:]
        return str(self._sp.decode(tokens)).strip()

    def translate_texts(
        self,
        texts: list[str],
        source_lang: str,
        target_lang: str,
        progress: Callable[[float], None] | None = None,
        cancel: object | None = None,
    ) -> list[str]:
        self._ensure()
        assert self._translator is not None
        out: list[str] = []
        for i in range(0, len(texts), BATCH):
            if cancel is not None and getattr(cancel, "is_cancelled", lambda: False)():
                from .errors import Cancelled

                raise Cancelled("Job cancelled")
            batch = texts[i : i + BATCH]
            enc = [self._encode(t, source_lang, target_lang) for t in batch]
            sources = [e[0] for e in enc]
            prefixes = [e[1] for e in enc]
            kwargs: dict[str, Any] = {"beam_size": 4, "max_decoding_length": 512}
            if self.model == "m2m100":
                kwargs["target_prefix"] = prefixes
            results = self._translator.translate_batch(sources, **kwargs)
            for r in results:
                out.append(self._decode(list(r.hypotheses[0])))
            if progress:
                progress(min(1.0, len(out) / len(texts)))
        return out

    def translate_segments(
        self,
        segments: list[Segment],
        source_lang: str,
        target_lang: str,
        progress: Callable[[float], None] | None = None,
        cancel: object | None = None,
    ) -> list[Segment]:
        """Translate segment texts 1:1 (timestamps + speakers preserved).

        Segments longer than ~200 tokens are split on sentence boundaries
        and the translations re-joined.
        """
        self._ensure()
        assert self._sp is not None
        if self.model == "m2m100":
            for lang in (source_lang, target_lang):
                if lang not in M2M100_LANGS:
                    raise InvalidInput(
                        f"m2m100 does not support language '{lang}'",
                        hint="Use an ISO 639-1 code supported by M2M-100, or model=madlad400",
                    )
        out: list[Segment] = []
        flat_texts: list[str] = []
        index_map: list[tuple[int, int, int]] = []  # (seg_idx, part_start_in_flat, count)
        for i, s in enumerate(segments):
            parts = _split_long(s.text, self._sp)
            index_map.append((i, len(flat_texts), len(parts)))
            flat_texts.extend(parts)
        translated = self.translate_texts(
            flat_texts, source_lang, target_lang, progress=progress, cancel=cancel
        )
        for i, start, count in index_map:
            s = segments[i]
            text = " ".join(translated[start : start + count]).strip()
            out.append(
                Segment(
                    start=s.start,
                    end=s.end,
                    text=text,
                    speaker=s.speaker,
                    words=None,
                    avg_logprob=s.avg_logprob,
                )
            )
        return out


def _split_long(text: str, sp: Any = None) -> list[str]:
    """Split text at sentence boundaries when it exceeds ~200 tokens."""
    if sp is not None and len(sp.encode(text)) <= MAX_SEGMENT_TOKENS:
        return [text]
    if len(text) < 600:
        return [text]
    parts = _SENTENCE_SPLIT.split(text)
    if len(parts) == 1:
        return [text]
    merged: list[str] = []
    buf = ""
    for p in parts:
        if len(buf) + len(p) < 500:
            buf = (buf + " " + p).strip()
        else:
            if buf:
                merged.append(buf)
            buf = p
    if buf:
        merged.append(buf)
    return merged or [text]
