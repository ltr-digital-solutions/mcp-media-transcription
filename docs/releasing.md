# Releasing

Versions follow [Semantic Versioning](https://semver.org/). The version lives
in six places and `tests/test_packaging.py` fails if they disagree:

- `pyproject.toml` (`project.version`)
- `src/mcp_media_transcription/__init__.py` (`__version__`)
- `plugin.json`, `.claude-plugin/plugin.json`, `manifest.json`
- a `## [x.y.z]` heading in `CHANGELOG.md`

Codex and Claude Code cache installed plugins by the manifest version, so
users only receive an update after the version changes.

## Steps

1. Update dependencies if needed. The lock file only accepts packages
   published at least seven days ago; move `exclude-newer` in
   `pyproject.toml` forward deliberately.

   ```bash
   uv lock --upgrade
   uv export --frozen --no-hashes --no-dev --extra engine --no-emit-project --no-header \
     -o src/mcp_media_transcription/engine-requirements.txt
   ```

2. Bump the version in the files listed above and move the `Unreleased`
   entries in `CHANGELOG.md` under the new version with today's date.
3. Run the full checks, including the slow and network tests:

   ```bash
   uv run ruff check . && uv run ruff format --check . && uv run mypy
   uv run pytest -q
   uv run pytest -q -m "slow or network"
   ```

4. Commit, tag and push:

   ```bash
   git commit -am "Release vX.Y.Z"
   git tag vX.Y.Z
   git push origin main vX.Y.Z
   ```

The `Release` workflow checks that the tag matches the manifests, builds the
wheel, the source distribution and the `.mcpb` bundle for Claude Desktop, and
publishes a GitHub release with the matching `CHANGELOG.md` section as notes.

## After the release

- `codex plugin marketplace upgrade ltr-digital-solutions` and
  `claude plugin marketplace update ltr-digital-solutions` pick up the new
  version for plugin users.
- Users of the `uvx` command in their client configuration update the
  version in the archive URL, or run `uvx … setup` again.
