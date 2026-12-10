"""`python -m mcp_media_transcription` — same as the CLI entry point."""

import sys

from .cli import main

sys.exit(main())
