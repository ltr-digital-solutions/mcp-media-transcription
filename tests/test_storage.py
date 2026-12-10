from __future__ import annotations

import pytest

from mcp_media_transcription.models import Segment
from mcp_media_transcription.storage import Store, _fts_query


def save(store, tid=None, title="Test video", segs=None, **kw):
    segs = (
        segs
        if segs is not None
        else [
            Segment(start=0, end=1, text="hello world"),
            Segment(start=1, end=2, text="the quick brown fox"),
            Segment(start=2, end=3, text="jumps over the lazy dog"),
        ]
    )
    return store.save_transcript(
        {
            "source_kind": "youtube",
            "source_id": "youtube:x",
            "source_url": "https://youtu.be/x",
            "title": title,
            "language": "en",
            "method": "captions",
            "metadata": {"diarize": False},
            **kw,
        },
        segs,
    )


def test_crud(store):
    tid = save(store)
    t = store.get_transcript(tid)
    assert t["title"] == "Test video"
    assert t["segment_count"] == 3
    segs = store.get_segments(tid)
    assert segs[1].text == "the quick brown fox"
    assert store.delete_transcript(tid) == [tid]
    assert store.get_transcript(tid) is None


def test_migration_idempotent(store):
    again = Store(store.db_path)
    assert again.get_transcript("nope") is None


def test_search(store):
    tid = save(store)
    hits, _total = store.search("quick fox", tid, 10, 1)
    assert hits and hits[0]["idx"] == 1
    assert hits[0]["context_before"] == ["hello world"]
    assert hits[0]["context_after"] == ["jumps over the lazy dog"]


@pytest.mark.parametrize("q", ['"', "*", "NEAR(", "OR", "a OR b", '"exact phrase"', 'a"b*c(', "(unclosed"])
def test_hostile_queries(store, q):
    save(store)
    # must never raise sqlite errors
    hits, _ = store.search(q, None, 10, 1)
    assert isinstance(hits, list)


def test_fts_query_builder():
    assert _fts_query("hello world") == '"hello" "world"'
    assert _fts_query('"exact phrase"') == '"exact phrase"'
    assert _fts_query('a "two words" b') is not None
    assert _fts_query("") is None
    assert _fts_query("NEAR(") == '"NEAR("' or '"NEAR("' in _fts_query("NEAR(")


def test_pagination(store):
    for i in range(5):
        save(store, title=f"t{i}")
    page1, cur = store.list_transcripts(limit=2)
    assert len(page1) == 2 and cur
    page2, cur2 = store.list_transcripts(limit=2, cursor=cur)
    assert len(page2) == 2
    page3, _ = store.list_transcripts(limit=2, cursor=cur2)
    assert len(page3) == 1
    ids = [t.transcript_id for t in page1 + page2 + page3]
    assert len(set(ids)) == 5


def test_cached_lookup(store):
    from mcp_media_transcription.storage import request_key

    params = {"method": "captions", "language": "en", "diarize": False}
    key = request_key("youtube:x", params)
    tid = save(store, request_key=key)
    found = store.find_cached_transcript(key)
    assert found and found["id"] == tid
    other = request_key("youtube:x", {**params, "diarize": True})
    assert store.find_cached_transcript(other) is None


def test_translations_deleted_with_parent(store):
    tid = save(store)
    tr = save(store, method="translate", translated_from=tid, parent_id=tid)
    deleted = store.delete_transcript(tid, include_translations=True)
    assert set(deleted) == {tid, tr}
