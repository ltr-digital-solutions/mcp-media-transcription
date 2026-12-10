# Security policy

## Supported versions

Security fixes are released for the latest minor version. Upgrade to the most
recent release before reporting a problem.

## Reporting a vulnerability

Please report vulnerabilities privately through
[GitHub security advisories](https://github.com/ltr-digital-solutions/mcp-media-transcription/security/advisories/new).
Do not open a public issue. Include the version, operating system, MCP client,
steps to reproduce and the impact you observed.

You can expect an acknowledgement within five working days. Once a fix is
ready we publish a release and an advisory that credits you, unless you prefer
to stay anonymous.

## Threat model

The server runs on your computer with your user's permissions and is driven
by an AI assistant. The main risks it defends against are:

- **Prompt injection through transcripts.** Transcribed speech, video titles
  and descriptions are third-party content. Tool results label them as such
  and the server instructions tell the assistant to treat them as data.
  Nothing in a transcript can trigger an action by itself.
- **File system access.** Local media can only be read from, and exports
  written to, the directories in `MMT_ALLOWED_DIRS` (your home directory by
  default) or the server's data directory. Paths are resolved, symlinks
  included, before the check. Exports never overwrite files unless asked to.
- **Network access.** Only `http` and `https` URLs are accepted. In HTTP
  transport mode, or with `MMT_BLOCK_PRIVATE_NETWORKS=true`, URLs that
  resolve to loopback, private, link-local or reserved addresses are rejected
  and redirects are re-checked.
- **Process execution.** yt-dlp runs as a subprocess with an argument list
  (no shell), `--ignore-config` and no cookies. No other external programs
  run except `nvidia-smi` for hardware detection and `uv`/`pip` when an
  on-demand component is installed.
- **Downloads.** Diarization models are verified with SHA-256. Archives are
  extracted with Python's `data` filter, which blocks path traversal.
- **Remote deployment.** The HTTP transport binds to `127.0.0.1` by default
  and refuses to listen on other interfaces without `MMT_HTTP_TOKEN`.
  Local file access is disabled in HTTP mode.

## Out of scope

- Content you are not allowed to access. The server does not bypass logins,
  paywalls, DRM, age gates or region locks, and such reports are not
  vulnerabilities.
- Vulnerabilities in yt-dlp, FFmpeg/PyAV, CTranslate2, ONNX Runtime or the
  models themselves; report those upstream. We will update the dependency.
