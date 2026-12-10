from __future__ import annotations

import threading
import time

import pytest

from mcp_media_transcription.errors import InvalidState, JobNotFound
from mcp_media_transcription.jobs import JobManager
from mcp_media_transcription.storage import Store


def mgr(store, settings, handlers=None, stale_after=90.0, workers=True):
    return JobManager(
        store,
        settings,
        handlers=handlers or {},
        stale_after=stale_after,
        start_workers=workers,
    )


def test_enqueue_and_get(store, settings):
    jm = mgr(store, settings, workers=False)
    jid = jm.enqueue("transcribe", {"source": "x"})
    job = jm.get(jid)
    assert job["status"] == "queued" and job["kind"] == "transcribe"
    with pytest.raises(JobNotFound):
        jm.get("job_nope")


def test_worker_completes_job(store, settings):
    def handler(ctx):
        ctx.set_stage("transcribing", "half", progress=0.5)
        return {"transcript_id": "tr_1", "method": "asr"}

    jm = mgr(store, settings, {"transcribe": handler})
    jid = jm.enqueue("transcribe", {"source": "x"})
    job = jm.wait(jid, 10)
    assert job["status"] == "completed"
    info = jm.job_info(jid)
    assert info.result and info.result.transcript_id == "tr_1"
    jm.stop()


def test_claim_atomicity(store, settings):
    """Two managers (two processes) racing for jobs must each get each job once."""
    for _ in range(4):
        store.conn().execute(
            "INSERT INTO jobs (id, kind, status, stage, created_at, updated_at) VALUES (?,?,?,?,?,?)",
            (f"job_{_}", "transcribe", "queued", "queued", time.time(), time.time()),
        )
    store.conn().commit()
    jm1 = mgr(store, settings, workers=False)
    store2 = Store(store.db_path)
    jm2 = mgr(store2, settings, workers=False)
    claimed = []
    lock = threading.Lock()

    def claim_loop(jm):
        while True:
            job = jm._claim()
            if job is None:
                return
            with lock:
                claimed.append(job["id"])

    t1, t2 = (
        threading.Thread(target=claim_loop, args=(jm1,)),
        threading.Thread(target=claim_loop, args=(jm2,)),
    )
    t1.start()
    t2.start()
    t1.join(20)
    t2.join(20)
    assert sorted(claimed) == ["job_0", "job_1", "job_2", "job_3"]


def test_stale_requeue_and_interrupted(store, settings):
    jm = mgr(store, settings, stale_after=0.1, workers=False)
    jid = jm.enqueue("transcribe", {})
    job = jm._claim()
    assert job["status"] == "running"
    store.conn().execute("UPDATE jobs SET heartbeat_at=?", (time.time() - 10,))
    store.conn().commit()
    jm.sweep_once()
    assert jm.get(jid)["status"] == "queued"  # auto_resume default

    settings.auto_resume = False
    store.conn().execute(
        "UPDATE jobs SET status='running', heartbeat_at=? WHERE id=?",
        (time.time() - 10, jid),
    )
    store.conn().commit()
    jm.sweep_once()
    assert jm.get(jid)["status"] == "interrupted"


def test_cancel_and_resume(store, settings):
    jm = mgr(store, settings, workers=False)
    jid = jm.enqueue("transcribe", {})
    jm.cancel(jid)
    assert jm.get(jid)["status"] == "cancelled"
    jm.resume(jid)
    assert jm.get(jid)["status"] == "queued"
    jm.get(jid)
    store.conn().execute("UPDATE jobs SET status='completed' WHERE id=?", (jid,))
    store.conn().commit()
    with pytest.raises(InvalidState):
        jm.resume(jid)


def test_worker_failure_marks_failed(store, settings):
    def bad(ctx):
        from mcp_media_transcription.errors import TranscriptionFailed

        raise TranscriptionFailed("boom")

    jm = mgr(store, settings, {"transcribe": bad})
    jid = jm.enqueue("transcribe", {})
    job = jm.wait(jid, 10)
    assert job["status"] == "failed"
    info = jm.job_info(jid)
    assert info.error and info.error.code == "transcription_failed"
    jm.stop()


def test_collection_aggregation(store, settings):
    jm = mgr(store, settings, workers=False)
    parent = jm.enqueue("collection", {"source": "pl"})
    c1 = jm.enqueue("transcribe", {"source": "a"}, parent_id=parent)
    c2 = jm.enqueue("transcribe", {"source": "b"}, parent_id=parent)
    c = store.conn()
    c.execute(
        "UPDATE jobs SET status='completed', result_json='{\"transcript_id\": \"tr_a\"}' WHERE id=?",
        (c1,),
    )
    c.execute("UPDATE jobs SET status='failed' WHERE id=?", (c2,))
    c.commit()
    jm.sweep_once()
    info = jm.job_info(parent)
    assert info.status == "completed"  # failed only if ALL children failed
    assert info.children_summary and info.children_summary.total == 2
    assert info.children_summary.completed == 1 and info.children_summary.failed == 1

    store.conn().execute("UPDATE jobs SET status='failed' WHERE id=?", (c1,))
    store.conn().commit()
    # parent already terminal (completed); aggregation on read keeps it terminal
    assert jm.get(parent)["status"] == "completed"


def test_list_jobs_filters(store, settings):
    jm = mgr(store, settings, workers=False)
    jm.enqueue("transcribe", {"source": "a"})
    jm.enqueue("collection", {"source": "pl"})
    rows, _cur = jm.list_jobs(limit=10)
    assert len(rows) == 2
    rows, _ = jm.list_jobs(kind="collection")
    assert len(rows) == 1
    rows, _ = jm.list_jobs(statuses=["running"])
    assert rows == []
