# Contributing

Thanks for helping. Bug reports, platform reports (especially CUDA and Apple
Silicon results) and pull requests are welcome.

## Development setup

You need [uv](https://docs.astral.sh/uv/) and Git.

```bash
git clone https://github.com/ltr-digital-solutions/mcp-media-transcription
cd mcp-media-transcription
uv sync --all-extras
uv run mcp-media-transcription doctor
```

`--all-extras` installs the transcription engine, which end users get on
demand the first time they need it.

## Checks

Run these before opening a pull request. CI runs the same commands on
Windows, macOS and Linux.

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest -q
```

Slow tests download models and network tests reach YouTube, archive.org and
GitHub. They are skipped by default:

```bash
uv run pytest -q -m "slow or network"
```

To check that the server starts the way Codex and Claude Code launch plugins:

```bash
uv run python scripts/check_plugin_launch.py --host codex
uv run python scripts/check_plugin_launch.py --host claude-code
```

## Guidelines

- Read [docs/architecture.md](docs/architecture.md) first. It explains where
  things live and why.
- Transcripts must stay complete and faithful. Never add code that
  summarises, filters, censors or "cleans up" spoken content.
- Respect platform access controls. Pull requests that add cookie extraction,
  DRM circumvention, login bypasses or similar will not be merged.
- New platforms go in `sources/`, new ASR engines in `engines/`. Neither
  should need changes in the job manager or the MCP layer.
- Keep dependencies minimal. New dependencies need a reason in the pull
  request and must have been published for at least seven days
  (`[tool.uv] exclude-newer` enforces this for the lock file).
- Keep the engine requirements in sync after changing dependencies:
  `uv lock`, then regenerate `src/mcp_media_transcription/engine-requirements.txt`
  as described in [docs/releasing.md](docs/releasing.md).
- Add tests for behaviour changes. Use generated audio, not committed media.
- Update `CHANGELOG.md` under `Unreleased`.

## Reporting bugs

Include the output of `uv run mcp-media-transcription doctor` (or the
`get_system_info` tool), your MCP client, the source you tried (if it is
public) and the relevant lines from `logs/server.log` in the data directory.
