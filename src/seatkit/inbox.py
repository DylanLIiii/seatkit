"""A seat's inbox.

This is the honest half of `ring`: on a host that cannot be woken from outside,
the message has to be written somewhere the seat will look, or "left in the
inbox" is a lie. Full enveloped messaging (`seatkit msg`) is a later milestone;
this is the minimum that makes `ring` true.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from . import jsonl
from .config import Config
from .store import inbox_path


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def leave(config: Config, seat: str, message: str, *, sender: str = "coordinator") -> dict[str, Any]:
    record = {
        "id": uuid.uuid4().hex[:8],
        "ts": _now(),
        "from": sender,
        "to": seat,
        "text": message,
        "read": False,
    }
    jsonl.append(inbox_path(config, seat), record)
    return record


def pending(config: Config, seat: str) -> list[dict[str, Any]]:
    return [r for r in jsonl.read(inbox_path(config, seat)) if not r.get("read")]


def mark_read(config: Config, seat: str, ids: set[str] | None = None) -> int:
    def change(records: list[dict[str, Any]]):
        changed = 0
        for record in records:
            if not record.get("read") and (ids is None or record.get("id") in ids):
                record["read"] = True
                changed += 1
        return (records if changed else None), changed

    return jsonl.update(inbox_path(config, seat), change)
