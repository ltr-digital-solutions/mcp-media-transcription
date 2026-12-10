"""App: wires config, storage and the job manager; shared by server and CLI."""

from __future__ import annotations

import logging

from .config import Settings, load_settings
from .jobs import JobManager
from .pipeline import HANDLERS
from .storage import Store

log = logging.getLogger(__name__)


class App:
    def __init__(self, settings: Settings | None = None, *, start_workers: bool = True) -> None:
        self.settings = settings or load_settings()
        self.settings.ensure_dirs()
        self._init_logging()
        self.store = Store(self.settings.db_path)
        self.jobs = JobManager(self.store, self.settings, handlers=HANDLERS, start_workers=start_workers)
        self.jobs.prune_media_cache()
        self.jobs.cleanup_stale_tmp()

    def _init_logging(self) -> None:
        from logging.handlers import RotatingFileHandler

        level = getattr(logging, self.settings.log_level.upper(), logging.INFO)
        root = logging.getLogger("mcp_media_transcription")
        if root.handlers:
            return
        root.setLevel(level)
        sh = logging.StreamHandler()  # stderr; stdout stays clean for stdio MCP
        sh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        root.addHandler(sh)
        try:
            fh = RotatingFileHandler(
                self.settings.home / "logs" / "server.log",
                maxBytes=5_000_000,
                backupCount=3,
                encoding="utf-8",
            )
            fh.setFormatter(sh.formatter)
            root.addHandler(fh)
        except OSError:
            pass

    def close(self) -> None:
        self.jobs.stop()
