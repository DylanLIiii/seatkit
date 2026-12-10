"""The ledger: append-only entries, a size budget, archiving, Markdown views.

Two rules make this module what it is:
  * entries are appended through this CLI only, never hand-edited;
  * Markdown is a rendered view, so it can be deleted and rebuilt at any time.

The size budget is the third. A ledger an agent appends to on every step grows
without bound, and a written rule to "keep it coarse" cannot be checked, so the
budget is enforced here: past it, the oldest entries move to an archive file and
an index entry stays behind.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import jsonl
from .config import KNOWN_KINDS, Config
from .store import archive_path, ledger_path, rendered_path


class LedgerError(Exception):
    pass


@dataclass(frozen=True)
class AppendResult:
    entry: dict[str, Any]
    path: Path
    archived_to: Path | None = None
    warnings: tuple[str, ...] = ()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _next_archive_index(config: Config, seat: str | None) -> int:
    index = 1
    while archive_path(config, seat, index).exists():
        index += 1
    return index


def append(
    config: Config,
    *,
    kind: str,
    text: str,
    seat: str | None = None,
    refs: Iterable[str] = (),
) -> AppendResult:
    if kind not in KNOWN_KINDS:
        raise LedgerError(f"unknown kind {kind!r}; known kinds: {', '.join(KNOWN_KINDS)}")
    text = text.strip()
    if not text:
        raise LedgerError("entry text is empty")
    if seat is not None:
        config.seat(seat)

    entry = {
        "id": uuid.uuid4().hex[:12],
        "ts": _now(),
        "kind": kind,
        "seat": seat,
        "text": text,
        "refs": list(refs),
    }
    path = ledger_path(config, seat)
    jsonl.append(path, entry)

    warnings: list[str] = []
    archived_to = None

    if jsonl.size_kb(path) > config.ledger.budget_seat_kb:
        if config.ledger.on_over_budget == "archive":
            archived_to = archive(config, seat)
        else:
            warnings.append(
                f"{path.name} is {jsonl.size_kb(path):.0f} KB, over the "
                f"{config.ledger.budget_seat_kb} KB budget (on_over_budget = warn)"
            )

    total = total_kb(config)
    if total > config.ledger.budget_total_kb:
        warnings.append(
            f"ledger total is {total:.0f} KB, over the {config.ledger.budget_total_kb} KB budget; "
            "run `seatkit archive` on the largest seats"
        )
    return AppendResult(entry=entry, path=path, archived_to=archived_to, warnings=tuple(warnings))


def archive(config: Config, seat: str | None = None, *, keep_ratio: float = 0.5) -> Path | None:
    """Move the oldest entries out, keeping the newest `keep_ratio` of the budget.

    An index line stays behind so a reader can see that older entries exist and
    where they went. Returns the archive file, or None when nothing moved.
    """
    path = ledger_path(config, seat)
    index = _next_archive_index(config, seat)
    target = archive_path(config, seat, index)

    def change(records: list[dict[str, Any]]):
        if not records:
            return None, None

        # Budget in bytes on disk, not characters: a CJK entry is ~3 bytes per
        # character, and undercounting here leaves the file over budget right
        # after archiving, so the next append archives again.
        keep_bytes = int(config.ledger.budget_seat_kb * 1024 * keep_ratio)
        kept: list[dict[str, Any]] = []
        size = 0
        for record in reversed(records):
            size += jsonl.record_bytes(record)
            if size > keep_bytes and kept:
                break
            kept.append(record)
        kept.reverse()
        moved = records[: len(records) - len(kept)]
        if not moved:
            return None, None

        # Written inside the critical section: if this raises, the live ledger is
        # left untouched rather than trimmed with nowhere to read the rest.
        jsonl.rewrite(target, moved)
        marker = {
            "id": uuid.uuid4().hex[:12],
            "ts": _now(),
            "kind": "progress",
            "seat": seat,
            "text": (
                f"[archive] {len(moved)} older entries moved to {target.name} "
                f"({moved[0]['ts']} .. {moved[-1]['ts']})"
            ),
            "refs": [target.name],
        }
        return [marker, *kept], target

    return jsonl.update(path, change)


def total_kb(config: Config) -> float:
    ledger_dir = config.store / "ledger"
    if not ledger_dir.is_dir():
        return 0.0
    return sum(jsonl.size_kb(p) for p in ledger_dir.glob("*.jsonl"))


def seat_sizes(config: Config) -> dict[str, float]:
    ledger_dir = config.store / "ledger"
    if not ledger_dir.is_dir():
        return {}
    return {p.stem: jsonl.size_kb(p) for p in sorted(ledger_dir.glob("*.jsonl"))}


def entries(config: Config, seat: str | None = None, *, limit: int | None = None) -> list[dict[str, Any]]:
    records = list(jsonl.read(ledger_path(config, seat)))
    return records[-limit:] if limit else records


def render(config: Config, seat: str | None = None) -> Path:
    """Write the Markdown view. Generated file: safe to delete, never edited by hand."""
    records = entries(config, seat)
    title = f"{config.name} — {seat or 'global'} ledger"
    lines = [
        f"# {title}",
        "",
        f"<!-- generated by seatkit render at {_now()}; edits here are lost. -->",
        "",
        f"{len(records)} entries · {jsonl.size_kb(ledger_path(config, seat)):.1f} KB"
        f" · budget {config.ledger.budget_seat_kb} KB",
        "",
    ]
    by_day: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        by_day.setdefault(record.get("ts", "")[:10], []).append(record)
    for day in sorted(by_day, reverse=True):
        lines.append(f"## {day}")
        lines.append("")
        for record in by_day[day]:
            stamp = record.get("ts", "")[11:16]
            kind = record.get("kind", "?")
            who = record.get("seat") or "-"
            refs = record.get("refs") or []
            suffix = f"  ↳ {', '.join(refs)}" if refs else ""
            lines.append(f"- `{stamp}` **{kind}** ({who}) {record.get('text', '')}{suffix}")
        lines.append("")

    target = rendered_path(config, seat)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines), encoding="utf-8")
    return target
