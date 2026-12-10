"""SQLite-backed job queue shared across processes.

Workers are daemon threads inside the server process; the lease/heartbeat
model lets a second process take over a crashed worker's jobs.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections.abc import Callable, Iterable
from typing import Any

from .config import Settings
from .errors import Cancelled, InvalidState, JobNotFound, MediaError
from .models import ChildJob, ChildrenSummary, JobError, JobInfo, JobResult, JobSummary
from .sources.base import CancelToken
from .storage import Store, new_id

log = logging.getLogger(__name__)

HEARTBEAT_S = 2.5
STALE_S = 90.0
TERMINAL = ("completed", "failed", "cancelled")

JobHandler = Callable[["JobContext"], dict[str, Any]]


class JobCancelToken(CancelToken):
    """CancelToken that polls the job's cancel_requested flag (cached 0.3 s).

    Also reports cancelled while the manager is shutting down so workers
    hand their jobs back immediately instead of going stale.
    """

    def __init__(self, store: Store, job_id: str, stopping: threading.Event | None = None) -> None:
        super().__init__()
        self._store = store
        self._job_id = job_id
        self._stopping = stopping
        self._checked = 0.0

    def is_cancelled(self) -> bool:
        if self._event.is_set() or (self._stopping is not None and self._stopping.is_set()):
            return True
        if time.monotonic() - self._checked < 0.3:
            return False
        self._checked = time.monotonic()
        row = (
            self._store.conn()
            .execute("SELECT cancel_requested FROM jobs WHERE id=?", (self._job_id,))
            .fetchone()
        )
        if row and row["cancel_requested"]:
            self._event.set()
            return True
        return False


class JobContext:
    """Handler-facing view of a running job."""

    def __init__(self, manager: JobManager, job: dict[str, Any]) -> None:
        self.manager = manager
        self.store = manager.store
        self.settings = manager.settings
        self.job_id = job["id"]
        self.kind = job["kind"]
        self.params: dict[str, Any] = json.loads(job["params_json"] or "{}")
        self.cancel = JobCancelToken(manager.store, self.job_id, manager._stop)
        self._last_progress_write = 0.0

    def set_stage(self, stage: str, message: str | None = None, progress: float | None = None) -> None:
        self.cancel.throw_if_cancelled()
        self.manager.update_job(
            self.job_id,
            stage=stage,
            message=message,
            progress=progress if progress is not None else None,
        )

    def progress(
        self,
        progress: float,
        message: str | None = None,
        processed: float | None = None,
        duration: float | None = None,
        *,
        force: bool = False,
    ) -> None:
        """Progress update; throttled to 1 write/second (final values pass)."""
        now = time.monotonic()
        if not force and progress not in (0.0, 1.0) and now - self._last_progress_write < 1.0:
            return
        self._last_progress_write = now
        self.manager.update_job(
            self.job_id,
            progress=progress,
            message=message,
            processed_seconds=processed,
            duration_seconds=duration,
        )


class JobManager:
    def __init__(
        self,
        store: Store,
        settings: Settings,
        handlers: dict[str, JobHandler] | None = None,
        stale_after: float = STALE_S,
        start_workers: bool = True,
    ) -> None:
        self.store = store
        self.settings = settings
        self.stale_after = stale_after
        self.handlers = handlers or {}
        self.worker_id = f"{uuid.uuid4().hex[:8]}"
        self.inference_sem = threading.Semaphore(1)
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._sweeper: threading.Thread | None = None
        if start_workers:
            self.start()

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        if self._threads:
            return
        for i in range(max(1, self.settings.workers)):
            t = threading.Thread(target=self._worker_loop, name=f"mmt-worker-{i}", daemon=True)
            t.start()
            self._threads.append(t)
        self._sweeper = threading.Thread(target=self._sweep_loop, name="mmt-sweeper", daemon=True)
        self._sweeper.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout)
        if self._sweeper:
            self._sweeper.join(timeout)
        self._threads = []

    # -- queue ops ---------------------------------------------------------

    def enqueue(self, kind: str, params: dict[str, Any], parent_id: str | None = None) -> str:
        jid = new_id("job")
        now = time.time()
        with self.store.conn() as c:
            c.execute(
                """INSERT INTO jobs (id, kind, status, stage, params_json, parent_id,
                   created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)""",
                (jid, kind, "queued", "queued", json.dumps(params), parent_id, now, now),
            )
        return jid

    def record_completed(self, kind: str, params: dict[str, Any], result: dict[str, Any]) -> str:
        """Insert a job that is already completed (e.g. an identical-request
        cache hit) — never queued, so no worker can claim it."""
        jid = new_id("job")
        now = time.time()
        with self.store.conn() as c:
            c.execute(
                """INSERT INTO jobs (id, kind, status, stage, progress, params_json,
                   result_json, created_at, started_at, finished_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    jid,
                    kind,
                    "completed",
                    "done",
                    1.0,
                    json.dumps(params),
                    json.dumps(result),
                    now,
                    now,
                    now,
                    now,
                ),
            )
        return jid

    def get(self, job_id: str) -> dict[str, Any]:
        row = self.store.conn().execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise JobNotFound(f"Unknown job: {job_id}")
        return dict(row)

    def update_job(self, job_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = time.time()
        sets = ", ".join(f"{k}=?" for k in fields)
        with self.store.conn() as c:
            c.execute(
                f"UPDATE jobs SET {sets} WHERE id=?",  # noqa: S608
                (*fields.values(), job_id),
            )

    def set_result(self, job_id: str, result: dict[str, Any]) -> None:
        self.update_job(job_id, result_json=json.dumps(result))

    def set_error(self, job_id: str, code: str, message: str) -> None:
        self.update_job(job_id, error_json=json.dumps({"code": code, "message": message}))

    def cancel(self, job_id: str) -> dict[str, Any]:
        job = self.get(job_id)
        if job["status"] in TERMINAL:
            raise InvalidState(f"Job is already {job['status']}")
        with self.store.conn() as c:
            c.execute("UPDATE jobs SET cancel_requested=1, updated_at=? WHERE id=?", (time.time(), job_id))
            if job["status"] == "queued":
                c.execute(
                    "UPDATE jobs SET status='cancelled', finished_at=?, updated_at=? WHERE id=?",
                    (time.time(), time.time(), job_id),
                )
            # cascade to children
            children = c.execute("SELECT id, status FROM jobs WHERE parent_id=?", (job_id,)).fetchall()
            for ch in children:
                if ch["status"] in TERMINAL:
                    continue
                c.execute(
                    "UPDATE jobs SET cancel_requested=1, updated_at=? WHERE id=?",
                    (time.time(), ch["id"]),
                )
                if ch["status"] == "queued":
                    c.execute(
                        "UPDATE jobs SET status='cancelled', finished_at=?, updated_at=? WHERE id=?",
                        (time.time(), time.time(), ch["id"]),
                    )
        return self.get(job_id)

    def resume(self, job_id: str) -> dict[str, Any]:
        job = self.get(job_id)
        if job["status"] not in ("interrupted", "failed", "cancelled"):
            raise InvalidState(f"Can only resume interrupted/failed/cancelled jobs (is {job['status']})")
        with self.store.conn() as c:
            if job["kind"] == "collection":
                # requeue unfinished children; the parent goes back to
                # 'running' and the sweeper aggregates from there.
                c.execute(
                    """UPDATE jobs SET status='queued', stage='queued', cancel_requested=0,
                       worker_id=NULL, heartbeat_at=NULL, error_json=NULL, message=NULL,
                       finished_at=NULL, updated_at=?
                       WHERE parent_id=? AND status IN ('interrupted','failed','cancelled')""",
                    (time.time(), job_id),
                )
                c.execute(
                    """UPDATE jobs SET status='running', stage='transcribing',
                       heartbeat_at=?, error_json=NULL, message=NULL, finished_at=NULL,
                       updated_at=? WHERE id=?""",
                    (time.time(), time.time(), job_id),
                )
            else:
                c.execute(
                    """UPDATE jobs SET status='queued', stage='queued', cancel_requested=0,
                       worker_id=NULL, heartbeat_at=NULL, error_json=NULL, message=NULL,
                       finished_at=NULL, updated_at=? WHERE id=?""",
                    (time.time(), job_id),
                )
        return self.get(job_id)

    def list_jobs(
        self,
        statuses: Iterable[str] | None = None,
        kind: str | None = None,
        limit: int = 20,
        cursor: str | None = None,
        include_children: bool = False,
    ) -> tuple[list[dict[str, Any]], str | None]:
        import base64

        sql = "SELECT * FROM jobs WHERE 1=1"
        args: list[Any] = []
        if not include_children:
            sql += " AND parent_id IS NULL"
        if statuses:
            sql += " AND status IN ({})".format(",".join("?" * len(list(statuses))))
            args += list(statuses)
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        if cursor:
            try:
                ts, jid = base64.urlsafe_b64decode(cursor.encode()).decode().rsplit("|", 1)
            except Exception:
                from .errors import InvalidInput

                raise InvalidInput("Invalid pagination cursor") from None
            sql += " AND (created_at < ? OR (created_at=? AND id<?))"
            args += [float(ts), float(ts), jid]
        sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
        args.append(limit + 1)
        rows = self.store.conn().execute(sql, args).fetchall()
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            last = rows[-1]
            next_cursor = base64.urlsafe_b64encode(f"{last['created_at']}|{last['id']}".encode()).decode()
        return [dict(r) for r in rows], next_cursor

    def wait(self, job_id: str, seconds: float) -> dict[str, Any]:
        deadline = time.monotonic() + seconds
        while True:
            job = self.get(job_id)
            if job["status"] in TERMINAL:
                return job
            if time.monotonic() >= deadline:
                return job
            time.sleep(0.25)

    # -- status views --------------------------------------------------------

    def job_info(self, job_id: str, children_limit: int = 50) -> JobInfo:
        job = self.get(job_id)
        if job["kind"] == "collection" and job["status"] not in TERMINAL:
            self._aggregate(job)
            job = self.get(job_id)
        info = self._to_info(job)
        children = (
            self.store.conn()
            .execute("SELECT * FROM jobs WHERE parent_id=? ORDER BY created_at, id", (job_id,))
            .fetchall()
        )
        if children:
            summary = ChildrenSummary(total=len(children))
            for ch in children:
                st = ch["status"]
                if st in type(summary).model_fields:
                    setattr(summary, st, getattr(summary, st) + 1)
            info.children_summary = summary
            info.children = []
            for ch in children[:children_limit]:
                params = json.loads(ch["params_json"] or "{}")
                res = json.loads(ch["result_json"]) if ch["result_json"] else None
                info.children.append(
                    ChildJob(
                        job_id=ch["id"],
                        status=ch["status"],
                        progress=ch["progress"] or 0.0,
                        title=params.get("title"),
                        transcript_id=(res or {}).get("transcript_id"),
                    )
                )
        return info

    def _to_info(self, job: dict[str, Any]) -> JobInfo:
        params = json.loads(job["params_json"] or "{}")
        result = JobResult(**json.loads(job["result_json"])) if job["result_json"] else None
        error = JobError(**json.loads(job["error_json"])) if job["error_json"] else None
        eta = None
        rate = self._rate(job)
        if rate and job["duration_seconds"] and job["processed_seconds"]:
            remaining = max(0.0, job["duration_seconds"] - job["processed_seconds"])
            eta = remaining / rate

        def iso(ts: float | None) -> str | None:
            if ts is None:
                return None
            import datetime

            return datetime.datetime.fromtimestamp(ts, tz=datetime.UTC).isoformat(timespec="seconds")

        return JobInfo(
            job_id=job["id"],
            kind=job["kind"],
            status=job["status"],
            stage=job["stage"],
            progress=job["progress"] or 0.0,
            message=job["message"],
            processed_seconds=job["processed_seconds"],
            duration_seconds=job["duration_seconds"],
            eta_seconds=eta,
            source=params.get("source"),
            title=params.get("title"),
            params=params,
            result=result,
            error=error,
            created_at=iso(job["created_at"]),
            started_at=iso(job["started_at"]),
            finished_at=iso(job["finished_at"]),
        )

    def job_summary(self, job: dict[str, Any]) -> JobSummary:
        params = json.loads(job["params_json"] or "{}")
        res = json.loads(job["result_json"]) if job["result_json"] else None
        err = json.loads(job["error_json"]) if job["error_json"] else None
        return JobSummary(
            job_id=job["id"],
            kind=job["kind"],
            status=job["status"],
            stage=job["stage"],
            progress=job["progress"] or 0.0,
            source=params.get("source"),
            title=params.get("title"),
            transcript_id=(res or {}).get("transcript_id"),
            error=JobError(**err) if err else None,
            created_at=None,
            parent_id=job["parent_id"],
        )

    def _rate(self, job: dict[str, Any]) -> float | None:
        if job["started_at"] and job["processed_seconds"] and job["status"] == "running":
            elapsed = time.time() - job["started_at"]
            if elapsed > 2:
                processed = job["processed_seconds"]
                return float(processed) / float(elapsed)
        return None

    # -- workers -------------------------------------------------------------

    def _claim(self) -> dict[str, Any] | None:
        c = self.store.conn()
        now = time.time()
        with c:
            row = c.execute(
                "SELECT id FROM jobs WHERE status='queued' ORDER BY created_at LIMIT 1"
            ).fetchone()
            if not row:
                return None
            cur = c.execute(
                """UPDATE jobs SET status='running', worker_id=?, heartbeat_at=?,
                   started_at=COALESCE(started_at, ?), attempts=attempts+1, updated_at=?
                   WHERE id=? AND status='queued'""",
                (self.worker_id, now, now, now, row["id"]),
            )
            if cur.rowcount == 0:
                return None
        return self.get(row["id"])

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            try:
                job = self._claim()
            except Exception:
                log.exception("claim failed")
                time.sleep(1)
                continue
            if job is None:
                self._stop.wait(0.5)
                continue
            self._run_job(job)

    def _run_job(self, job: dict[str, Any]) -> None:
        ctx = JobContext(self, job)
        stop_hb = threading.Event()
        hb = threading.Thread(target=self._heartbeat_loop, args=(job["id"], ctx.cancel, stop_hb), daemon=True)
        hb.start()
        try:
            handler = self.handlers.get(job["kind"])
            if handler is None:
                raise MediaError(f"No handler for job kind {job['kind']}")
            result = handler(ctx)
            if (
                job["kind"] == "collection"
                and result
                and not result.get("empty")
                and not ctx.cancel.is_cancelled()
            ):
                # Parent stays 'running'; the sweeper refreshes its heartbeat
                # and finalises status once all children are terminal.
                self.update_job(job["id"], stage="transcribing", result_json=json.dumps(result))
                return
            if self._stop.is_set() or ctx.cancel.is_cancelled():
                status = self._shutdown_status() if self._stop.is_set() else "cancelled"
                stage = {"interrupted": "interrupted", "queued": "queued"}.get(status, "done")
            else:
                status, stage = "completed", "done"
            self.update_job(
                job["id"],
                status=status,
                stage=stage,
                progress=1.0 if status == "completed" else job["progress"],
                finished_at=time.time() if status in TERMINAL else None,
                message="Interrupted by shutdown" if self._stop.is_set() else None,
                result_json=(json.dumps(result) if result and status == "completed" else job["result_json"]),
            )
        except Cancelled:
            if self._stop.is_set():
                self.update_job(
                    job["id"],
                    status=self._shutdown_status(),
                    stage="interrupted",
                    message="Interrupted by shutdown",
                )
            else:
                self.update_job(
                    job["id"],
                    status="cancelled",
                    finished_at=time.time(),
                    message="Cancelled",
                    error_json=json.dumps({"code": "cancelled", "message": "The job was cancelled"}),
                )
        except MediaError as exc:
            self.update_job(
                job["id"],
                status="failed",
                finished_at=time.time(),
                message=exc.message,
                error_json=json.dumps({"code": exc.code, "message": exc.message}),
            )
        except Exception as exc:
            log.exception("job %s failed", job["id"])
            self.update_job(
                job["id"],
                status="failed",
                finished_at=time.time(),
                message=str(exc)[:500],
                error_json=json.dumps({"code": "internal_error", "message": str(exc)[:500]}),
            )
        finally:
            stop_hb.set()
            hb.join(5)
            self._release(job["id"])
            self._post_job_cleanup(job["id"])

    def _post_job_cleanup(self, job_id: str) -> None:
        """Drop the job tmp dir and LRU-prune the media cache."""
        try:
            job = self.get(job_id)
            if job["status"] == "completed":
                import shutil

                shutil.rmtree(self.settings.data_dirs["tmp"] / job_id, ignore_errors=True)
            self.prune_media_cache()
        except Exception:
            log.exception("post-job cleanup failed")

    def prune_media_cache(self) -> int:
        """LRU-prune cache/media; keys of non-terminal jobs stay active."""
        rows = (
            self.store.conn()
            .execute(
                "SELECT params_json FROM jobs WHERE status NOT IN "
                "('completed','failed','cancelled','interrupted')"
            )
            .fetchall()
        )
        keys: set[str] = set()
        for r in rows:
            params = json.loads(r["params_json"] or "{}")
            keys.update(params.get("cache_keys") or [])
        max_bytes = int(self.settings.media_cache_max_gb * 1024**3)
        return self.store.cache_prune(max_bytes, keys)

    def cleanup_stale_tmp(self, max_age_s: float = 7 * 86400) -> int:
        """Remove cache/tmp dirs of terminal/unknown jobs older than max_age."""
        import shutil

        tmp = self.settings.data_dirs["tmp"]
        if not tmp.is_dir():
            return 0
        now = time.time()
        removed = 0
        live = {
            r["id"]
            for r in self.store.conn()
            .execute(
                "SELECT id FROM jobs WHERE status NOT IN ('completed','failed','cancelled','interrupted')"
            )
            .fetchall()
        }
        for d in tmp.iterdir():
            if not d.is_dir() or d.name in live:
                continue
            try:
                if now - d.stat().st_mtime > max_age_s:
                    shutil.rmtree(d, ignore_errors=True)
                    removed += 1
            except OSError:
                continue
        return removed

    def _shutdown_status(self) -> str:
        """Where a job goes when the manager stops mid-flight."""
        return "queued" if self.settings.auto_resume else "interrupted"

    def _release(self, job_id: str) -> None:
        with self.store.conn() as c:
            c.execute(
                "UPDATE jobs SET worker_id=NULL, heartbeat_at=NULL WHERE id=? AND worker_id=?",
                (job_id, self.worker_id),
            )

    def _heartbeat_loop(self, job_id: str, token: JobCancelToken, stop: threading.Event) -> None:
        while not stop.wait(HEARTBEAT_S):
            try:
                with self.store.conn() as c:
                    c.execute(
                        "UPDATE jobs SET heartbeat_at=? WHERE id=? AND worker_id=?",
                        (time.time(), job_id, self.worker_id),
                    )
                token.is_cancelled()  # refresh cancel flag promptly
            except Exception:
                log.exception("heartbeat failed for %s", job_id)

    # -- sweeper -----------------------------------------------------------

    def _sweep_loop(self) -> None:
        while not self._stop.wait(2.0):
            try:
                self.sweep_once()
            except Exception:
                log.exception("sweep failed")

    def sweep_once(self) -> None:
        now = time.time()
        c = self.store.conn()
        stale = c.execute(
            "SELECT id FROM jobs WHERE status='running' AND heartbeat_at IS NOT NULL AND heartbeat_at < ?",
            (now - self.stale_after,),
        ).fetchall()
        with c:
            for row in stale:
                status = "queued" if self.settings.auto_resume else "interrupted"
                c.execute(
                    "UPDATE jobs SET status=?, worker_id=NULL, heartbeat_at=NULL, "
                    "updated_at=? WHERE id=? AND status='running'",
                    (status, now, row["id"]),
                )
        # keep waiting collection parents alive and aggregate their children
        parents = c.execute(
            """SELECT DISTINCT j.parent_id AS pid FROM jobs j
               JOIN jobs p ON p.id = j.parent_id
               WHERE j.parent_id IS NOT NULL AND p.status='running'"""
        ).fetchall()
        with c:
            for p in parents:
                c.execute("UPDATE jobs SET heartbeat_at=? WHERE id=?", (now, p["pid"]))
        for p in parents:
            self._aggregate({"id": p["pid"]})
        # free model RAM on an idle server
        from . import engines

        engines.evict_idle()

    def _aggregate(self, job: dict[str, Any]) -> None:
        c = self.store.conn()
        counts = c.execute(
            "SELECT status, count(*) AS n, avg(progress) AS p FROM jobs WHERE parent_id=? GROUP BY status",
            (job["id"],),
        ).fetchall()
        if not counts:
            return
        total = sum(r["n"] for r in counts)
        by_status = {r["status"]: r["n"] for r in counts}
        progress = sum((r["p"] or 0) * r["n"] for r in counts) / total
        terminal_count = sum(by_status.get(s, 0) for s in (*TERMINAL, "interrupted"))
        parent = self.get(job["id"])
        if parent["status"] in TERMINAL:
            return
        if terminal_count < total:
            self.update_job(job["id"], stage="transcribing", progress=progress)
            return
        if by_status.get("interrupted"):
            self.update_job(
                job["id"],
                status="interrupted",
                stage="interrupted",
                message="Some items were interrupted",
                finished_at=now_ts(),
            )
        elif by_status.get("failed") == total:
            self.update_job(
                job["id"],
                status="failed",
                stage="done",
                progress=1.0,
                finished_at=now_ts(),
                error_json=json.dumps(
                    {"code": "transcription_failed", "message": "All collection items failed"}
                ),
            )
        elif by_status.get("cancelled") == total:
            self.update_job(job["id"], status="cancelled", stage="done", progress=1.0, finished_at=now_ts())
        else:
            tids = c.execute(
                "SELECT result_json FROM jobs WHERE parent_id=? AND status='completed'",
                (job["id"],),
            ).fetchall()
            ids = [json.loads(r["result_json"]).get("transcript_id") for r in tids if r["result_json"]]
            self.update_job(
                job["id"],
                status="completed",
                stage="done",
                progress=1.0,
                finished_at=now_ts(),
                result_json=json.dumps({"transcript_ids": [i for i in ids if i]}),
            )


def now_ts() -> float:
    return time.time()
