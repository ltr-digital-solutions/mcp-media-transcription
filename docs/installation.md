# Installation

Every method below installs the server from this GitHub repository and runs
it locally over STDIO. The only prerequisite is
[uv](https://docs.astral.sh/uv/getting-started/installation/); see the
[README](../README.en.md#installation) for the one-line installers.

Throughout this page, `<pkg>` stands for the release archive:

```
https://github.com/ltr-digital-solutions/mcp-media-transcription/archive/refs/tags/v0.1.0.zip
```

Pinning a release tag keeps installs reproducible. `uv` does not need Git to
install from an archive URL.

## What happens on first start

1. The client runs `uv`. uv downloads Python 3.12 if no compatible Python is
   installed, creates an environment and installs the light dependencies
   (MCP SDK, yt-dlp with its bundled Deno runtime, the YouTube transcript
   client, feed parser). This takes a few seconds with a warm cache and well
   under the 30-second startup limit that clients such as Codex apply.
2. The first job that needs local speech recognition, diarization or
   translation installs the engine (faster-whisper, CTranslate2, PyAV,
   sherpa-onnx, about 400 MB) into the same environment, then downloads the
   model it needs. Pinned versions come from
   `src/mcp_media_transcription/engine-requirements.txt`.
3. On a machine with an NVIDIA GPU, the cuBLAS and cuDNN libraries (about
   1.2 GB) are installed into the data directory the first time the GPU is
   used.

`mcp-media-transcription setup --client print --prepare` performs steps 2 and
3 up front.

## Codex

### As a plugin (recommended)

The repository root contains an Agent Plugins manifest (`plugin.json`,
`mcp.json`, `skills/`) and a repository marketplace
(`.agents/plugins/marketplace.json`).

Desktop app: **Plugins → Add marketplace**, enter
`ltr-digital-solutions/mcp-media-transcription`, then install
**Media Transcription** from that marketplace.

CLI:

```bash
codex plugin marketplace add ltr-digital-solutions/mcp-media-transcription
codex plugin add media-transcription@ltr-digital-solutions
```

Codex copies the plugin into `~/.codex/plugins/cache/` and starts the server
with `uv run --directory <plugin root> --frozen --no-dev`, using the
committed `uv.lock`. The virtual environment lives in the plugin's data
directory, so plugin updates reuse it.

Update: `codex plugin marketplace upgrade ltr-digital-solutions`.
Remove: `codex plugin remove media-transcription@ltr-digital-solutions`.

### As an MCP server only

```bash
codex mcp add media-transcription -- uvx --from <pkg> mcp-media-transcription
```

or run `uvx --from <pkg> mcp-media-transcription setup --client codex`, which
adds this table to `~/.codex/config.toml` (a backup is written first):

```toml
[mcp_servers.media-transcription]
command = "uvx"
args = ["--from", "<pkg>", "mcp-media-transcription"]
```

## Claude Code

```bash
claude plugin marketplace add ltr-digital-solutions/mcp-media-transcription
claude plugin install media-transcription@ltr-digital-solutions
```

The plugin manifest is in `.claude-plugin/`. Only the MCP server:

```bash
claude mcp add --scope user media-transcription -- uvx --from <pkg> mcp-media-transcription
```

## Claude Desktop

Option 1: download `mcp-media-transcription.mcpb` from the
[releases page](https://github.com/ltr-digital-solutions/mcp-media-transcription/releases)
and open it. The bundle uses the MCPB `uv` server type, so Claude Desktop
installs the dependencies itself.

Option 2: run

```bash
uvx --from <pkg> mcp-media-transcription setup --client claude-desktop
```

It writes the server entry, with the absolute path of `uvx`, into
`claude_desktop_config.json`:

| OS | Path |
| --- | --- |
| Windows | `%APPDATA%\Claude\claude_desktop_config.json` |
| macOS | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| Linux | `~/.config/Claude/claude_desktop_config.json` |

The previous file is kept as `claude_desktop_config.json.bak`. If the
existing file is not valid JSON, the command stops without changing it.
Restart Claude Desktop afterwards.

The Microsoft Store build of Claude Desktop keeps its configuration under
`%LOCALAPPDATA%\Packages\Claude_*\LocalCache\Roaming\Claude\`. If the server
doesn't appear, edit that file by hand with the JSON shown below.

## Cursor

`uvx --from <pkg> mcp-media-transcription setup --client cursor` writes
`~/.cursor/mcp.json`. Or add the JSON below by hand.

## Any other MCP client

```json
{
  "mcpServers": {
    "media-transcription": {
      "command": "uvx",
      "args": ["--from", "<pkg>", "mcp-media-transcription"]
    }
  }
}
```

GUI applications on macOS often don't inherit the shell `PATH`. If the client
reports that `uvx` was not found, use the absolute path from `which uvx`
(typically `~/.local/bin/uvx`). On Windows, `where uvx`.

## Remote deployment (Streamable HTTP)

The same package serves Streamable HTTP:

```bash
MMT_HTTP_TOKEN=change-me uvx --from <pkg> mcp-media-transcription serve --transport http --host 0.0.0.0 --port 8765
```

The endpoint is `http://<host>:8765/mcp`. Clients must send
`Authorization: Bearer <token>`. Without `MMT_HTTP_TOKEN` the server only
binds to `127.0.0.1`. In HTTP mode, local file access is disabled and URLs
that resolve to private networks are rejected; see
[configuration.md](configuration.md#http-transport). Put a TLS-terminating
reverse proxy in front of it for anything beyond a trusted network.

## Updating

| Install method | Update |
| --- | --- |
| Codex plugin | `codex plugin marketplace upgrade ltr-digital-solutions` |
| Claude Code plugin | `claude plugin marketplace update ltr-digital-solutions` |
| `.mcpb` bundle | Open the newer bundle |
| `uvx --from <pkg>` | Change the version in `<pkg>`, or rerun `setup` from the new version |

yt-dlp changes often because platforms change. When a download fails, the
server checks PyPI (at most once a day) for a newer yt-dlp and installs it
into `components/ytdlp` in the data directory. `mcp-media-transcription
update` does it on demand. Set `MMT_YTDLP_AUTO_UPDATE=false` to disable.

## Uninstalling

Remove the server from your client, then delete the data directory
(transcripts, models and caches): `%LOCALAPPDATA%\mcp-media-transcription`
on Windows, `~/Library/Application Support/mcp-media-transcription` on
macOS, `~/.local/share/mcp-media-transcription` on Linux. Whisper models
live in the Hugging Face cache (`~/.cache/huggingface/hub`) unless you set
`MMT_MODELS_DIR`.

## Validation status

Checked for v0.1.0 on Windows 11 (x86-64, CPU only), with isolated client
configuration directories:

- **Codex CLI 0.172.0**: `codex plugin marketplace add` with the repository,
  then `codex plugin add media-transcription@ltr-digital-solutions`. Codex
  installed the plugin into its cache and `codex mcp get` resolved the server
  to `uv run --directory <cache>/0.1.0 --frozen --no-dev ...` with
  `PLUGIN_ROOT`, `PLUGIN_DATA` and `UV_PROJECT_ENVIRONMENT` expanded. Running
  that exact command, environment and working directory with an empty uv
  cache, the server answered `tools/list` after 5.9 s and transcribed a
  YouTube video. Codex itself only starts MCP servers inside a signed-in
  session, which this test did not open.
- **Claude Code 2.1.334**: `claude plugin validate` passes; after
  `claude plugin marketplace add` and `claude plugin install`, the client's
  own health check (`claude mcp list`) reports the server as connected.
- `scripts/check_plugin_launch.py` reproduces both launches; the CI workflow runs it on
  Windows, macOS (Apple Silicon) and Linux.

Not validated by hand: Claude Desktop with the `.mcpb` bundle, the Codex
desktop app UI, NVIDIA CUDA inference and mlx-whisper on a physical Mac.
Reports are welcome.
