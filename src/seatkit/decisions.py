"""Decisions and the decision queue.

A queued question has an owner, a default and an expiry. What happens at expiry
is config, and the default is "escalate": nothing is executed on a human's
behalf without their answer.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from . import jsonl, ledger
from .config import Config
from .store import decisions_path, queue_path


class DecisionError(Exception):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def ask(
    config: Config,
    *,
    question: str,
    owner: str,
    options: list[str] | None = None,
    default: str | None = None,
    timeout_hours: int | None = None,
) -> dict[str, Any]:
    question = question.strip()
    if not question:
        raise DecisionError("question is empty")
    hours = timeout_hours if timeout_hours is not None else config.decisions.default_timeout_hours
    now = _now()
    record = {
        "id": uuid.uuid4().hex[:8],
        "asked_at": _stamp(now),
        "expires_at": _stamp(now + timedelta(hours=hours)),
        "question": question,
        "owner": owner,
        "options": options or [],
        "default": default,
        "on_timeout": config.decisions.on_timeout,
        "status": "open",
    }
    jsonl.append(queue_path(config), record)
    return record


def _queue(config: Config) -> list[dict[str, Any]]:
    return list(jsonl.read(queue_path(config)))


def open_items(config: Config) -> list[dict[str, Any]]:
    return [r for r in _queue(config) if r.get("status") == "open"]


def expired(config: Config) -> list[dict[str, Any]]:
    now = _stamp(_now())
    return [r for r in open_items(config) if r.get("expires_at", "") <= now]


def resolve(config: Config, decision_id: str, *, answer: str, by: str) -> dict[str, Any]:
    def change(records: list[dict[str, Any]]):
        for record in records:
            if record.get("id") == decision_id and record.get("status") == "open":
                record["status"] = "resolved"
                record["answer"] = answer
                record["resolved_by"] = by
                record["resolved_at"] = _stamp(_now())
                return records, record
        return None, None

    # The queue is read and rewritten under one lock, so two seats answering at
    # the same moment cannot both win, and neither loses a queued question.
    record = jsonl.update(queue_path(config), change)
    if record is None:
        raise DecisionError(f"no open decision with id {decision_id!r}")

    jsonl.append(decisions_path(config), record)
    ledger.append(
        config,
        kind="decision",
        text=f"{record['question']} → {answer} (by {by})",
        refs=[f"decision:{decision_id}"],
    )
    return record
