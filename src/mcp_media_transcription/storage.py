"""SQLite storage: transcripts, segments, FTS5 search, jobs, media cache.

One Store per process; connections are per-thread. WAL + busy_timeout make
it safe for several server processes sharing one data directory.
"""

from __future__ import annotations

import base64
import contextlib
import json
import secrets
import sqlite3
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .models import Segment, TranscriptSummary

SCHEMA_VERSION = 1


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(9)}"


def _now() -> float:
    return time.time()


def _iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    import datetime

    return datetime.datetime.fromtimestamp(ts, tz=datetime.UTC).isoformat(timespec="seconds")


class Store:
    """Thread-local SQLite access with schema migrations."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self.fts_available = self._detect_fts()
        self._migrate()

    # -- connections ------------------------------------------------------

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(str(self.db_path), timeout=10, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA busy_timeout=10000")
            c.execute("PRAGMA foreign_keys=ON")
            self._local.conn = c
        return c

    def _detect_fts(self) -> bool:
        c = sqlite3.connect(str(self.db_path), timeout=10)
        try:
            c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS _fts_probe USING fts5(x)")
            c.execute("DROP TABLE _fts_probe")
            return True
        except sqlite3.OperationalError:
            return False
        finally:
            c.close()

    # -- schema ------------------------------------------------------------

    def _migrate(self) -> None:
        c = self.conn()
        version = c.execute("PRAGMA user_version").fetchone()[0]
        if version < 1:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS transcripts (
                    id TEXT PRIMARY KEY,
                    source_kind TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    source_url TEXT,
                    title TEXT,
                    language TEXT,
                    language_probability REAL,
                    method TEXT,
                    engine TEXT,
                    model TEXT,
                    duration REAL,
                    segment_count INTEGER DEFAULT 0,
                    word_count INTEGER DEFAULT 0,
                    char_count INTEGER DEFAULT 0,
                    speakers_json TEXT,
                    parent_id TEXT,
                    translated_from TEXT,
                    request_key TEXT,
                    created_at REAL NOT NULL,
                    metadata_json TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_transcripts_request_key ON transcripts(request_key);
                CREATE TABLE IF NOT EXISTS segments (
                    transcript_id TEXT NOT NULL,
                    idx INTEGER NOT NULL,
                    start REAL NOT NULL,
                    end REAL NOT NULL,
                    speaker TEXT,
                    text TEXT NOT NULL,
                    words_json TEXT,
                    avg_logprob REAL,
                    PRIMARY KEY (transcript_id, idx)
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL DEFAULT 'queued',
                    progress REAL DEFAULT 0,
                    message TEXT,
                    processed_seconds REAL,
                    duration_seconds REAL,
                    params_json TEXT,
                    result_json TEXT,
                    error_json TEXT,
                    parent_id TEXT,
                    worker_id TEXT,
                    heartbeat_at REAL,
                    cancel_requested INTEGER DEFAULT 0,
                    attempts INTEGER DEFAULT 0,
                    created_at REAL NOT NULL,
                    started_at REAL,
                    finished_at REAL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
                CREATE INDEX IF NOT EXISTS idx_jobs_parent ON jobs(parent_id);
                CREATE TABLE IF NOT EXISTS job_segments (
                    job_id TEXT NOT NULL,
                    idx INTEGER NOT NULL,
                    start REAL NOT NULL,
                    end REAL NOT NULL,
                    text TEXT NOT NULL,
                    words_json TEXT,
                    avg_logprob REAL,
                    PRIMARY KEY (job_id, idx)
                );
                CREATE TABLE IF NOT EXISTS media_cache (
                    key TEXT PRIMARY KEY,
                    path TEXT NOT NULL,
                    bytes INTEGER DEFAULT 0,
                    last_used_at REAL
                );
                """
            )
            if self.fts_available:
                c.executescript(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS segments_fts USING fts5(
                        text,
                        content='segments',
                        content_rowid='rowid'
                    );
                    CREATE TRIGGER IF NOT EXISTS segments_ai AFTER INSERT ON segments BEGIN
                        INSERT INTO segments_fts(rowid, text) VALUES (new.rowid, new.text);
                    END;
                    CREATE TRIGGER IF NOT EXISTS segments_ad AFTER DELETE ON segments BEGIN
                        INSERT INTO segments_fts(segments_fts, rowid, text)
                            VALUES ('delete', old.rowid, old.text);
                    END;
                    """
                )
            c.execute("PRAGMA user_version=1")
            c.commit()

    # -- transcripts -------------------------------------------------------

    def save_transcript(self, t: dict[str, Any], segments: list[Segment]) -> str:
        """Insert a transcript and its segments atomically."""
        c = self.conn()
        speakers = sorted({s.speaker for s in segments if s.speaker})
        word_count = sum(len(s.text.split()) for s in segments)
        char_count = sum(len(s.text) for s in segments)
        tid = t.get("id") or new_id("tr")
        with c:
            c.execute(
                """INSERT INTO transcripts
                (id, source_kind, source_id, source_url, title, language,
                 language_probability, method, engine, model, duration,
                 segment_count, word_count, char_count, speakers_json,
                 parent_id, translated_from, request_key, created_at, metadata_json)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    tid,
                    t["source_kind"],
                    t["source_id"],
                    t.get("source_url"),
                    t.get("title"),
                    t.get("language"),
                    t.get("language_probability"),
                    t.get("method"),
                    t.get("engine"),
                    t.get("model"),
                    t.get("duration"),
                    len(segments),
                    word_count,
                    char_count,
                    json.dumps(speakers),
                    t.get("parent_id"),
                    t.get("translated_from"),
                    t.get("request_key"),
                    _now(),
                    json.dumps(t.get("metadata") or {}),
                ),
            )
            c.executemany(
                """INSERT INTO segments
                (transcript_id, idx, start, end, speaker, text, words_json, avg_logprob)
                VALUES (?,?,?,?,?,?,?,?)""",
                [
                    (
                        tid,
                        i,
                        s.start,
                        s.end,
                        s.speaker,
                        s.text,
                        json.dumps([w.model_dump() for w in s.words]) if s.words else None,
                        s.avg_logprob,
                    )
                    for i, s in enumerate(segments)
                ],
            )
        return str(tid)

    def get_transcript(self, tid: str) -> dict[str, Any] | None:
        row = self.conn().execute("SELECT * FROM transcripts WHERE id=?", (tid,)).fetchone()
        return dict(row) if row else None

    def transcript_summary(self, tid: str) -> TranscriptSummary | None:
        t = self.get_transcript(tid)
        if not t:
            return None
        return TranscriptSummary(
            transcript_id=t["id"],
            title=t["title"] or "",
            source_kind=t["source_kind"],
            source_url=t["source_url"],
            language=t["language"],
            method=t["method"],
            engine=t["engine"],
            model=t["model"],
            duration_seconds=t["duration"],
            segment_count=t["segment_count"],
            word_count=t["word_count"],
            char_count=t["char_count"],
            speakers=json.loads(t["speakers_json"] or "[]"),
            parent_id=t["parent_id"],
            translated_from=t["translated_from"],
            created_at=_iso(t["created_at"]),
        )

    def get_segments(self, tid: str) -> list[Segment]:
        rows = (
            self.conn()
            .execute("SELECT * FROM segments WHERE transcript_id=? ORDER BY idx", (tid,))
            .fetchall()
        )
        out = []
        for r in rows:
            words = None
            if r["words_json"]:
                from .models import Word

                words = [Word(**w) for w in json.loads(r["words_json"])]
            out.append(
                Segment(
                    index=r["idx"],
                    start=r["start"],
                    end=r["end"],
                    text=r["text"],
                    speaker=r["speaker"],
                    words=words,
                    avg_logprob=r["avg_logprob"],
                )
            )
        return out

    def list_transcripts(
        self,
        query: str | None = None,
        source: str | None = None,
        include_translations: bool = True,
        limit: int = 20,
        cursor: str | None = None,
    ) -> tuple[list[TranscriptSummary], str | None]:
        sql = "SELECT * FROM transcripts WHERE 1=1"
        args: list[Any] = []
        if not include_translations:
            sql += " AND translated_from IS NULL"
        if source:
            sql += " AND source_url=?"
            args.append(source)
        if query:
            sql += " AND (title LIKE ? OR source_url LIKE ? OR id=?)"
            like = f"%{query}%"
            args += [like, like, query]
        decoded = _decode_cursor(cursor)
        if decoded:
            sql += " AND (created_at < ? OR (created_at = ? AND id < ?))"
            args += [decoded[0], decoded[0], decoded[1]]
        sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
        args.append(limit + 1)
        rows = self.conn().execute(sql, args).fetchall()
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            last = rows[-1]
            next_cursor = _encode_cursor(last["created_at"], last["id"])
        summaries = [self.transcript_summary(r["id"]) for r in rows]
        return [s for s in summaries if s], next_cursor

    def find_cached_transcript(self, request_key: str) -> dict[str, Any] | None:
        """Identical-request cache lookup by the job's request_key."""
        row = (
            self.conn()
            .execute(
                "SELECT * FROM transcripts WHERE request_key=? ORDER BY created_at DESC LIMIT 1",
                (request_key,),
            )
            .fetchone()
        )
        return dict(row) if row else None

    def transcripts_for_source(self, source_id: str) -> list[TranscriptSummary]:
        rows = (
            self.conn()
            .execute("SELECT id FROM transcripts WHERE source_id=? ORDER BY created_at DESC", (source_id,))
            .fetchall()
        )
        return [s for r in rows if (s := self.transcript_summary(r["id"]))]

    def delete_transcript(self, tid: str, include_translations: bool = True) -> list[str]:
        c = self.conn()
        ids = [tid]
        if include_translations:
            rows = c.execute(
                "SELECT id FROM transcripts WHERE translated_from=? OR parent_id=?", (tid, tid)
            ).fetchall()
            ids += [r["id"] for r in rows]
        with c:
            for i in ids:
                c.execute("DELETE FROM segments WHERE transcript_id=?", (i,))
                c.execute("DELETE FROM transcripts WHERE id=?", (i,))
        return ids

    # -- FTS search ----------------------------------------------------------

    def search(
        self, query: str, transcript_id: str | None, limit: int, context: int
    ) -> tuple[list[dict[str, Any]], int]:
        """Full-text search. Falls back to LIKE when FTS5 is unavailable."""
        match = _fts_query(query)
        hits: list[dict[str, Any]] = []
        if self.fts_available and match:
            sql = """
                SELECT s.transcript_id, s.idx, s.start, s.end, s.speaker, s.text,
                       t.title
                FROM segments_fts f
                JOIN segments s ON s.rowid = f.rowid
                JOIN transcripts t ON t.id = s.transcript_id
                WHERE segments_fts MATCH ?
            """
            args: list[Any] = [match]
            if transcript_id:
                sql += " AND s.transcript_id=?"
                args.append(transcript_id)
            sql += " ORDER BY bm25(segments_fts) LIMIT ?"
            args.append(limit)
            rows = self.conn().execute(sql, args).fetchall()
            hits = [dict(r) for r in rows]
            total = len(hits) if len(hits) < limit else self._count_fts(match, transcript_id)
            return self._with_context(hits, context), total
        # LIKE fallback
        like = f"%{query.strip().strip(chr(34))}%"
        sql = """
            SELECT s.transcript_id, s.idx, s.start, s.end, s.speaker, s.text, t.title
            FROM segments s JOIN transcripts t ON t.id=s.transcript_id
            WHERE s.text LIKE ?
        """
        args = [like]
        if transcript_id:
            sql += " AND s.transcript_id=?"
            args.append(transcript_id)
        sql += " ORDER BY s.transcript_id, s.idx LIMIT ?"
        args.append(limit)
        rows = self.conn().execute(sql, args).fetchall()
        return self._with_context([dict(r) for r in rows], context), len(rows)

    def _count_fts(self, match: str, transcript_id: str | None) -> int:
        sql = (
            "SELECT count(*) FROM segments_fts f "
            "JOIN segments s ON s.rowid=f.rowid WHERE segments_fts MATCH ?"
        )
        args: list[Any] = [match]
        if transcript_id:
            sql += " AND s.transcript_id=?"
            args.append(transcript_id)
        return int(self.conn().execute(sql, args).fetchone()[0])

    def _with_context(self, hits: list[dict[str, Any]], context: int) -> list[dict[str, Any]]:
        if context <= 0:
            for h in hits:
                h["context_before"] = []
                h["context_after"] = []
            return hits
        c = self.conn()
        for h in hits:
            before = c.execute(
                "SELECT text FROM segments WHERE transcript_id=? AND idx<? ORDER BY idx DESC LIMIT ?",
                (h["transcript_id"], h["idx"], context),
            ).fetchall()
            after = c.execute(
                "SELECT text FROM segments WHERE transcript_id=? AND idx>? ORDER BY idx LIMIT ?",
                (h["transcript_id"], h["idx"], context),
            ).fetchall()
            h["context_before"] = [r["text"] for r in reversed(before)]
            h["context_after"] = [r["text"] for r in after]
        return hits

    # -- job segments (ASR checkpoints) ---------------------------------------

    def append_job_segments(self, job_id: str, segments: Iterable[Segment], start_idx: int) -> int:
        """Commit a batch of ASR segments; returns the next index."""
        c = self.conn()
        rows = [
            (
                job_id,
                start_idx + i,
                s.start,
                s.end,
                s.text,
                json.dumps([w.model_dump() for w in s.words]) if s.words else None,
                s.avg_logprob,
            )
            for i, s in enumerate(segments)
        ]
        with c:
            c.executemany(
                "INSERT OR REPLACE INTO job_segments "
                "(job_id, idx, start, end, text, words_json, avg_logprob) "
                "VALUES (?,?,?,?,?,?,?)",
                rows,
            )
        return start_idx + len(rows)

    def job_segments(self, job_id: str) -> list[Segment]:
        rows = (
            self.conn()
            .execute("SELECT * FROM job_segments WHERE job_id=? ORDER BY idx", (job_id,))
            .fetchall()
        )
        from .models import Word

        return [
            Segment(
                index=r["idx"],
                start=r["start"],
                end=r["end"],
                text=r["text"],
                words=[Word(**w) for w in json.loads(r["words_json"])] if r["words_json"] else None,
                avg_logprob=r["avg_logprob"],
            )
            for r in rows
        ]

    def clear_job_segments(self, job_id: str) -> None:
        with self.conn():
            self.conn().execute("DELETE FROM job_segments WHERE job_id=?", (job_id,))

    # -- media cache -----------------------------------------------------------

    def cache_put(self, key: str, path: Path, nbytes: int) -> None:
        with self.conn():
            self.conn().execute(
                "INSERT OR REPLACE INTO media_cache (key, path, bytes, last_used_at) VALUES (?,?,?,?)",
                (key, str(path), nbytes, _now()),
            )

    def cache_get(self, key: str) -> Path | None:
        row = self.conn().execute("SELECT path FROM media_cache WHERE key=?", (key,)).fetchone()
        if not row:
            return None
        p = Path(row["path"])
        if not p.exists():
            return None
        with self.conn() as c:
            c.execute("UPDATE media_cache SET last_used_at=? WHERE key=?", (_now(), key))
        return p

    def cache_touch(self, key: str) -> None:
        with self.conn() as c:
            c.execute("UPDATE media_cache SET last_used_at=? WHERE key=?", (_now(), key))

    def cache_remove(self, key: str) -> None:
        row = self.conn().execute("SELECT path FROM media_cache WHERE key=?", (key,)).fetchone()
        with self.conn():
            self.conn().execute("DELETE FROM media_cache WHERE key=?", (key,))
        if row:
            with contextlib.suppress(OSError):
                Path(row["path"]).unlink()

    def cache_prune(self, max_bytes: int, active_keys: set[str], max_age_s: float = 7 * 86400) -> int:
        """LRU prune to max_bytes; also drop files older than max_age not in use."""
        c = self.conn()
        rows = c.execute("SELECT * FROM media_cache ORDER BY last_used_at ASC").fetchall()
        total = sum(r["bytes"] for r in rows)
        freed = 0
        now = _now()
        for r in rows:
            stale = now - (r["last_used_at"] or 0) > max_age_s and r["key"] not in active_keys
            over = total > max_bytes and r["key"] not in active_keys
            if not (stale or over):
                continue
            p = Path(r["path"])
            if p.exists():
                try:
                    p.unlink()
                    freed += r["bytes"] or 0
                except OSError:
                    continue
            c.execute("DELETE FROM media_cache WHERE key=?", (r["key"],))
            total -= r["bytes"] or 0
        c.commit()
        return freed


REQUEST_KEY_FIELDS = (
    "method",
    "language",
    "quality",
    "model",
    "engine",
    "device",
    "diarize",
    "num_speakers",
    "accept_auto_captions",
    "word_timestamps",
)


def request_key(source_id: str, params: dict[str, Any]) -> str:
    """Stable key for the identical-request cache: sha256 of canonical JSON."""
    import hashlib

    data = {"source_id": source_id, **{k: params.get(k) for k in REQUEST_KEY_FIELDS}}
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _encode_cursor(created_at: float, row_id: str) -> str:
    return base64.urlsafe_b64encode(f"{created_at}|{row_id}".encode()).decode()


def _decode_cursor(cursor: str | None) -> tuple[float, str] | None:
    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        ts, rid = raw.rsplit("|", 1)
        return float(ts), rid
    except Exception:
        from .errors import InvalidInput

        raise InvalidInput("Invalid pagination cursor") from None


def _fts_query(user: str) -> str | None:
    """Build a safe FTS5 MATCH expression from arbitrary user input.

    Tokens are double-quoted (escaping inner quotes); a phrase the user wrote
    inside double quotes is kept as a quoted phrase.
    """
    user = user.strip()
    if not user:
        return None
    tokens: list[str] = []
    for part in _split_quoted(user):
        part = part.strip()
        if not part:
            continue
        escaped = part.replace('"', '""')
        tokens.append(f'"{escaped}"')
    if not tokens:
        return None
    return " ".join(tokens)


def _split_quoted(s: str) -> list[str]:
    out: list[str] = []
    buf = ""
    in_q = False
    for ch in s:
        if ch == '"':
            if buf.strip():
                out.append(buf)
            buf = ""
            in_q = not in_q
            continue
        buf += ch
        if not in_q and ch.isspace():
            out.append(buf)
            buf = ""
    if buf.strip():
        out.append(buf)
    return [t for t in out if t.strip()]
