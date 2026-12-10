# mcp-media-transcription

An MCP server that gives AI assistants complete transcripts of YouTube videos,
playlists, channels, podcasts and local audio or video files. Everything runs
on your computer: no accounts, API keys, paid services or servers of ours.

[![CI](https://github.com/ltr-digital-solutions/mcp-media-transcription/actions/workflows/ci.yml/badge.svg)](https://github.com/ltr-digital-solutions/mcp-media-transcription/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

[Documentación en español](docs/es/README.md)

- Uses the captions published with a video when they exist, and transcribes
  the audio locally with Whisper when they don't (or when you ask for higher
  accuracy).
- Handles media of any length. Long jobs run in the background, report
  progress, survive restarts and can be cancelled or resumed.
- Timestamps, automatic language detection and optional speaker labels.
- Full-text search across everything you have transcribed.
- Local translation that keeps the original transcript.
- Exports to Markdown, TXT, JSON, SRT and VTT.
- Works with Codex, Claude Desktop, Claude Code, Cursor and any other MCP
  client, on Windows, macOS (including Apple Silicon) and Linux.

Transcripts are complete and literal. The server never summarises, rewrites
or drops content; summarising is left to you and your assistant.

## Contents

- [Requirements](#requirements)
- [Installation](#installation)
- [Usage](#usage)
- [How a transcript is produced](#how-a-transcript-is-produced)
- [Tools](#tools)
- [Hardware and performance](#hardware-and-performance)
- [Configuration](#configuration)
- [Privacy and content rights](#privacy-and-content-rights)
- [Troubleshooting](#troubleshooting)
- [Development](#development)

## Requirements

The only thing to install yourself is [uv](https://docs.astral.sh/uv/), a
Python package manager. uv downloads a suitable Python and all dependencies
the first time the server starts.

```bash
# macOS and Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
```

```powershell
# Windows
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

You can also use `brew install uv` or `winget install astral-sh.uv`. Restart
your MCP client afterwards so it sees `uv` on the `PATH`.

FFmpeg is not needed. Audio decoding uses the FFmpeg libraries bundled with
PyAV.

## Installation

Pick your client. Each method installs from this GitHub repository; nothing
needs to be cloned or edited. [docs/installation.md](docs/installation.md)
has more detail, including updates and uninstalling.

### Codex (ChatGPT desktop app, Codex CLI)

The repository is a plugin marketplace. In the desktop app, open
**Plugins**, add the marketplace `ltr-digital-solutions/mcp-media-transcription`
and install **Media Transcription**. From a terminal:

```bash
codex plugin marketplace add ltr-digital-solutions/mcp-media-transcription
codex plugin add media-transcription@ltr-digital-solutions
```

The plugin bundles the MCP server and a skill that teaches Codex the
workflow.

To add only the MCP server:

```bash
codex mcp add media-transcription -- uvx --from https://github.com/ltr-digital-solutions/mcp-media-transcription/archive/refs/tags/v0.1.0.zip mcp-media-transcription
```

### Claude Code

```bash
claude plugin marketplace add ltr-digital-solutions/mcp-media-transcription
claude plugin install media-transcription@ltr-digital-solutions
```

Or only the MCP server:

```bash
claude mcp add --scope user media-transcription -- uvx --from https://github.com/ltr-digital-solutions/mcp-media-transcription/archive/refs/tags/v0.1.0.zip mcp-media-transcription
```

### Claude Desktop

Download `mcp-media-transcription.mcpb` from the
[latest release](https://github.com/ltr-digital-solutions/mcp-media-transcription/releases/latest)
and open it, or drag it into **Settings → Extensions**.

Alternatively, let the server write the configuration for you (it backs up
the existing file first):

```bash
uvx --from https://github.com/ltr-digital-solutions/mcp-media-transcription/archive/refs/tags/v0.1.0.zip mcp-media-transcription setup --client claude-desktop
```

Restart Claude Desktop afterwards.

### Cursor, Windsurf, VS Code and other clients

Add this server to the client's MCP configuration:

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

If the client can't find `uvx`, use its absolute path (`which uvx` or
`where uvx`).

### First use

The server starts in a few seconds because it installs only the light
dependencies at first. The first time it needs to transcribe audio itself, it
installs the local engine (about 400 MB) and downloads the Whisper model
(0.5–3 GB depending on quality). Both happen once, inside the job, and
`get_job_status` reports them. Captions-only transcripts never need them.

To do it ahead of time:

```bash
uvx --from https://github.com/ltr-digital-solutions/mcp-media-transcription/archive/refs/tags/v0.1.0.zip mcp-media-transcription setup --client print --prepare
```

## Usage

Talk to your assistant normally. Some examples:

> Transcribe https://www.youtube.com/watch?v=jNQXAC9IVRw in full.

> Transcribe this interview with speaker labels and export it as SRT:
> C:\Users\me\Videos\interview.mp4

> Transcribe the last 10 episodes of https://feeds.example.org/podcast.xml
> and tell me in which episodes they talk about the budget.

> Use local speech recognition instead of YouTube's automatic captions for
> this video, quality accurate.

> Translate transcript tr_abc123 into Spanish and export both versions as
> Markdown.

More scenarios, including the tool calls they produce, are in
[docs/examples.md](docs/examples.md).

Long jobs keep running while you do other things. Ask "how is the
transcription going?" and the assistant checks `get_job_status`. If you close
the client, the job resumes from its last checkpoint the next time the server
starts.

## How a transcript is produced

With the default `method="auto"`:

1. Captions written by the uploader in the spoken language, if any.
2. Otherwise, the platform's automatic captions in the spoken language
   (YouTube's speech recognition). Set `accept_auto_captions=false` or
   `method="asr"` to skip them.
3. Otherwise, the audio is downloaded (audio-only stream) and transcribed
   locally with Whisper, in windows of ten minutes that are checkpointed to
   disk.

Machine-translated caption tracks are never used as a transcript. With
`diarize=true` the audio is also analysed to label speakers, which works on
top of captions as well. Local files always use speech recognition unless you
ask for their subtitle sidecar files with `method="captions"`.

## Tools

| Tool | What it does |
| --- | --- |
| `get_media_info` | Title, duration, chapters, caption tracks or playlist/feed entries, without transcribing |
| `transcribe` | Transcribe one video, audio file, URL or local file |
| `transcribe_collection` | Transcribe a playlist, channel or podcast feed |
| `get_job_status`, `list_jobs` | Progress, ETA, results and errors |
| `cancel_job`, `resume_job` | Stop a job or continue one that was interrupted, failed or cancelled |
| `list_transcripts`, `read_transcript` | Browse the library and read transcripts page by page |
| `search_transcripts` | Find where something was said, with timestamps |
| `translate_transcript` | Translate locally into a new, linked transcript |
| `export_transcript` | Write Markdown, TXT, JSON, SRT or VTT files |
| `delete_transcript` | Remove a transcript and its translations |
| `get_system_info` | Hardware, engines, models, storage and versions |

Parameters, outputs and error codes: [docs/tools.md](docs/tools.md).

## Hardware and performance

The server detects your hardware and chooses the engine and model:

| Hardware | Engine | Default model (`quality="balanced"`) |
| --- | --- | --- |
| NVIDIA GPU (CUDA) | faster-whisper, float16 | large-v3-turbo |
| Apple Silicon | mlx-whisper (Metal) | whisper-large-v3-turbo |
| CPU with 8+ threads and 8+ GB RAM | faster-whisper, int8 | large-v3-turbo |
| Smaller CPU | faster-whisper, int8 | small |

`quality="fast"` and `"accurate"` move one step down or up. On a 16-thread
desktop CPU, `large-v3-turbo` transcribed 10–28 minute recordings at
1.5–1.9 times realtime (about 35 minutes for one hour of audio) and `small`
about 3.4 times realtime. A GPU or Apple Silicon is much faster. The CUDA
libraries are installed automatically the first time a GPU is used.

Requirements, measurements and how to pick models:
[docs/hardware.md](docs/hardware.md).

## Configuration

Nothing needs configuring. To change defaults, set environment variables in
your client's server entry or create `config.toml` in the data directory.
The most useful settings:

| Variable | Default | Purpose |
| --- | --- | --- |
| `MMT_ALLOWED_DIRS` | your home folder | Folders the server may read media from and export to |
| `MMT_DEFAULT_QUALITY` | `balanced` | `fast`, `balanced` or `accurate` |
| `MMT_GPU` | `auto` | `auto`, `on` or `off` |
| `MMT_HOME` | see below | Data directory |

Data is stored in `%LOCALAPPDATA%\mcp-media-transcription` (Windows),
`~/Library/Application Support/mcp-media-transcription` (macOS) or
`~/.local/share/mcp-media-transcription` (Linux). All settings, the HTTP
transport for remote deployments and the data layout are described in
[docs/configuration.md](docs/configuration.md).

## Privacy and content rights

Media and transcripts stay on your computer. The server only connects to the
platform you point it at, and to Hugging Face, GitHub and PyPI to download
models and packages.

Only transcribe content you are allowed to access and process. The server
does not bypass logins, paywalls, DRM, age gates or region locks, does not
read browser cookies, and reports such content as `access_denied`. Platform
terms of service still apply to you; some platforms restrict automated
downloads. Speech recognition output can contain errors, especially with
noisy audio, overlapping speech or uncommon names.

## Troubleshooting

Run the built-in check first:

```bash
uvx --from https://github.com/ltr-digital-solutions/mcp-media-transcription/archive/refs/tags/v0.1.0.zip mcp-media-transcription doctor
```

Common problems (client can't find `uv`, YouTube rate limiting, slow
transcription, GPU not used) are covered in
[docs/troubleshooting.md](docs/troubleshooting.md).

## Development

```bash
git clone https://github.com/ltr-digital-solutions/mcp-media-transcription
cd mcp-media-transcription
uv sync --all-extras
uv run pytest -q
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and
[docs/architecture.md](docs/architecture.md). Security issues:
[SECURITY.md](SECURITY.md). Changes: [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE) © LTR Digital Solutions.

Models downloaded at runtime have their own licences: Whisper (MIT),
pyannote segmentation 3.0 (MIT), WeSpeaker ResNet34 trained on VoxCeleb (CC BY 4.0), M2M-100
(MIT) and MADLAD-400 (Apache-2.0).
