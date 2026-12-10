from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from seatkit import decisions, jsonl, ledger
from seatkit.decisions import DecisionError
from seatkit.store import queue_path


def test_ask_queues_with_owner_and_expiry(project):
    record = decisions.ask(project, question="Ship on Friday?", owner="alice", default="no")
    assert record["status"] == "open"
    assert record["owner"] == "alice"
    assert record["on_timeout"] == "escalate"
    assert decisions.open_items(project)[0]["id"] == record["id"]


def test_empty_question_is_refused(project):
    with pytest.raises(DecisionError):
        decisions.ask(project, question="  ", owner="alice")


def test_resolve_moves_it_out_of_the_queue_and_into_the_ledger(project):
    record = decisions.ask(project, question="A or B?", owner="alice")
    resolved = decisions.resolve(project, record["id"], answer="B", by="alice")

    assert resolved["answer"] == "B"
    assert decisions.open_items(project) == []
    texts = [e["text"] for e in ledger.entries(project)]
    assert any("A or B? → B (by alice)" in t for t in texts)


def test_resolving_twice_is_an_error(project):
    record = decisions.ask(project, question="A or B?", owner="alice")
    decisions.resolve(project, record["id"], answer="B", by="alice")
    with pytest.raises(DecisionError):
        decisions.resolve(project, record["id"], answer="A", by="alice")


def test_expired_lists_only_items_past_their_deadline(project):
    fresh = decisions.ask(project, question="Later?", owner="alice", timeout_hours=48)
    stale = decisions.ask(project, question="Overdue?", owner="bob", timeout_hours=1)

    # Rewrite the stale one's deadline into the past; the queue is the only state.
    records = list(jsonl.read(queue_path(project)))
    past = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for record in records:
        if record["id"] == stale["id"]:
            record["expires_at"] = past
    jsonl.rewrite(queue_path(project), records)

    expired = decisions.expired(project)
    assert [r["id"] for r in expired] == [stale["id"]]
    assert fresh["id"] not in [r["id"] for r in expired]
