"""Import an existing Markdown ledger and registry into the store.

This is the one-off command that lets a project adopt seatkit without
retyping its history, and the thing it must never do is lose a line. A
Markdown ledger written by hand has no schema: dates live in headings, in line
prefixes or nowhere, and kinds are whatever the project happened to write. So
the contract here is not "understand the file" but **account for every line**:

* every non-empty, non-heading source line ends up in exactly one entry, and
  the report says how many lines produced how many entries;
* a line whose date cannot be discovered is still imported, flagged
  `ts_estimated`, and counted in the report;
* nothing is written at all unless `--write` is passed. The default is a dry
  run, because an import that half-happened is worse than one that did not.

The registry side prints a `[seats.*]` config block for a human to paste. It
never edits `seatkit.toml`: that file is the human's declaration, and a tool
that rewrites it turns a review into a surprise.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import jsonl
from .config import KNOWN_KINDS, Config
from .store import ledger_path

DATE = re.compile(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})")
TIME = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?\b")
HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*)$")
BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$")
TAGGED_KIND = re.compile(r"^\s*[\[(]([a-zA-Z]+)[\])]\s*")

# Written-out kinds seen in hand-kept ledgers, mapped to the ones seatkit has.
KIND_WORDS = {
    "progress": "progress",
    "update": "progress",
    "done": "progress",
    "decision": "decision",
    "decided": "decision",
    "incident": "incident",
    "issue": "incident",
    "bug": "incident",
    "outage": "incident",
    "exp": "exp",
    "experiment": "exp",
    "run": "exp",
    "result": "exp",
}


class MigrateError(Exception):
    pass


@dataclass
class Entry:
    ts: str
    kind: str
    seat: str | None
    text: str
    source: str
    ts_estimated: bool = False

    def as_record(self, *, id_prefix: str) -> dict[str, Any]:
        # Stable across runs: `hash()` is salted per process, so the same line
        # would get a different id every time — which also made a second
        # --append duplicate everything instead of recognising it.
        digest = hashlib.sha1(f"{self.source}\x00{self.text}".encode("utf-8")).hexdigest()[:10]
        record = {
            "id": f"{id_prefix}{digest}",
            "ts": self.ts,
            "kind": self.kind,
            "seat": self.seat,
            "text": self.text,
            "refs": [self.source],
            "imported": True,
        }
        if self.ts_estimated:
            record["ts_estimated"] = True
        return record


@dataclass
class Result:
    entries: list[Entry] = field(default_factory=list)
    source_lines: int = 0
    attached: int = 0
    skipped_headings: int = 0
    skipped_duplicates: int = 0
    estimated_dates: int = 0
    warnings: list[str] = field(default_factory=list)
    written: dict[str, int] = field(default_factory=dict)
    seat_blocks: list[str] = field(default_factory=list)

    @property
    def accounted(self) -> bool:
        """Every content line became an entry or part of one. The whole point."""
        return self.source_lines == len(self.entries) + self.attached


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso(date: tuple[int, int, int] | None, time: tuple[int, int, int] | None) -> str | None:
    if date is None:
        return None
    year, month, day = date
    hour, minute, second = time or (0, 0, 0)
    try:
        moment = datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)
    except ValueError:
        return None
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _find_date(text: str) -> tuple[int, int, int] | None:
    match = DATE.search(text)
    if not match:
        return None
    year, month, day = (int(part) for part in match.groups())
    return (year, month, day)


def _find_time(text: str) -> tuple[int, int, int] | None:
    match = TIME.search(text)
    if not match:
        return None
    hour, minute, second = match.group(1), match.group(2), match.group(3) or "0"
    return (int(hour), int(minute), int(second))


def _kind_of(text: str) -> tuple[str, str]:
    """Pull a kind off the front of a line; everything unknown is progress."""
    tagged = TAGGED_KIND.match(text)
    if tagged:
        word = tagged.group(1).lower()
        if word in KIND_WORDS:
            return KIND_WORDS[word], text[tagged.end():].strip()
    head, sep, rest = text.partition(":")
    if sep and len(head) <= 20:
        word = head.strip().lower()
        if word in KIND_WORDS:
            return KIND_WORDS[word], rest.strip()
    return "progress", text.strip()


def _seat_in_heading(title: str, known: dict[str, str]) -> str | None:
    """A heading owns a seat only when, dates and punctuation aside, it *is* that name.

    Matching any token would let `## dataset handoff`, written inside another
    seat's own ledger, silently move every entry after it to `dataset`. Found
    by importing a real 4000-line ledger, where exactly that happened.
    """
    stripped = DATE.sub(" ", title)
    stripped = TIME.sub(" ", stripped)
    stripped = re.sub(r"[^\w\-]+", " ", stripped).strip()
    return known.get(stripped.casefold())


def parse_markdown(
    text: str,
    *,
    source: str,
    seats: Iterable[str] = (),
    default_seat: str | None = None,
    fallback_date: str | None = None,
    follow_headings: bool = True,
) -> Result:
    """Turn a hand-kept Markdown ledger into entries, accounting for every line.

    The shapes this handles, because they are the ones people write:
    `## 2026-11-03` as a date context, `## 2026-11-04 — alpha` as a date *and*
    an owner, `- 09:15 decision: …` as a timed, kinded entry, and an indented
    or fenced line under a bullet as more of that same entry rather than a new
    one. A heading that names no seat leaves the current owner in place, which
    is what a per-seat file means; `--seat` covers anything before the first
    heading that names one.
    """
    known = {seat.casefold(): seat for seat in seats}
    result = Result()
    heading_date: tuple[int, int, int] | None = None
    heading_seat: str | None = None
    in_fence = False
    last: Entry | None = None
    last_indent = 0

    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip()
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if not stripped:
            continue

        heading = HEADING.match(line) if not in_fence else None
        if heading:
            title = heading.group(2).strip()
            found = _find_date(title)
            if found:
                heading_date = found
            named = _seat_in_heading(title, known) if follow_headings else None
            if named:
                heading_seat = named
            result.skipped_headings += 1
            last = None
            continue

        result.source_lines += 1
        bullet = BULLET.match(line)
        indent = len(line) - len(line.lstrip())
        # Nesting means subordination: a line indented deeper than the entry
        # that opened the block is more of that entry, including a numbered
        # sub-list, which is how detail is actually written. Comparing against
        # the opening indent — rather than "is it indented at all" — keeps a
        # uniformly indented file from collapsing into one entry.
        if last is not None and (in_fence or indent > last_indent):
            last.text = f"{last.text}\n{stripped}"
            result.attached += 1
            continue

        content = bullet.group(1).strip() if bullet else stripped
        date = _find_date(content) or heading_date
        time = _find_time(content)
        # A leading timestamp is metadata, not text: strip it before looking
        # for a kind, or `09:15 decision: …` never reads as a decision.
        content = re.sub(r"^\s*\[?\(?\d{1,2}:\d{2}(?::\d{2})?\)?\]?\s*[-–—:]?\s*", "", content)
        content = re.sub(
            r"^\s*\[?\(?\d{4}[-/]\d{1,2}[-/]\d{1,2}\)?\]?\s*[-–—:]?\s*", "", content
        ).strip()
        ts = _iso(date, time)
        estimated = False
        if ts is None:
            ts = fallback_date or _now()
            estimated = True
            result.estimated_dates += 1
        kind, body = _kind_of(content)
        if kind not in KNOWN_KINDS:  # pragma: no cover - KIND_WORDS only maps known kinds
            kind = "progress"
        entry = Entry(
            ts=ts,
            kind=kind,
            seat=heading_seat or default_seat,
            text=body or content or stripped,
            source=f"{source}:{lineno}",
            ts_estimated=estimated,
        )
        result.entries.append(entry)
        last = entry
        last_indent = indent

    if result.estimated_dates:
        result.warnings.append(
            f"{result.estimated_dates} entr{'y' if result.estimated_dates == 1 else 'ies'} had no "
            "discoverable date and were stamped with the import time (flagged ts_estimated)"
        )
    return result


# --- registry ---------------------------------------------------------------

# Key names seen in the wild → the seat fields seatkit declares.
FIELD_ALIASES = {
    "host": ("host", "runtime", "platform"),
    "ref": ("ref", "hcterminal", "terminal", "thread", "address", "target", "session"),
    "role": ("role", "kind", "title"),
    "provider": ("provider", "vendor"),
    "model": ("model", "modelname"),
    "worktree": ("worktree", "worktreepath", "path", "dir"),
    "scope": ("scope", "scopes", "areas", "owns"),
}


def _normalise_key(key: str) -> str:
    return re.sub(r"[\s_\-]+", "", key).casefold()


def _seat_rows(data: Any) -> list[tuple[str, dict[str, Any]]]:
    """Accept the three shapes a registry file is usually written in."""
    if isinstance(data, dict):
        inner = data.get("seats") if isinstance(data.get("seats"), (dict, list)) else None
        if inner is not None:
            return _seat_rows(inner)
        rows = []
        for key, value in data.items():
            if isinstance(value, dict):
                rows.append((str(key), value))
        return rows
    if isinstance(data, list):
        rows = []
        for item in data:
            if not isinstance(item, dict):
                continue
            ident = item.get("id") or item.get("name") or item.get("seat")
            if ident:
                rows.append((str(ident), item))
        return rows
    return []


def _toml_value(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(json.dumps(str(v), ensure_ascii=False) for v in value) + "]"
    return json.dumps(str(value), ensure_ascii=False)


def import_registry(data: Any, *, default_host: str = "local") -> Result:
    """Render `[seats.<id>]` blocks for a human to paste into the config."""
    result = Result()
    rows = _seat_rows(data)
    if not rows:
        result.warnings.append(
            "no seats found: expected a mapping of id → fields, a {\"seats\": …} wrapper, "
            "or a list of objects with an id"
        )
        return result
    for ident, table in rows:
        flat = {_normalise_key(k): v for k, v in table.items()}
        lines = [f"[seats.{ident}]"]
        for field_name, aliases in FIELD_ALIASES.items():
            for alias in aliases:
                if alias in flat and flat[alias] not in (None, "", [], {}):
                    lines.append(f"{field_name} = {_toml_value(flat[alias])}")
                    break
        if not any(line.startswith("host =") for line in lines):
            lines.append(f'host = "{default_host}"')
        unused = sorted(
            key
            for key in flat
            if key not in {a for aliases in FIELD_ALIASES.values() for a in aliases}
            and key not in {"id", "name", "seat"}
        )
        if unused:
            lines.append("# not imported: " + ", ".join(unused))
        result.seat_blocks.append("\n".join(lines))
    return result


# --- writing ----------------------------------------------------------------


def write(config: Config, result: Result, *, append: bool = False) -> dict[str, int]:
    """Append the parsed entries to their seats' ledgers, refusing to mix by default."""
    by_seat: dict[str | None, list[Entry]] = {}
    for entry in result.entries:
        by_seat.setdefault(entry.seat, []).append(entry)

    for seat in by_seat:
        if seat is not None:
            config.seat(seat)
        path = ledger_path(config, seat)
        if path.exists() and any(True for _ in jsonl.read(path)) and not append:
            raise MigrateError(
                f"{path} already has entries; re-run with --append to add the imported ones "
                "after them, or point --store at a fresh directory for a trial run"
            )

    written: dict[str, int] = {}
    for seat, entries in by_seat.items():
        path = ledger_path(config, seat)
        # Re-importing the same source must not double the ledger. Ids are a
        # digest of source line + text, so an entry already imported is
        # recognisable; this is what makes a cutover re-runnable.
        already = {row.get("id") for row in jsonl.read(path)}
        fresh = [e for e in entries if e.as_record(id_prefix="imp")["id"] not in already]
        skipped = len(entries) - len(fresh)
        if skipped:
            result.skipped_duplicates += skipped
            result.warnings.append(
                f"{seat or 'global'}: {skipped} entr{'y' if skipped == 1 else 'ies'} "
                "already imported from this source and left alone"
            )
        for entry in fresh:
            jsonl.append(path, entry.as_record(id_prefix="imp"))
        written[seat or "global"] = len(fresh)
        # An import deliberately does not archive mid-run — but a store left
        # over budget without a word is how a budget stops meaning anything.
        size = jsonl.size_kb(path)
        if size > config.ledger.budget_seat_kb:
            result.warnings.append(
                f"{seat or 'global'} is now {size:.0f} KB, over the "
                f"{config.ledger.budget_seat_kb} KB budget; run "
                f"`seatkit archive{'' if seat is None else f' --seat {seat}'}`"
            )
    result.written = written
    return written


def run(
    config: Config,
    *,
    markdown: Iterable[Path] = (),
    registry: Path | None = None,
    seat: str | None = None,
    write_it: bool = False,
    append: bool = False,
    fallback_date: str | None = None,
) -> Result:
    combined = Result()
    for path in markdown:
        if not path.is_file():
            raise MigrateError(f"no such file: {path}")
        part = parse_markdown(
            path.read_text(encoding="utf-8"),
            source=path.name,
            seats=config.seats,
            default_seat=seat,
            fallback_date=fallback_date,
            # An explicit --seat means every entry is that seat's.
            follow_headings=seat is None,
        )
        combined.entries += part.entries
        combined.source_lines += part.source_lines
        combined.attached += part.attached
        combined.skipped_headings += part.skipped_headings
        combined.estimated_dates += part.estimated_dates
        combined.warnings += part.warnings

    if registry is not None:
        if not registry.is_file():
            raise MigrateError(f"no such file: {registry}")
        try:
            data = json.loads(registry.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise MigrateError(f"{registry} is not valid JSON ({exc})") from None
        part = import_registry(data, default_host=config.default_host)
        combined.seat_blocks += part.seat_blocks
        combined.warnings += part.warnings

    if write_it and combined.entries:
        write(config, combined, append=append)
    return combined
