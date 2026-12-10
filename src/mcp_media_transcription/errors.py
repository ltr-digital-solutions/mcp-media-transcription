"""Stable error codes surfaced to MCP clients."""

from __future__ import annotations


class MediaError(Exception):
    """Base class for expected, user-facing failures.

    `code` is a stable string the client can match on; `hint` is optional
    actionable advice appended to the tool error text.
    """

    code = "internal_error"

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint

    def tool_text(self) -> str:
        text = f"[{self.code}] {self.message}"
        if self.hint:
            text += f" ({self.hint})"
        return text


class InvalidInput(MediaError):
    code = "invalid_input"


class SourceNotFound(MediaError):
    code = "source_not_found"


class UnsupportedSource(MediaError):
    code = "unsupported_source"


class AccessDenied(MediaError):
    code = "access_denied"


class NoCaptions(MediaError):
    code = "no_captions"


class DownloadFailed(MediaError):
    code = "download_failed"


class MediaDecodeError(MediaError):
    code = "media_error"


class TranscriptionFailed(MediaError):
    code = "transcription_failed"


class EngineUnavailable(MediaError):
    code = "engine_unavailable"


class ModelUnavailable(MediaError):
    code = "model_unavailable"


class JobNotFound(MediaError):
    code = "job_not_found"


class TranscriptNotFound(MediaError):
    code = "transcript_not_found"


class InvalidState(MediaError):
    code = "invalid_state"


class Cancelled(MediaError):
    code = "cancelled"
