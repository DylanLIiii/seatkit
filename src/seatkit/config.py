"""Project configuration: `.seatkit/seatkit.toml` discovery, parsing, validation.

Absolute paths live here and nowhere else. Every other module takes a Config.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_DIR = ".seatkit"
CONFIG_NAME = "seatkit.toml"

KNOWN_KINDS = ("progress", "decision", "incident", "exp", "brief", "report", "accept")
RECORD_WHEN_CHOICES = ("cross_seat_schedule", "external_contract", "milestone", "all")
ON_OVER_BUDGET = ("archive", "warn")
# "execute_default" is reserved: the queue records the intent but nothing acts
# on an unanswered decision in 0.1.0, so validate() rejects it rather than let a
# project believe its defaults are being applied.
ON_TIMEOUT = ("escalate",)
ON_TIMEOUT_RESERVED = ("execute_default",)


class ConfigError(Exception):
    """The config is missing or cannot be parsed at all."""


@dataclass(frozen=True)
class Ledger:
    format: str = "jsonl"
    writer: str = "cli-only"
    budget_seat_kb: int = 200
    budget_total_kb: int = 1024
    on_over_budget: str = "archive"


@dataclass(frozen=True)
class Decisions:
    record_when: tuple[str, ...] = ("cross_seat_schedule", "external_contract")
    default_timeout_hours: int = 24
    # An expired decision is escalated, never silently executed.
    on_timeout: str = "escalate"


@dataclass(frozen=True)
class Report:
    path_template: str = "{store}/reports/{seat}/{date}-{slug}.md"
    required: tuple[str, ...] = ("scope", "evidence", "accept_check", "risk")


@dataclass(frozen=True)
class Monitor:
    # "host-pull": no resident process. Whatever runs on a schedule is an
    # idempotent command the machine's own scheduler calls.
    mode: str = "host-pull"


MESSAGE_VIA = ("arg", "stdin")


@dataclass(frozen=True)
class Host:
    name: str
    kind: str = "local"
    command: str | None = None
    # How the message reaches the command: appended as an argument, or piped in.
    # Some CLIs only read a message body from stdin.
    message_via: str = "arg"
    can_inject: bool = False
    can_wake: bool = False
    smoke: str | None = None


@dataclass(frozen=True)
class Seat:
    id: str
    host: str = "local"
    ref: str | None = None
    role: str = "seat"
    provider: str | None = None
    model: str | None = None
    scope: tuple[str, ...] = ()
    worktree: str | None = None


@dataclass(frozen=True)
class Config:
    root: Path
    path: Path
    name: str
    store: Path
    charter: Path
    preset: str = "research"
    worktree_root: Path | None = None
    ledger: Ledger = field(default_factory=Ledger)
    decisions: Decisions = field(default_factory=Decisions)
    report: Report = field(default_factory=Report)
    monitor: Monitor = field(default_factory=Monitor)
    hosts: dict[str, Host] = field(default_factory=dict)
    default_host: str = "local"
    seats: dict[str, Seat] = field(default_factory=dict)

    def seat(self, seat_id: str) -> Seat:
        try:
            return self.seats[seat_id]
        except KeyError:
            raise ConfigError(
                f"unknown seat {seat_id!r}; known seats: {', '.join(sorted(self.seats)) or '(none)'}"
            ) from None


def find_config(start: Path | None = None) -> Path:
    """Walk up from `start` (default cwd) looking for .seatkit/seatkit.toml."""
    here = (start or Path.cwd()).resolve()
    for candidate in (here, *here.parents):
        path = candidate / CONFIG_DIR / CONFIG_NAME
        if path.is_file():
            return path
    raise ConfigError(
        f"no {CONFIG_DIR}/{CONFIG_NAME} found in {here} or any parent; run `seatkit init` first"
    )


def _expand(value: str, root: Path) -> Path:
    path = Path(os.path.expandvars(value)).expanduser()
    return path if path.is_absolute() else (root / path).resolve()


def _seat_from_table(seat_id: str, table: dict, default_host: str) -> Seat:
    scope = table.get("scope", ())
    if isinstance(scope, str):
        scope = (scope,)
    return Seat(
        id=seat_id,
        host=str(table.get("host", default_host)),
        ref=table.get("ref"),
        role=str(table.get("role", "seat")),
        provider=table.get("provider"),
        model=table.get("model"),
        scope=tuple(str(s) for s in scope),
        worktree=table.get("worktree"),
    )


def load(path: Path | None = None) -> Config:
    """Load the config. Raises ConfigError when absent or unparseable.

    Shape problems that a human should see as a report (bad enum, missing store)
    are left to `validate`, so `seatkit doctor` can list them all at once.
    """
    config_path = Path(path) if path else find_config()
    try:
        raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot read {config_path}: {exc}") from exc

    root = config_path.parent.parent
    project = raw.get("project", {})
    if not project.get("store"):
        raise ConfigError(f"{config_path}: [project].store is required")

    ledger_raw = raw.get("ledger", {})
    decisions_raw = raw.get("decisions", {})
    report_raw = raw.get("report", {})
    monitor_raw = raw.get("monitor", {})
    hosts_raw = dict(raw.get("hosts", {}))
    default_host = str(hosts_raw.pop("default", "local"))

    hosts: dict[str, Host] = {}
    for host_name, table in hosts_raw.items():
        if not isinstance(table, dict):
            continue
        hosts[host_name] = Host(
            name=host_name,
            kind=str(table.get("kind", host_name)),
            command=table.get("command"),
            message_via=str(table.get("message_via", "arg")),
            can_inject=bool(table.get("can_inject", False)),
            can_wake=bool(table.get("can_wake", False)),
            smoke=table.get("smoke"),
        )

    seats = {
        seat_id: _seat_from_table(seat_id, table, default_host)
        for seat_id, table in raw.get("seats", {}).items()
        if isinstance(table, dict)
    }

    record_when = decisions_raw.get("record_when", Decisions.record_when)
    if isinstance(record_when, str):
        record_when = (record_when,)
    required = report_raw.get("required", Report.required)
    if isinstance(required, str):
        required = (required,)

    worktree_root = project.get("worktree_root")
    return Config(
        root=root,
        path=config_path,
        name=str(project.get("name") or root.name),
        store=_expand(str(project["store"]), root),
        charter=_expand(str(project.get("charter", f"{CONFIG_DIR}/charter.md")), root),
        preset=str(project.get("preset", "research")),
        worktree_root=_expand(str(worktree_root), root) if worktree_root else None,
        ledger=Ledger(
            format=str(ledger_raw.get("format", Ledger.format)),
            writer=str(ledger_raw.get("writer", Ledger.writer)),
            budget_seat_kb=int(ledger_raw.get("budget_seat_kb", Ledger.budget_seat_kb)),
            budget_total_kb=int(ledger_raw.get("budget_total_kb", Ledger.budget_total_kb)),
            on_over_budget=str(ledger_raw.get("on_over_budget", Ledger.on_over_budget)),
        ),
        decisions=Decisions(
            record_when=tuple(str(x) for x in record_when),
            default_timeout_hours=int(
                decisions_raw.get("default_timeout_hours", Decisions.default_timeout_hours)
            ),
            on_timeout=str(decisions_raw.get("on_timeout", Decisions.on_timeout)),
        ),
        report=Report(
            path_template=str(report_raw.get("path_template", Report.path_template)),
            required=tuple(str(x) for x in required),
        ),
        monitor=Monitor(mode=str(monitor_raw.get("mode", Monitor.mode))),
        hosts=hosts,
        default_host=default_host,
        seats=seats,
    )


def validate(config: Config) -> list[str]:
    """Return a list of human-readable problems. Empty list means clean."""
    problems: list[str] = []

    if not config.store.is_absolute():
        problems.append(f"[project].store must resolve to an absolute path, got {config.store}")
    if not config.store.exists():
        problems.append(f"store does not exist: {config.store}")
    elif not os.access(config.store, os.W_OK):
        problems.append(f"store is not writable: {config.store}")
    if not config.charter.is_file():
        problems.append(f"charter file missing: {config.charter}")

    if config.ledger.format != "jsonl":
        problems.append(f"[ledger].format must be 'jsonl', got {config.ledger.format!r}")
    if config.ledger.writer != "cli-only":
        problems.append(
            f"[ledger].writer must be 'cli-only' (entries are appended through this CLI), "
            f"got {config.ledger.writer!r}"
        )
    if config.ledger.on_over_budget not in ON_OVER_BUDGET:
        problems.append(
            f"[ledger].on_over_budget must be one of {ON_OVER_BUDGET}, "
            f"got {config.ledger.on_over_budget!r}"
        )
    for field_name in ("budget_seat_kb", "budget_total_kb"):
        if getattr(config.ledger, field_name) <= 0:
            problems.append(f"[ledger].{field_name} must be positive")
    if config.ledger.budget_seat_kb > config.ledger.budget_total_kb:
        problems.append(
            "[ledger].budget_seat_kb is larger than budget_total_kb, so a single seat can "
            "blow the whole budget before its own archive triggers"
        )

    if config.decisions.on_timeout in ON_TIMEOUT_RESERVED:
        problems.append(
            f"[decisions].on_timeout = {config.decisions.on_timeout!r} is reserved and not "
            "implemented yet: nothing would execute the default, so the queue would look "
            "automatic while doing nothing. Use 'escalate'."
        )
    elif config.decisions.on_timeout not in ON_TIMEOUT:
        problems.append(
            f"[decisions].on_timeout must be one of {ON_TIMEOUT}, "
            f"got {config.decisions.on_timeout!r}"
        )
    if config.decisions.default_timeout_hours <= 0:
        problems.append("[decisions].default_timeout_hours must be positive")
    for choice in config.decisions.record_when:
        if choice not in RECORD_WHEN_CHOICES:
            problems.append(
                f"[decisions].record_when has unknown value {choice!r}; "
                f"known: {RECORD_WHEN_CHOICES}"
            )

    if "{store}" not in config.report.path_template:
        problems.append(
            "[report].path_template must contain {store}: reports belong in the external store, "
            "not in a temp directory"
        )
    if not config.report.required:
        problems.append("[report].required is empty, so any report would pass the field check")

    if config.monitor.mode not in ("host-pull", "off"):
        problems.append(
            f"[monitor].mode must be 'host-pull' or 'off', got {config.monitor.mode!r}; "
            "seatkit never runs a resident process"
        )

    for host in config.hosts.values():
        if host.message_via not in MESSAGE_VIA:
            problems.append(
                f"[hosts.{host.name}].message_via must be one of {MESSAGE_VIA}, "
                f"got {host.message_via!r}"
            )
        if host.can_wake and not host.command:
            problems.append(
                f"[hosts.{host.name}] says can_wake but declares no command, so ring "
                "has nothing to call"
            )

    if config.default_host not in config.hosts and config.default_host != "local":
        problems.append(f"[hosts].default is {config.default_host!r} but no such host is declared")
    for seat in config.seats.values():
        if seat.host not in config.hosts and seat.host != "local":
            problems.append(f"seat {seat.id!r} uses undeclared host {seat.host!r}")
        if seat.host != "local" and not seat.ref:
            problems.append(f"seat {seat.id!r} on host {seat.host!r} has no ref, so it cannot be reached")

    return problems
