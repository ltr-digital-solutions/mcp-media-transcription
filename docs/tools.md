# Tool reference

All tools return structured content (JSON matching the tool's `outputSchema`)
plus the same JSON as text for clients that ignore structured output.

Errors are returned as tool errors (`isError: true`) whose text starts with a
stable code in brackets, for example
`[source_not_found] File not found: C:\Users\me\talk.mp4`. Codes:

| Code | Meaning |
| --- | --- |
| `invalid_input` | A parameter is malformed or out of range |
| `source_not_found` | File or URL does not exist |
| `unsupported_source` | No provider can handle the input |
| `access_denied` | Path outside the allowed directories, private network URL, or content that requires login, payment, DRM or is geo-blocked |
| `no_captions` | `method="captions"` but the media has no usable captions |
| `download_failed` | The platform refused or interrupted the download |
| `media_error` | The media cannot be decoded or has no audio stream |
| `transcription_failed` | The engine failed |
| `model_unavailable` | A model could not be downloaded or loaded |
| `engine_unavailable` | The optional `engine` extra (the local ML stack) is not installed and no installer (uv/pip) is available |
| `job_not_found` / `transcript_not_found` | Unknown id |
| `invalid_state` | Operation not allowed in the job's current state |
| `cancelled` | The job was cancelled |
| `internal_error` | Unexpected failure (details in the server log) |

## Mapping from the original operation list

| Requested operation | Tool |
| --- | --- |
| `get_video_info` | `get_media_info` (also audio, podcasts, local files) |
| `get_available_transcripts` | `get_media_info` → `caption_tracks`, and `list_transcripts` for stored ones |
| `get_transcript` | `transcribe` with `method="captions"` (returns when done) + `read_transcript` |
| `transcribe_video`, `transcribe_audio` | `transcribe` (one tool for any single media item) |
| `transcribe_playlist`, `transcribe_channel` | `transcribe_collection` (playlists, channels, RSS feeds) |
| `get_job_status`, `list_jobs`, `cancel_job`, `resume_job` | same names |
| `search_transcript` | `search_transcripts` (one or all transcripts) |
| `read_transcript`, `translate_transcript`, `export_transcript`, `get_system_info` | same names |

## get_media_info

Read-only. Metadata for a URL or local file without transcribing it.

| Parameter | Type | Default | Notes |
| --- | --- | --- | --- |
| `source` | string | required | URL or local path |
| `entries_limit` | int 1–500 | 50 | For playlists, channels and feeds |

Returns `MediaInfo`: `source_kind`, `source_id`, `url`, `title`,
`description` (≤ 2 000 chars), `duration_seconds`, `uploader`, `channel`,
`upload_date`, `language`, `license`, `is_live`, `chapters`
(`[{title, start, end}]`), `caption_tracks`
(`[{language, name, kind: "manual" | "auto"}]`), `is_collection`,
`entries` (`[{index, title, url, duration_seconds}]`), `entry_count`,
`stored_transcripts` (`[{transcript_id, method, language, model}]`).

## transcribe

Starts a job that produces one transcript.

| Parameter | Type | Default | Notes |
| --- | --- | --- | --- |
| `source` | string | required | URL or local path |
| `method` | `auto` \| `captions` \| `asr` | `auto` | `auto`: manual captions → auto captions → local ASR |
| `language` | string \| null | null | ISO 639-1 code. Null = detect. `multi` = detect per window (code-switching) |
| `quality` | `fast` \| `balanced` \| `accurate` | `balanced` | Mapped to a model per hardware |
| `model` | string \| null | null | Overrides the plan, e.g. `large-v3`, `mlx-community/whisper-large-v3-turbo` |
| `engine` | `auto` \| `faster-whisper` \| `mlx-whisper` | `auto` | |
| `device` | `auto` \| `cpu` \| `cuda` | `auto` | |
| `accept_auto_captions` | bool | true | In `auto`, allow auto-generated captions; set false to prefer ASR over them |
| `diarize` | bool | false | Speaker labels (downloads audio even for captions) |
| `num_speakers` | int 1–32 \| null | null | Known speaker count improves diarization |
| `word_timestamps` | bool | true | ASR only |
| `force` | bool | false | Ignore an identical stored transcript |
| `wait_seconds` | int 0–50 | 20 | Wait this long for completion before returning |

Returns `JobInfo` (see below). When the job completes within
`wait_seconds`, `status="completed"` and `result.transcript_id` is set.
If an identical transcript already exists and `force=false`, a completed job
pointing at it is returned immediately (`result.cached=true`). Identical
means the same source plus the same requested `method`, `language`,
`quality`, `model`, `engine`, `device`, `diarize`, `num_speakers`,
`accept_auto_captions` and `word_timestamps` — a hash of these is stored on
each transcript and looked up before enqueueing.

Progress is reported per stage (`progress` restarts per stage; `stage` and
`message` describe what is happening). When the engine extra is missing the
first ASR job installs it during `installing_engine` (~400 MB download).

For local media files, sidecar subtitle files (`name.en.srt` etc.) are used
only with `method="captions"` — `method="auto"` always goes straight to ASR
since sidecars may be translations.

## transcribe_collection

Transcribes a playlist, channel (uploads tab) or podcast feed.

| Parameter | Type | Default | Notes |
| --- | --- | --- | --- |
| `source` | string | required | |
| `limit` | int 1–500 | 25 | Most recent entries first for channels and feeds, playlist order otherwise |
| `start` | int ≥ 0 | 0 | Skip this many entries |
| all `transcribe` options except `source`, `force` applies per item, and `wait_seconds` | | | |

Returns the parent `JobInfo` with `kind="collection"`. Child jobs appear in
`children` of `get_job_status`.

## get_job_status

| Parameter | Type | Default |
| --- | --- | --- |
| `job_id` | string | required |
| `children_limit` | int 0–200 | 50 |

Returns `JobInfo`: `job_id`, `kind`, `status`
(`queued | running | completed | failed | cancelled | interrupted`), `stage`
(`queued | resolving | installing_engine | captions | downloading |
converting | loading_model | transcribing | diarizing | translating |
saving | expanding | done`),
`progress` (0–1), `message`, `processed_seconds`, `duration_seconds`,
`eta_seconds`, `source`, `title`, `params`, `result`
(`{transcript_id, method, language, cached}`), `error` (`{code, message}`),
`created_at`, `started_at`, `finished_at`, `children_summary`
(`{total, queued, running, completed, failed, cancelled, interrupted}`),
`children` (`[{job_id, status, progress, title, transcript_id}]`).

## list_jobs

| Parameter | Type | Default |
| --- | --- | --- |
| `status` | list of statuses \| null | null (all) |
| `kind` | `transcribe` \| `collection` \| `translate` \| null | null |
| `limit` | int 1–100 | 20 |
| `cursor` | string \| null | null |

Returns `{jobs: [JobSummary], next_cursor}`. Child jobs of collections are
omitted unless `include_children=true`.

## cancel_job

`job_id`. Cancels a queued or running job (and the children of a collection).
Returns `JobInfo`.

## resume_job

`job_id`. Requeues an `interrupted`, `failed` or `cancelled` job. ASR resumes
from the last checkpoint and cached downloads are reused. Returns `JobInfo`.

## list_transcripts

| Parameter | Type | Default |
| --- | --- | --- |
| `query` | string \| null | null — matches title, source URL or id |
| `source` | string \| null | null — exact URL/path of the source |
| `include_translations` | bool | true |
| `limit` | int 1–100 | 20 |
| `cursor` | string \| null | null |

Returns `{transcripts: [TranscriptSummary], next_cursor}`.
`TranscriptSummary`: `transcript_id`, `title`, `source_kind`, `source_url`,
`language`, `method`, `engine`, `model`, `duration_seconds`,
`segment_count`, `word_count`, `char_count`, `speakers`, `parent_id`,
`translated_from`, `created_at`.

## read_transcript

Read-only, paginated.

| Parameter | Type | Default | Notes |
| --- | --- | --- | --- |
| `transcript_id` | string | required | |
| `offset` | int ≥ 0 | 0 | Segment index to start from |
| `start_time` | float \| null | null | Seconds; overrides `offset` |
| `end_time` | float \| null | null | Stop before segments starting after this time |
| `max_chars` | int 500–40 000 | 8 000 | Page budget |
| `format` | `text` \| `segments` | `text` | |
| `timestamps` | bool | true | Prefix lines with `[hh:mm:ss]` in text format |
| `speakers` | bool | true | Prefix lines with the speaker label |

Returns `{transcript: TranscriptSummary, offset, next_offset, has_more,
total_segments, text | segments, content_notice}`. Segments:
`{index, start, end, speaker, text}`.

## search_transcripts

| Parameter | Type | Default |
| --- | --- | --- |
| `query` | string | required — words or a quoted phrase |
| `transcript_id` | string \| null | null (all) |
| `limit` | int 1–100 | 20 |
| `context_segments` | int 0–5 | 1 |

Returns `{hits: [{transcript_id, title, segment_index, start, end, speaker,
text, context_before, context_after}], total_hits, content_notice}`.

## translate_transcript

Starts a `translate` job.

| Parameter | Type | Default |
| --- | --- | --- |
| `transcript_id` | string | required |
| `target_language` | string | required — ISO 639-1 |
| `model` | `m2m100` \| `madlad400` | `m2m100` |
| `wait_seconds` | int 0–50 | 20 |

The original transcript is never modified. The translation is a new
transcript with `parent_id` and `translated_from`, keeping timestamps and
speakers. Returns `JobInfo`.

## export_transcript

| Parameter | Type | Default | Notes |
| --- | --- | --- | --- |
| `transcript_id` | string | required | |
| `format` | `md` \| `txt` \| `json` \| `srt` \| `vtt` | `md` | |
| `output_path` | string \| null | null | File or directory inside the allowed directories; default `<data>/exports/` |
| `timestamps` | bool | true | md and txt |
| `speakers` | bool | true | |
| `overwrite` | bool | false | |
| `inline` | bool | false | Also return the content (max 60 000 characters) |

Returns `{path, format, bytes, content}`.

## delete_transcript

`transcript_id`, `include_translations` (default true). Destructive.
Returns `{deleted: [transcript_id]}`.

## get_system_info

Read-only, no parameters. Returns versions (server, Python, yt-dlp, MCP SDK,
engines), hardware (OS, CPU, RAM, CUDA devices, Apple Silicon), the ASR plan
for each quality level, available engines, downloaded models, data directory,
storage usage, configuration (secrets masked) and warnings.
