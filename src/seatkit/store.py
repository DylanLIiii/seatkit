"""Store layout. The store lives outside the repo so the ledger never lands in a PR."""

from __future__ import annotations

from pathlib import Path

from .config import Config

SUBDIRS = (
    "ledger",
    "ledger/archive",
    "rendered",
    "decisions",
    "assignments",
    "messages",
    "reports",
    "state",
)


def ensure(store: Path) -> Path:
    for sub in SUBDIRS:
        (store / sub).mkdir(parents=True, exist_ok=True)
    return store


def ledger_path(config: Config, seat: str | None = None) -> Path:
    name = f"{seat}.jsonl" if seat else "global.jsonl"
    return config.store / "ledger" / name


def archive_path(config: Config, seat: str | None, index: int) -> Path:
    stem = seat or "global"
    return config.store / "ledger" / "archive" / f"{stem}-{index}.jsonl"


def rendered_path(config: Config, seat: str | None = None) -> Path:
    name = f"{seat}.md" if seat else "global.md"
    return config.store / "rendered" / name


def registry_path(config: Config) -> Path:
    return config.store / "state" / "registry.json"


def blueprints_state_path(config: Config) -> Path:
    """Content hash plus last trigger per blueprint, so an untriggered edit shows."""
    return config.store / "state" / "blueprints.json"


def decisions_path(config: Config) -> Path:
    return config.store / "decisions" / "decisions.jsonl"


def queue_path(config: Config) -> Path:
    return config.store / "decisions" / "queue.jsonl"


def inbox_path(config: Config, seat: str) -> Path:
    return config.store / "messages" / seat / "inbox.jsonl"


def outbox_path(config: Config, seat: str) -> Path:
    """Sender-side copy, so `msg` is auditable from both ends."""
    return config.store / "messages" / seat / "sent.jsonl"


def sequence_path(config: Config) -> Path:
    """A store-wide monotonic counter, so two files can be merged in true order."""
    return config.store / "state" / "sequence.jsonl"


def assignments_path(config: Config) -> Path:
    return config.store / "assignments" / "briefs.jsonl"


def acceptances_path(config: Config) -> Path:
    return config.store / "assignments" / "acceptances.jsonl"
