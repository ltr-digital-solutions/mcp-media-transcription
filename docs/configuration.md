# Configuration

The server works without configuration. Settings are read, from lowest to
highest priority, from built-in defaults, `config.toml` in the data
directory, and environment variables starting with `MMT_`. Unknown keys in
`config.toml` and invalid values stop the server with an error naming the
setting.

## Settings

| Environment variable | `config.toml` key | Default | Description |
| --- | --- | --- | --- |
| `MMT_HOME` | — | platform data dir | Data directory (see below) |
| `MMT_ALLOWED_DIRS` | `allowed_dirs` | home folder + data dir | Folders local media may be read from and exports written to. Separate entries with `;` on Windows and `:` elsewhere; a list in TOML |
| `MMT_ALLOW_LOCAL_FILES` | `allow_local_files` | `true` (`false` in HTTP mode) | Allow local file paths as sources |
| `MMT_DEFAULT_QUALITY` | `default_quality` | `balanced` | Quality used when a request doesn't specify one |
| `MMT_GPU` | `gpu` | `auto` | `auto` uses CUDA when present, `on` requires it (falls back to CPU with a warning), `off` never uses it |
| `MMT_MODELS_DIR` | `models_dir` | Hugging Face cache | Where Whisper models are stored |
| `MMT_WORKERS` | `workers` | `2` | Jobs processed in parallel per server process. Model inference still runs one job at a time |
| `MMT_AUTO_RESUME` | `auto_resume` | `true` | Requeue jobs interrupted by a crash or restart automatically. With `false` they stay `interrupted` until `resume_job` |
| `MMT_ASR_WINDOW_SECONDS` | `asr_window_seconds` | `600` | Length of each speech-recognition window and checkpoint |
| `MMT_MAX_DOWNLOAD_GB` | `max_download_gb` | `8` | Largest media file to download |
| `MMT_MEDIA_CACHE_MAX_GB` | `media_cache_max_gb` | `10` | Size limit of the audio cache; least recently used files go first |
| `MMT_KEEP_AUDIO` | `keep_audio` | `false` | Keep the 16 kHz audio of finished jobs (faster re-transcription, more disk) |
| `MMT_YTDLP_AUTO_UPDATE` | `ytdlp_auto_update` | `true` | Install a newer yt-dlp after a failed download, at most once a day |
| `MMT_BLOCK_PRIVATE_NETWORKS` | `block_private_networks` | `false` (`true` in HTTP mode) | Reject URLs that resolve to loopback, private or link-local addresses |
| `MMT_HTTP_TOKEN` | `http_token` | unset | Bearer token for the HTTP transport. Required to listen on anything but loopback |
| `MMT_LOG_LEVEL` | `log_level` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |

Example `config.toml`:

```toml
allowed_dirs = ["D:/Recordings", "C:/Users/me/Videos"]
default_quality = "accurate"
keep_audio = true
```

Example client entry with environment variables (`<pkg>` is the release
archive URL from [installation.md](installation.md)):

```json
{
  "mcpServers": {
    "media-transcription": {
      "command": "uvx",
      "args": ["--from", "<pkg>", "mcp-media-transcription"],
      "env": { "MMT_ALLOWED_DIRS": "D:\\Recordings;C:\\Users\\me" }
    }
  }
}
```

## Data directory

| OS | Default |
| --- | --- |
| Windows | `%LOCALAPPDATA%\mcp-media-transcription` |
| macOS | `~/Library/Application Support/mcp-media-transcription` |
| Linux | `~/.local/share/mcp-media-transcription` (or under `$XDG_DATA_HOME`) |

```
library.db          transcripts, segments, search index, jobs (SQLite)
config.toml         optional settings
cache/media/        downloaded audio converted to 16 kHz WAV
cache/tmp/          per-job working files
exports/            default export folder
models/             diarization and translation models
components/         on-demand packages: newer yt-dlp, CUDA libraries
logs/server.log     rotating log (5 MB x 3)
```

Several clients can run the server at the same time. They share the library
and the job queue safely.

## Disk usage

- Audio cache: 16 kHz mono WAV uses about 115 MB per hour of media. It is
  deleted when a job finishes, unless `keep_audio` is set, and kept for
  interrupted or failed jobs so they can resume. Files unused for seven days
  are removed.
- Whisper models: small 0.5 GB, large-v3-turbo 1.6 GB, large-v3 3 GB.
- Diarization models: 35 MB. Translation: M2M-100 0.5 GB, MADLAD-400 3 GB.
- Engine packages: about 400 MB; CUDA libraries about 1.2 GB.

## HTTP transport

`mcp-media-transcription serve --transport http [--host H] [--port P]`
serves Streamable HTTP at `/mcp`. The tools and the transcription engine are
the same as in STDIO mode. The differences:

- Listening on anything other than `127.0.0.1`, `localhost` or `::1`
  requires `MMT_HTTP_TOKEN`; requests without `Authorization: Bearer <token>`
  get HTTP 401.
- `allow_local_files` defaults to `false`, because paths would refer to the
  server's disk, not the user's.
- `block_private_networks` defaults to `true` and yt-dlp's generic extractor
  is disabled, so the server can't be used to reach internal services.
- The MCP SDK's DNS rebinding protection is active for loopback hosts.

Both defaults can be overridden with their environment variables if you
know what you're doing.
