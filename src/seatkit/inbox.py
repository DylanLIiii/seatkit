"""A seat's inbox, and the envelopes that land in it.

Two things live here. The first is the honest half of `ring`: on a host that
cannot be woken from outside, the message has to be written somewhere the seat
will look, or "left in the inbox" is a lie. The second is `seatkit msg`, which
is the same envelope sent deliberately between seats.

An envelope is written twice — once to the recipient's inbox, once to the
sender's `sent.jsonl` — with the same id on both copies. That is what makes
"I told you on Tuesday" checkable from either end, which a host's own chat
cannot do once a session is gone. Only a declared seat gets a sender copy;
`ring` and `brief` may be run by a coordinator that is not itself a seat.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Iterable

from . import jsonl
from .config import Config
from .store import inbox_path, outbox_path, sequence_path

KINDS = ("note", "ask", "handoff")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _next_sequence(config: Config) -> int:
    """Hand out the next store-wide number, under the counter file's lock.

    Timestamps have one-second resolution, which cannot order two messages sent
    in the same second — and the audit view has to merge two files (a seat's
    inbox and the sender's copy) into one true order. A counter is the cheapest
    thing that gives that order without inventing a shared clock.
    """

    def change(records: list[dict[str, Any]]):
        current = int(records[-1]["next"]) if records else 1
        return [{"next": current + 1}], current

    return jsonl.update(sequence_path(config), change)


def leave(
    config: Config,
    seat: str,
    message: str,
    *,
    sender: str = "coordinator",
    subject: str | None = None,
    kind: str = "note",
    refs: Iterable[str] = (),
) -> dict[str, Any]:
    record = {
        "id": uuid.uuid4().hex[:8],
        "seq": _next_sequence(config),
        "ts": _now(),
        "from": sender,
        "to": seat,
        "kind": kind,
        "subject": (subject or "").strip() or None,
        "text": message,
        "refs": list(refs),
        "read": False,
    }
    jsonl.append(inbox_path(config, seat), record)
    if sender in config.seats and sender != seat:
        # The sender's copy is the audit trail; `read` belongs to the recipient
        # only, so it is not carried over.
        sent = {k: v for k, v in record.items() if k != "read"}
        jsonl.append(outbox_path(config, sender), sent)
    return record


def pending(config: Config, seat: str) -> list[dict[str, Any]]:
    return [r for r in jsonl.read(inbox_path(config, seat)) if not r.get("read")]


def received(config: Config, seat: str) -> list[dict[str, Any]]:
    return list(jsonl.read(inbox_path(config, seat)))


def sent(config: Config, seat: str) -> list[dict[str, Any]]:
    return list(jsonl.read(outbox_path(config, seat)))


def conversation(config: Config, seat: str) -> list[dict[str, Any]]:
    """Everything this seat sent and received, oldest first — the audit view."""
    rows = [dict(r, direction="in") for r in received(config, seat)]
    rows += [dict(r, direction="out") for r in sent(config, seat)]
    # ts first so records written before the counter existed stay roughly in
    # place; seq is the exact tie-break within a second.
    return sorted(rows, key=lambda r: (r.get("ts") or "", r.get("seq") or 0))


def summarise(record: dict[str, Any]) -> str:
    """One line for a digest: subject if there is one, then the text."""
    subject = record.get("subject")
    text = (record.get("text") or "").strip().replace("\n", " ")
    return f"{subject}: {text}" if subject else text


def mark_read(config: Config, seat: str, ids: set[str] | None = None) -> int:
    def change(records: list[dict[str, Any]]):
        changed = 0
        for record in records:
            if not record.get("read") and (ids is None or record.get("id") in ids):
                record["read"] = True
                changed += 1
        return (records if changed else None), changed

    return jsonl.update(inbox_path(config, seat), change)
