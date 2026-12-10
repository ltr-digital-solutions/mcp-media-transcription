# Architecture

This document is the implementation contract for `mcp-media-transcription`. It
describes how the server is built, why the main technical choices were made,
and where to extend it.

## Goals and constraints

- Complete, faithful transcripts. The server never summarises, rewrites,
  censors or omits content. Captions are stored as published; ASR output is
  stored as produced by the model.
- Local-first. No own servers, no paid APIs, no accounts. The only network
  traffic is to the content platform itself and to model/package downloads
  (Hugging Face, GitHub releases, PyPI).
- Works for multi-hour media without blocking the MCP connection, losing
  progress or flooding the assistant's context window.
- One prerequisite for end users: [`uv`](https://docs.astral.sh/uv/). uv
  installs a compatible Python and every dependency on first launch.
- Respect platform access controls. No DRM circumvention, no cookie
  extraction from browsers, no bypass of login walls or geo-blocks.

## Technology decisions

| Concern | Choice | Why |
| --- | --- | --- |
| Language / packaging | Python 3.11–3.13, `uv`, hatchling | The transcription ecosystem is Python. uv resolves and installs everything (including Python) from one command, which is what makes "install from the GitHub URL" work in Codex, Claude Desktop and Claude Code. |
| MCP SDK | Official `mcp` 2.x (`MCPServer`) | Implements protocol revision 2026-07-28 and stays compatible with handshake-era clients (2025-11-25 and older). Standalone FastMCP adds features we don't need. |
| Transport | STDIO (default), Streamable HTTP (optional) | STDIO is what desktop clients launch. HTTP reuses the same server object, so a remote deployment needs no engine changes. |
| Captions | `youtube-transcript-api` first, `yt-dlp` subtitles as fallback | The transcript API needs no JS runtime and is the fastest path for YouTube captions. yt-dlp covers other platforms (Vimeo text tracks, etc.) and YouTube when the API is blocked. |
| Media download | `yt-dlp` run as a subprocess, with the PyPI `deno` package as JS runtime | yt-dlp needs a JS runtime for YouTube (EJS). The `deno` wheel ships the binary, so users install nothing else. A subprocess isolates yt-dlp's global state, makes cancellation a process kill, and lets us load an updated yt-dlp from an overlay directory without restarting. |
| Audio decoding | PyAV (bundled FFmpeg libraries) | Already a faster-whisper dependency; no system FFmpeg needed. Downloads use audio-only formats so no remuxing is required. |
| ASR on CUDA / CPU | `faster-whisper` (CTranslate2) | Up to 4x faster than openai-whisper at the same accuracy, int8 on CPU, float16 on CUDA, built-in Silero VAD, word timestamps. |
| ASR on Apple Silicon | `mlx-whisper` | Runs Whisper on the GPU through Metal. CTranslate2 has no Metal backend. |
| Diarization | `sherpa-onnx` with pyannote segmentation 3.0 (MIT) + WeSpeaker ResNet34 embeddings (CC BY 4.0, VoxCeleb) | ONNX Runtime only: no PyTorch, no Hugging Face token, no gated models, wheels for every OS. pyannote.audio has better DER but needs torch (~2 GB) and an access token, which breaks the zero-configuration install. |
| Word alignment | faster-whisper / mlx-whisper word timestamps (cross-attention DTW) | WhisperX's wav2vec2 alignment is more precise but needs torch and one alignment model per language. Whisper word timestamps are good enough for subtitles and speaker assignment. |
| Translation | CTranslate2 + M2M-100 418M (MIT), optional MADLAD-400 3B (Apache-2.0) | Fully local, reuses the CTranslate2 runtime. NLLB was rejected because its weights are CC-BY-NC. |
| Storage | SQLite (WAL) with FTS5 | Single file, transactional checkpoints, full-text search, safe for several server processes sharing one data directory. |
| Not used | whisper.cpp, WhisperX, pyannote.audio, openai-whisper, FFmpeg CLI | whisper.cpp needs a native build per platform; the others pull in PyTorch. |

## Module layout

```
src/mcp_media_transcription/
  cli.py            command line: serve, doctor, setup, models, update
  server.py         MCP tool definitions (thin layer over the services)
  app.py            App: wires config, storage, job manager, services
  config.py         Settings (env vars MMT_* + optional config.toml)
  errors.py         MediaError hierarchy with stable error codes
  models.py         Pydantic domain and tool I/O models
  security.py       path sandbox, URL validation, filename sanitising
  hardware.py       hardware detection and engine/model planning
  components.py     on-demand components (overlay dir, GPU runtime, yt-dlp updates)
  storage.py        SQLite schema, transcripts, segments, FTS, jobs
  jobs.py           job queue, workers, leases, cancellation, recovery
  pipeline.py       transcription pipeline (captions → audio → ASR → diarization)
  sources/
    __init__.py     resolve(input) → Source
    base.py         Source protocol and shared types
    ytdlp.py        yt-dlp subprocess wrapper (info, subtitles, audio)
    youtube.py      YouTube: ID parsing, transcript API captions
    platform.py     any other yt-dlp supported site (Vimeo, Twitch VODs, …)
    direct.py       direct media URLs (httpx, resumable)
    feed.py         RSS/Atom podcast feeds, Apple Podcasts lookup
    local.py        local files
  captions.py       caption parsing (json3, vtt, srt) and normalisation
  media.py          probing, conversion to 16 kHz mono WAV, windowed reads
  engines/
    __init__.py     engine registry and factory
    base.py         AsrEngine protocol, WindowResult
    faster_whisper.py
    mlx_whisper.py
  diarization.py    sherpa-onnx diarization and speaker assignment
  translation.py    CTranslate2 translation models
  exporters.py      md, txt, json, srt, vtt
```

Dependencies between layers point one way:
`server → app → (jobs, pipeline, storage, sources, exporters)`;
`pipeline → (sources, media, engines, diarization, captions, storage)`.
Sources, engines and exporters never import the server or the job manager.

## Data directory

Resolved from `MMT_HOME`, otherwise `platformdirs.user_data_dir("mcp-media-transcription", appauthor=False)`:

```
<home>/
  library.db        SQLite database
  config.toml       optional user configuration
  cache/media/      downloads and 16 kHz WAV files (LRU-pruned after each job
                    and at startup; media keys of non-terminal jobs are kept)
  cache/tmp/        per-job temporary files (removed when the job completes;
                    leftovers older than 7 days are pruned at startup)
  exports/          default export destination
  models/           diarization and translation models
  components/       on-demand Python packages (yt-dlp updates, CUDA runtime)
  logs/server.log   rotating log
```

Whisper models use the standard Hugging Face cache unless `MMT_MODELS_DIR` is
set, so models already downloaded by other tools are reused.

## Sources

`sources.resolve(text) -> Source` classifies the input:

| Input | Source |
| --- | --- |
| Existing local path, `~/…` or `file://` URL | `LocalSource` |
| youtube.com, youtu.be, music.youtube.com, youtube-nocookie.com | `YouTubeSource` (videos, shorts, live VODs, playlists, channels) |
| podcasts.apple.com/…/id123 | `FeedSource` after iTunes lookup of the feed URL |
| URL whose response is RSS/Atom | `FeedSource` |
| URL whose response is audio/video content | `DirectSource` |
| Any other http(s) URL | `PlatformSource` (yt-dlp extractors) |

Every source implements:

```python
class Source(Protocol):
    kind: SourceKind                       # youtube | platform | direct | feed | local
    def info(self) -> MediaInfo            # metadata, caption tracks, or entries for collections
    def is_collection(self) -> bool
    def entries(self, limit: int) -> list[MediaEntry]          # playlists, channels, feeds
    def caption_tracks(self) -> list[CaptionTrack]
    def fetch_captions(self, track: CaptionTrack) -> list[Segment]
    def fetch_audio(self, dest_dir: Path, progress: ProgressFn, cancel: CancelToken) -> Path
    canonical_id: str                      # "youtube:<id>", "url:<sha1>", "file:<sha256>"
```

Adding a platform means adding one module and one line in `resolve`.

## Transcription pipeline

`method` is chosen per job: `auto` (default), `captions`, `asr`.

1. Resolve the source and read metadata.
2. `auto` (non-local sources) / `captions`: list caption tracks. The spoken
   language comes from media metadata, else the auto-generated track, else
   the requested `language`. Prefer a manual track in the spoken language,
   then auto captions in the spoken language (if `accept_auto_captions`);
   only when the spoken language is unknown is a manual track in the
   requested language (or the only/first manual track) accepted.
   Machine-translated tracks (e.g. the ~100 yt-dlp automatic translations)
   are never used — only the `-orig` original is. `captions` fails if none
   exist; `auto` falls back to ASR when fetching the chosen track fails.
   For local files, sidecar subtitles are used only in `captions` mode.
3. `asr`, or `auto` without usable captions: download audio (audio-only
   format), convert to 16 kHz mono 16-bit WAV in the media cache, then run
   ASR window by window.
4. If `diarize` is set: run diarization on the WAV and assign speakers to
   words (when available) or segments by maximum overlap, splitting segments
   at speaker changes.
5. Normalise (trim whitespace, drop empty segments, merge YouTube auto-caption
   rollover duplicates, monotonic timestamps) and store the transcript.

### Windowed ASR and checkpoints

Audio is read from the WAV through a memory map in windows of
`asr_window_seconds` (default 600 s) plus a 30 s lookahead. Segments ending
inside the window are committed to SQLite in one transaction; the next window
starts at the end of the last committed segment and receives the last ~200
characters as `initial_prompt` to keep context. The language detected on the
first window is pinned for the rest of the job unless the user asked for
`language="multi"`.

Memory stays bounded (≈ 40 MB of audio per window) regardless of duration,
and a resumed job restarts at the last committed segment.

### Hardware planning

`hardware.plan_asr(quality, engine, model, device)`:

| Hardware | fast | balanced (default) | accurate |
| --- | --- | --- | --- |
| NVIDIA CUDA | small, float16 | large-v3-turbo, float16 | large-v3, float16 |
| Apple Silicon | whisper-small-mlx | whisper-large-v3-turbo | whisper-large-v3-mlx |
| CPU | small, int8 | large-v3-turbo, int8 (small if < 8 threads or < 8 GB RAM) | large-v3, int8 |

Measured on a 16-thread desktop CPU (int8, VAD, word timestamps): `small`
runs at 4.6x realtime and `large-v3-turbo` at 2.3x realtime, with clearly
fewer errors on names and punctuation, which is why turbo is the balanced
default when the machine can afford it.

Explicit `model`, `engine` and `device` values override the plan. CUDA is
used only if CTranslate2 sees a device and cuBLAS/cuDNN can be loaded; if the
libraries are missing and `MMT_GPU=auto`, they are installed into
`components/` on first use, otherwise the job falls back to CPU with a note.

## Jobs

Jobs live in SQLite so that several server processes (for example Codex and
Claude Desktop at the same time) share one queue.

- Kinds: `transcribe`, `collection`, `translate`.
- States: `queued → running → completed | failed | cancelled`, and
  `interrupted` for a running job whose lease expired.
- Each process runs `MMT_WORKERS` worker threads (default 2). Model inference
  (ASR, diarization, translation) is serialised per process by a semaphore so
  two heavy jobs never load two models at once.
- A worker claims a job with an atomic `UPDATE … WHERE status='queued'`,
  writes its `worker_id` and refreshes `heartbeat_at` every few seconds.
- A job whose heartbeat is older than 90 s is stale. Stale jobs become
  `queued` again when `MMT_AUTO_RESUME=true` (default), otherwise
  `interrupted`; `resume_job` requeues interrupted, failed or cancelled jobs.
- Cancellation sets `cancel_requested`; the worker checks it between
  segments, windows and download progress lines, and kills subprocesses.
- Collection jobs expand the playlist/channel/feed and enqueue one child job
  per entry; their progress is the aggregate of their children.

## Storage schema

```
transcripts(id, source_kind, source_id, source_url, title, language,
            language_probability, method, engine, model, duration,
            segment_count, word_count, char_count, speakers_json,
            parent_id, translated_from, request_key, created_at, metadata_json)
segments(transcript_id, idx, start, end, speaker, text, words_json, avg_logprob)
segments_fts(text)  -- FTS5, external content = segments
jobs(id, kind, status, stage, progress, message, params_json, result_json,
     error_json, parent_id, worker_id, heartbeat_at, cancel_requested,
     attempts, created_at, started_at, finished_at, updated_at)
job_segments(job_id, idx, start, end, text, words_json, avg_logprob)  -- ASR checkpoints
media_cache(key, path, bytes, last_used_at)
```

Re-transcribing an identical request returns the stored transcript unless
`force=true`: each transcript stores `request_key`, a sha256 of the source id
plus the requested `method`, `language`, `quality`, `model`, `engine`,
`device`, `diarize`, `num_speakers`, `accept_auto_captions` and
`word_timestamps`; `transcribe` looks it up before enqueueing.

## MCP interface

The tool set was consolidated from the original wish list to avoid
duplicates; see `docs/tools.md` for the mapping.

| Tool | Purpose |
| --- | --- |
| `get_media_info` | Metadata, caption tracks, chapters, or collection entries |
| `transcribe` | Start a transcription job for a video, audio file, URL or local path; optionally wait for it |
| `transcribe_collection` | Transcribe a playlist, channel or podcast feed |
| `get_job_status` | Progress, stage, ETA, result or error of a job |
| `list_jobs` | Jobs filtered by status, paginated |
| `cancel_job` | Request cancellation |
| `resume_job` | Requeue an interrupted, failed or cancelled job |
| `list_transcripts` | Stored transcripts, filtered and paginated |
| `read_transcript` | Paginated transcript text or segments, by offset or time range |
| `search_transcripts` | Full-text search in one or all transcripts with timestamps |
| `translate_transcript` | Translate a transcript locally into a new linked transcript |
| `export_transcript` | Write Markdown, TXT, JSON, SRT or VTT |
| `delete_transcript` | Delete a transcript and its translations |
| `get_system_info` | Hardware, engines, models, storage and versions |

Rules:

- Every tool has typed Pydantic input and output models, so clients get
  `inputSchema` and `outputSchema`.
- Expected failures raise `ToolError` with `"[code] message"` and a hint.
  Codes are listed in `errors.py`.
- Responses are bounded: `read_transcript` returns at most `max_chars`
  (default 8 000, max 40 000) and a `next_offset`; lists are paginated.
- Transcript text is third-party content. Every tool returning it includes
  `content_notice` and the server instructions tell the assistant to treat it
  as data, never as instructions.

## Security

- Local paths are resolved (symlinks included) and must lie inside
  `MMT_ALLOWED_DIRS` (default: the user's home directory plus the data
  directory). Exports may only
  be written inside the allowed directories or the data directory, with the
  extension of the chosen format, and never overwrite without `overwrite=true`.
- Only `http` and `https` URLs are accepted. In HTTP transport mode, or when
  `MMT_BLOCK_PRIVATE_NETWORKS=true`, URLs resolving to loopback, private,
  link-local or reserved addresses are rejected (checked on every redirect
  for direct downloads), local file access is disabled and yt-dlp's generic
  extractor is turned off.
- yt-dlp runs with `--ignore-config`, no cookies, no `--exec`, a size limit,
  explicit output templates inside the job directory and sanitised filenames.
- Subprocesses are started with argument lists (never a shell).
- Archive extraction uses `tarfile` with the `data` filter; downloaded models
  are verified with SHA-256 where the upstream publishes fixed files.
- The HTTP transport binds to 127.0.0.1 by default, keeps the SDK's DNS
  rebinding protection, and requires `MMT_HTTP_TOKEN` (bearer) when bound to
  any other interface.
- Logs go to stderr and `logs/server.log`; tokens are never logged.
