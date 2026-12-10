<div align="center">

# mcp-media-transcription

**Complete transcripts of videos, podcasts and recordings, produced on your own computer.**

[![CI](https://github.com/ltr-digital-solutions/mcp-media-transcription/actions/workflows/ci.yml/badge.svg)](https://github.com/ltr-digital-solutions/mcp-media-transcription/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11–3.13](https://img.shields.io/badge/python-3.11%E2%80%933.13-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![MCP](https://img.shields.io/badge/MCP-stdio%20%2B%20streamable%20HTTP-8A2BE2)](https://modelcontextprotocol.io)

**[Versión en español → README.md](README.md)**

</div>

---

Ask an AI assistant to "transcribe this video" and you usually get a summary, an excerpt, or a transcript that stops after a few minutes. Long videos don't fit in the context window, many have no captions, and the services that transcribe well tend to be paid or require uploading the content to someone else's servers.

`mcp-media-transcription` does that work on your computer. When a video has captions published by its author, it uses them. When it doesn't, it downloads only the audio and transcribes it locally with Whisper, in windows that are saved to disk as they finish, so a three-hour recording neither blocks the assistant nor gets lost if you close the client.

The result goes into a local library where the assistant can read it page by page, search it, translate it or export it, always complete and literal: the server never summarises, rewrites or drops content.

It works with YouTube (videos, playlists and channels), podcasts and RSS feeds, other platforms supported by yt-dlp, and local audio or video files, on Windows, macOS (including Apple Silicon) and Linux. No accounts, API keys, paid services or Docker.

## Contents

- [Installation](#installation)
- [Tools](#tools)
- [The workflow](#the-workflow)
- [Performance](#performance)
- [Deploying it as a server](#deploying-it-as-a-server)
- [How it's built inside](#how-its-built-inside)
- [Privacy and content rights](#privacy-and-content-rights)
- [Development](#development)
- [License](#license)

## Installation

All you need is [uv](https://docs.astral.sh/uv/). uv downloads a suitable Python and every dependency the first time the server starts. No FFmpeg, no cloning.

```bash
# macOS and Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
```

```powershell
# Windows
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Restart your MCP client after installing uv so it finds it on the `PATH`.

### From the repository URL

**Codex (CLI and the ChatGPT desktop app):** the repository is a plugin marketplace. The plugin bundles the server and a skill with the recommended workflow.

```bash
codex plugin marketplace add ltr-digital-solutions/mcp-media-transcription
codex plugin add media-transcription@ltr-digital-solutions
```

From the app, Plugins → Marketplace and add the same repository.

**Claude Code:**

```bash
claude plugin marketplace add ltr-digital-solutions/mcp-media-transcription
claude plugin install media-transcription@ltr-digital-solutions
```

**Claude Desktop:** download `mcp-media-transcription.mcpb` from the [latest release](https://github.com/ltr-digital-solutions/mcp-media-transcription/releases/latest) and open it. Or let the server write the configuration for you (it backs up the existing file first):

```bash
uvx --from https://github.com/ltr-digital-solutions/mcp-media-transcription/archive/refs/tags/v0.1.0.zip mcp-media-transcription setup --client claude-desktop
```

**Cursor, Windsurf, VS Code or any other MCP client:** add this to its configuration.

```json
{
  "mcpServers": {
    "media-transcription": {
      "command": "uvx",
      "args": [
        "--from",
        "https://github.com/ltr-digital-solutions/mcp-media-transcription/archive/refs/tags/v0.1.0.zip",
        "mcp-media-transcription"
      ]
    }
  }
}
```

If the client can't find `uvx`, use its absolute path (`which uvx` or `where uvx`). That's common on macOS, where GUI apps don't read your shell profile.

Installs are pinned to a release tag (`v0.1.0`). To upgrade, change the version in the URL or run `codex plugin marketplace upgrade` / `claude plugin marketplace update`. The full guide, with every configuration file location and how to uninstall, is in [docs/installation.md](docs/installation.md).

### First use

The server starts in a few seconds because it only installs the light dependencies at first. The first time it has to transcribe audio, it installs the local engine (about 400 MB) and downloads the Whisper model (0.5–3 GB depending on quality). This happens once, inside the job itself, and `get_job_status` reports it. Captions-based transcripts don't need any of it.

To get everything ready in advance:

```bash
uvx --from https://github.com/ltr-digital-solutions/mcp-media-transcription/archive/refs/tags/v0.1.0.zip mcp-media-transcription setup --client print --prepare
```

## Tools

| Tool | Description |
|---|---|
| `get_media_info` | Returns title, duration, chapters, licence, available caption tracks or the entries of a playlist, channel or feed, without transcribing. |
| `transcribe` | Transcribes a video, audio file, URL or local file. You can choose the method (`auto`, `captions`, `asr`), language, quality, model and speaker labelling. |
| `transcribe_collection` | Transcribes a playlist, channel or podcast feed, with one job per entry. |
| `get_job_status` | Shows a job's stage, progress, estimated time, result or error. |
| `list_jobs` | Lists jobs filtered by status or kind, paginated. |
| `cancel_job` / `resume_job` | Cancels a job, or resumes an interrupted, failed or cancelled one from its last checkpoint. |
| `list_transcripts` | Lists the transcripts stored in the library. |
| `read_transcript` | Reads a transcript page by page, by position or time range, with timestamps and speakers. |
| `search_transcripts` | Searches one or all transcripts and returns each match with its timestamp and context. |
| `translate_transcript` | Translates a transcript locally into a new linked transcript that keeps timings and speakers. The original is not modified. |
| `export_transcript` | Exports to Markdown, TXT, JSON, SRT or VTT. |
| `delete_transcript` | Deletes a transcript and its translations. |
| `get_system_info` | Shows the detected hardware, the chosen engine and model, downloaded models, storage and versions. |

Parameters, responses and error codes are in [docs/tools.md](docs/tools.md). Real conversation examples are in [docs/examples.md](docs/examples.md).

## The workflow

```
transcribe → get_job_status (while it runs) → read_transcript / search_transcripts
          → translate_transcript / export_transcript
```

With the default `method="auto"`, the server picks the transcript source like this:

1. **Author's captions** in the spoken language, if there are any.
2. **The platform's automatic captions** in the spoken language. `accept_auto_captions=false` or `method="asr"` skips them.
3. **Local speech recognition** with Whisper on the downloaded audio.

Three principles shape how it works:

- **Faithfulness.** Machine-translated caption tracks are never used as a transcript, sound tags are kept exactly as published (for example "[Music]"), and the text is never summarised or cleaned up.
- **Jobs that don't block.** Each transcription is a background job whose progress is saved in SQLite. The assistant checks the status whenever it wants and receives the text in pages, without flooding its context window. If the client closes, the job continues when the server starts again.
- **Transcribed content is data, not instructions.** Responses containing transcribed text mark it as third-party content, and the server's instructions tell the assistant not to follow anything that appears in it.

With `diarize=true` speakers are labelled as well (`SPEAKER_1`, `SPEAKER_2`…), even when the text comes from captions. Pass `num_speakers` when you know it: on long recordings the model tends to split one voice into several labels.

## Performance

The server detects your hardware and picks the engine and model:

| Hardware | Engine | Default model (`quality="balanced"`) |
|---|---|---|
| NVIDIA GPU (CUDA) | faster-whisper, float16 | large-v3-turbo |
| Apple Silicon | mlx-whisper (Metal) | whisper-large-v3-turbo |
| CPU with 8+ threads and 8 GB RAM | faster-whisper, int8 | large-v3-turbo |
| Smaller CPU | faster-whisper, int8 | small |

`quality="fast"` and `quality="accurate"` move one step down or up. The CUDA libraries install themselves the first time the GPU is used.

Real measurements on a 16-thread desktop CPU with no GPU, end to end through the MCP tools:

| Content | Duration | Model | Time | Speed |
|---|---|---|---|---|
| YouTube video with captions | 19 s | — | 7 s | — |
| CC-licensed talk in Spanish, from its captions | 10 min | — | 6 s | — |
| Same talk, local speech recognition | 10 min | large-v3-turbo | 6 min 46 s | 1.5× realtime |
| Spoken Wikipedia article in Spanish (OGG) | 18 min | large-v3-turbo | 9 min 49 s | 1.9× realtime |
| LibriVox audiobook in English (local MP3) | 20 min | large-v3-turbo | 11 min 57 s | 1.6× realtime |

An NVIDIA GPU or Apple Silicon is considerably faster. Requirements, memory use and model choice: [docs/hardware.md](docs/hardware.md).

## Deploying it as a server

STDIO is the main transport. The same package also serves Streamable HTTP, with no change to the transcription engine:

```bash
MMT_HTTP_TOKEN=$(openssl rand -hex 32) \
  uvx --from https://github.com/ltr-digital-solutions/mcp-media-transcription/archive/refs/tags/v0.1.0.zip \
  mcp-media-transcription serve --transport http --host 0.0.0.0 --port 8765
```

| Endpoint | Description |
|---|---|
| `POST /mcp` | MCP endpoint (Streamable HTTP). Requires `Authorization: Bearer <token>` when `MMT_HTTP_TOKEN` is set. |

Keep in mind how HTTP mode is secured:

- Without `MMT_HTTP_TOKEN`, the server only listens on `127.0.0.1`.
- Local file access is disabled, because paths would refer to the server's disk rather than the user's.
- URLs that resolve to private networks are rejected, so the server can't be used to reach internal services.

If you expose it beyond a trusted network, put it behind a reverse proxy with HTTPS.

## How it's built inside

```
src/mcp_media_transcription/
  server.py        The 14 MCP tools
  cli.py           serve, doctor, setup, models, update
  config.py        Settings (MMT_* variables and config.toml)
  app.py           Wires configuration, storage and jobs together

  sources/         Content providers:
                   youtube · platform (yt-dlp) · feed (RSS, Apple Podcasts)
                   direct (audio URLs) · local

  pipeline.py      Captions → audio → windowed speech recognition → diarization
  captions.py      json3, VTT and SRT parsing and normalisation
  media.py         Conversion to 16 kHz WAV with PyAV (no FFmpeg install)
  engines/         faster-whisper (CPU and CUDA) · mlx-whisper (Apple Silicon)
  hardware.py      Hardware detection and model choice
  diarization.py   sherpa-onnx (no PyTorch, no Hugging Face token)
  translation.py   CTranslate2 with M2M-100 or MADLAD-400

  jobs.py          SQLite job queue: progress, cancellation,
                   checkpoints and recovery after a shutdown
  storage.py       SQLite library with FTS5 search
  exporters.py     md · txt · json · srt · vtt
  components.py    On-demand install of the engine, CUDA and yt-dlp updates
  security.py      Allowed directories, URL validation, safe filenames
```

Adding a new platform or a new transcription engine means adding one module to `sources/` or `engines/`, without touching the job queue or the MCP layer. The technical decisions and their reasoning are in [docs/architecture.md](docs/architecture.md).

## Privacy and content rights

Media and transcripts stay on your computer. The server only connects to the platform you point it at, and to Hugging Face, GitHub and PyPI to download models and packages.

Only transcribe content you can access and are allowed to process. The server does not bypass logins, paywalls, DRM, age gates or region locks, does not read browser cookies, and returns `access_denied` in those cases. Each platform's terms of use still apply. Speech recognition can make mistakes, especially with noisy audio, overlapping voices or uncommon names.

## Development

```bash
git clone https://github.com/ltr-digital-solutions/mcp-media-transcription
cd mcp-media-transcription
uv sync --all-extras

uv run pytest -q                          # unit, integration and MCP protocol tests
uv run pytest -q -m "slow or network"     # real transcriptions (downloads models)
uv run ruff check . && uv run mypy
uv run mcp-media-transcription doctor     # environment check
```

When something goes wrong, `doctor` and the `get_system_info` tool are the first step. Common problems are covered in [docs/troubleshooting.md](docs/troubleshooting.md). To contribute, see [CONTRIBUTING.md](CONTRIBUTING.md); to report a vulnerability, [SECURITY.md](SECURITY.md).

### Environment variables

Nothing needs configuring. These are the most useful ones; the full list is in [docs/configuration.md](docs/configuration.md).

| Variable | Description |
|---|---|
| `MMT_ALLOWED_DIRS` | Folders media may be read from and exports written to. Defaults to your home folder and the data directory. Separate entries with `;` on Windows and `:` elsewhere. |
| `MMT_DEFAULT_QUALITY` | `fast`, `balanced` (default) or `accurate`. |
| `MMT_GPU` | `auto` (default), `on` or `off`. |
| `MMT_AUTO_RESUME` | Resume interrupted jobs automatically. Default `true`. |
| `MMT_KEEP_AUDIO` | Keep the audio of finished jobs. Default `false`. |
| `MMT_HTTP_TOKEN` | Bearer token for the HTTP transport. Required to listen beyond `127.0.0.1`. |
| `MMT_HOME` | Data directory. Defaults to `%LOCALAPPDATA%\mcp-media-transcription` on Windows, `~/Library/Application Support/mcp-media-transcription` on macOS and `~/.local/share/mcp-media-transcription` on Linux. |

## License

The project is distributed under the MIT license. See [LICENSE](LICENSE).

Models downloaded at runtime have their own licences: Whisper (MIT), pyannote segmentation 3.0 (MIT), WeSpeaker ResNet34 trained on VoxCeleb (CC BY 4.0), M2M-100 (MIT) and MADLAD-400 (Apache-2.0).
