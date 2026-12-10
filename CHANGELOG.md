# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-12-09

First public release.

### Added

- MCP server over STDIO with optional Streamable HTTP transport.
- Tools: `get_media_info`, `transcribe`, `transcribe_collection`,
  `get_job_status`, `list_jobs`, `cancel_job`, `resume_job`,
  `list_transcripts`, `read_transcript`, `search_transcripts`,
  `translate_transcript`, `export_transcript`, `delete_transcript`,
  `get_system_info`.
- Sources: YouTube videos, playlists and channels; other sites supported by
  yt-dlp (Vimeo, Twitch VODs and more); podcast RSS/Atom feeds and Apple
  Podcasts links; direct media URLs; local audio and video files.
- Automatic method selection: manual captions, then automatic captions, then
  local speech recognition, or a method chosen by the user.
- Local speech recognition with faster-whisper (CPU and NVIDIA CUDA) and
  mlx-whisper (Apple Silicon), with hardware detection and quality presets.
- Speaker diarization with sherpa-onnx, word timestamps, language detection.
- Local translation with M2M-100 or MADLAD-400, keeping the original.
- SQLite library with full-text search, persistent job queue with progress,
  cancellation, checkpoints and automatic recovery after restarts.
- Exports to Markdown, TXT, JSON, SRT and VTT.
- Installation as a Codex plugin, Claude Code plugin and Claude Desktop
  extension (`.mcpb`), or through `uvx` in any MCP client.
- On-demand installation of the transcription engine, CUDA libraries and
  yt-dlp updates.

### Known limitations

- Diarization over-splits speakers on long recordings unless `num_speakers`
  is given (see docs/hardware.md).
- Vimeo now requires a login for most videos through yt-dlp; such videos are
  reported as `access_denied`.
- NVIDIA CUDA and Apple Silicon (mlx-whisper) paths are covered by unit tests
  but were not run on real hardware for this release.
