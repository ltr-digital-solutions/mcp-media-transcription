# Troubleshooting

Start with the environment check. It reports Python, yt-dlp, the Deno
runtime, the engine, hardware, the model plan and the database:

```bash
uvx --from <pkg> mcp-media-transcription doctor
```

Inside a conversation, ask the assistant to call `get_system_info`. The
server log is `logs/server.log` in the [data directory](configuration.md#data-directory).

## The client says the server failed to start

- **`uv` or `uvx` not found.** Install uv and restart the client. GUI apps on
  macOS don't read your shell profile, so put the absolute path in the
  configuration (`which uvx`, usually `~/.local/bin/uvx`). The Codex and
  Claude Code plugins call `uv`; make sure `uv --version` works in a new
  terminal.
- **Startup timeout on the very first run.** The first start downloads
  Python and the light dependencies. On slow connections this can exceed the
  client's limit (30 s in Codex). Run the same command once in a terminal,
  for example `uvx --from <pkg> mcp-media-transcription --version`, then
  restart the client. Later starts use uv's cache.
- **Corporate proxy or firewall.** uv honours `HTTPS_PROXY` and
  `UV_INDEX_URL`. The server needs access to the content platform,
  `pypi.org`, `files.pythonhosted.org`, `huggingface.co` and `github.com`.

## YouTube

- **`download_failed` mentioning "not a bot".** YouTube is rate-limiting your
  IP address. It is common on VPNs, cloud servers and after many downloads.
  Wait, or try another network. Captions often still work through the
  transcript API when audio downloads are blocked, so `method="captions"` may
  succeed.
- **`access_denied`.** The video is private, members-only, age-restricted,
  region-locked or requires a login. The server does not work around these
  restrictions.
- **Downloads started failing for every video.** YouTube changed something
  and yt-dlp needs an update. The server updates yt-dlp automatically after a
  failure (once a day); to force it, run
  `uvx --from <pkg> mcp-media-transcription update`.
- **Automatic captions have no punctuation.** That's how YouTube publishes
  them. Use `method="asr"` for a punctuated transcript from Whisper.
- **Live streams.** Only finished broadcasts (VODs) can be transcribed.

## Local files

- **`access_denied: Path is outside the allowed directories`.** By default
  the server reads only from your home folder. Add other folders or drives
  with `MMT_ALLOWED_DIRS` (see [configuration.md](configuration.md)).
- **`media_error`.** The file has no audio track or is damaged. Try playing
  it; if it plays, report the format.
- **Sidecar subtitles are ignored.** Local files are transcribed from their
  audio. To use `talk.en.srt` next to `talk.mp4`, pass `method="captions"`.

## Transcription

- **It's slow.** Check the plan in `get_system_info`. On a CPU, use
  `quality="fast"` for drafts, or an NVIDIA GPU or Apple Silicon. The job
  keeps running in the background; you don't need to keep the conversation
  open.
- **Wrong language.** Language detection uses the first 30 seconds. If the
  video opens with music or another language, pass `language="es"` (or the
  right code). For speakers who switch languages, use `language="multi"`.
- **Repeated phrases or text during silence.** A known Whisper behaviour on
  music or long silences. Voice activity detection removes most of it with
  faster-whisper. Try `quality="accurate"`.
- **Wrong speaker count.** Pass `num_speakers` when you know it. Overlapping
  speech and very short turns are hard for any diarization model.
- **The job was interrupted.** If the client closed, the job is requeued
  when the server starts again and continues from its last checkpoint. With
  `MMT_AUTO_RESUME=false`, call `resume_job`.
- **The first local transcription takes minutes before anything happens.**
  The engine (about 400 MB) and the model are being downloaded once.
  `get_job_status` shows the `installing_engine` and `loading_model` stages.
  `setup --client print --prepare` does this in advance.

## GPU not used

- `get_system_info` → `hardware.cuda_devices` must list your GPU. If it's
  empty, check `nvidia-smi` and update the NVIDIA driver (CUDA 12 support is
  required).
- If the job message says it fell back to CPU, look in `server.log` for the
  CUDA error. Deleting `components/cuda` in the data directory forces a
  reinstall of the CUDA libraries.
- `MMT_GPU=off` was set somewhere in your configuration.

## Resetting

Deleting the data directory removes the library, the job queue, cached
audio, models and installed components. The next start recreates it.
