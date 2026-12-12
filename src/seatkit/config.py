"""Project configuration: `.seatkit/seatkit.toml` discovery, parsing, validation.

Absolute paths live here and nowhere else. Every other module takes a Config.
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .selector import SelectorError
from .selector import parse as parse_selector

CONFIG_DIR = ".seatkit"
CONFIG_NAME = "seatkit.toml"

HTML_SUFFIXES = (".html", ".htm")
# The three events that are allowed to change a blueprint. Anything else is an
# edit without a reason, which is what `blueprint touch --trigger` exists to
# make visible.
BLUEPRINT_TRIGGERS = ("verdict_changes_default", "release_freeze", "owner_ruling")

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
class Blueprint:
    """One current-state document: a fixed path, and the seats answerable for it."""

    path: str
    owners: tuple[str, ...] = ()


@dataclass(frozen=True)
class BlueprintStates:
    """How this project writes its three states. Declared, never guessed.

    Counting by matching the words in the text was tried and is wrong: the
    phrase appears in headings and legends but not once per row, so a real page
    with 17 pending rows contained the phrase 8 times. (And `grep -c` made that
    look like 7, because it counts matching *lines*, not matches — the same
    mistake one level down.) Where the page has a structural anchor,
    `selector_pending` counts the rows themselves and is authoritative; the
    regexes are the fallback for formats that have no anchor.
    """

    verified: str | None = None
    candidate: str | None = None
    pending: str | None = None
    selector_pending: str | None = None


@dataclass(frozen=True)
class BlueprintEvidence:
    """How a causal evidence citation is recognised, and where it may point."""

    pattern: str | None = None
    roots: tuple[str, ...] = ()


@dataclass(frozen=True)
class Blueprints:
    dir: str = "docs/blueprints"
    index: str | None = None
    files: tuple[Blueprint, ...] = ()
    # Filenames that legitimately look like a dated or versioned copy.
    ignore: tuple[str, ...] = ()
    states: BlueprintStates = field(default_factory=BlueprintStates)
    evidence: BlueprintEvidence = field(default_factory=BlueprintEvidence)
    triggers: tuple[str, ...] = BLUEPRINT_TRIGGERS
    require_diagram: bool = False
    require_evidence: bool = False
    # False when the project ships no [blueprints] section at all, in which case
    # every blueprint check stays silent instead of inventing a default layout.
    declared: bool = False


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
    blueprints: Blueprints = field(default_factory=Blueprints)

    def blueprint_dir(self) -> Path:
        return (self.root / self.blueprints.dir).resolve()

    def blueprint_path(self, relative: str) -> Path:
        return (self.blueprint_dir() / relative).resolve()

    def blueprint_index(self) -> Path | None:
        if not self.blueprints.index:
            return None
        return self.blueprint_path(self.blueprints.index)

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


def _as_tuple(value: object, default: tuple[str, ...] = ()) -> tuple[str, ...]:
    if value is None:
        return default
    if isinstance(value, str):
        return (value,)
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value)
    return default


def _blueprints_from_table(raw: dict | None) -> Blueprints:
    """Parse [blueprints]. Absent section means every blueprint check is off.

    Note the TOML ordering trap this guards against: `triggers`,
    `require_diagram` and `require_evidence` are top-level keys of
    [blueprints], so in the file they must appear *before* the
    [blueprints.states] and [blueprints.evidence] sub-tables. Written after
    them they would silently belong to the sub-table instead. They are read
    from the top-level mapping here, so a misplaced key reads as absent and
    `doctor` reports the default rather than a half-applied setting.
    """
    if raw is None:
        return Blueprints()

    states_raw = raw.get("states", {}) or {}
    evidence_raw = raw.get("evidence", {}) or {}

    files: list[Blueprint] = []
    for entry in raw.get("files", ()) or ():
        if isinstance(entry, str):
            files.append(Blueprint(path=entry))
        elif isinstance(entry, dict) and entry.get("path"):
            files.append(
                Blueprint(path=str(entry["path"]), owners=_as_tuple(entry.get("owners")))
            )

    return Blueprints(
        dir=str(raw.get("dir", Blueprints.dir)),
        index=str(raw["index"]) if raw.get("index") else None,
        files=tuple(files),
        ignore=_as_tuple(raw.get("ignore")),
        states=BlueprintStates(
            verified=states_raw.get("verified"),
            candidate=states_raw.get("candidate"),
            pending=states_raw.get("pending"),
            selector_pending=states_raw.get("selector_pending"),
        ),
        evidence=BlueprintEvidence(
            pattern=evidence_raw.get("pattern"),
            roots=_as_tuple(evidence_raw.get("roots")),
        ),
        triggers=_as_tuple(raw.get("triggers"), BLUEPRINT_TRIGGERS),
        require_diagram=bool(raw.get("require_diagram", False)),
        require_evidence=bool(raw.get("require_evidence", False)),
        declared=True,
    )


def blueprints_from_toml(text: str) -> Blueprints:
    """Parse a *candidate* config text's [blueprints] exactly as `load` would.

    So that code which generates a `[blueprints]` section can check its own
    output through the real parser and `validate_blueprints` before anything
    touches disk. Writing a template that the tool's own checks then reject is
    a mistake this project has already made once.

    Raises `tomllib.TOMLDecodeError` if the text is not valid TOML.
    """
    return _blueprints_from_table(tomllib.loads(text).get("blueprints"))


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
        blueprints=_blueprints_from_table(raw.get("blueprints")),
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

    problems.extend(validate_blueprints(config))
    return problems


def validate_blueprints(config: Config) -> list[str]:
    """Shape of [blueprints] only.

    Whether the declared files are actually there, owned, marked and cited is
    `doctor`'s job, so each of those reads as its own named check instead of
    one long config string.
    """
    blueprints = config.blueprints
    if not blueprints.declared:
        return []

    problems: list[str] = []
    seen: set[str] = set()
    for entry in blueprints.files:
        if entry.path in seen:
            problems.append(f"[blueprints] declares {entry.path!r} twice")
        seen.add(entry.path)
        if not entry.owners:
            problems.append(
                f"[blueprints] {entry.path!r} declares no owners, so no seat is answerable "
                "for keeping it current"
            )

    # The index is the authoritative anchor for the pending roll-up, so one that
    # does not name a page below the blueprint directory is a config error, not a
    # quiet fall back to counting prose. This is lexical on purpose — the same
    # rule has to hold for a hand-edited config, with or without the files on
    # disk. `.` is the directory itself, `..` and `../x` are above it.
    if blueprints.index:
        normalised = os.path.normpath(blueprints.index.replace("\\", "/"))
        if (
            os.path.isabs(normalised)
            or normalised in (".", "..")
            or normalised.startswith("../")
        ):
            problems.append(
                f"[blueprints].index must name a page below [blueprints].dir, but "
                f"{blueprints.index!r} does not"
            )

    for label, pattern in (
        ("states.verified", blueprints.states.verified),
        ("states.candidate", blueprints.states.candidate),
        ("states.pending", blueprints.states.pending),
        ("evidence.pattern", blueprints.evidence.pattern),
    ):
        if pattern is None:
            continue
        try:
            re.compile(pattern)
        except re.error as exc:
            problems.append(f"[blueprints.{label}] is not a valid regular expression: {exc}")

    selector = blueprints.states.selector_pending
    if selector is not None:
        # An unsupported selector is a config error, never a quiet fall back to
        # the regex: the fallback is only for a valid selector that matches
        # nothing. Otherwise a typo would read as "0 pending".
        try:
            parse_selector(selector)
        except SelectorError as exc:
            problems.append(f"[blueprints.states].selector_pending {exc}")
        else:
            targets = [entry.path for entry in blueprints.files]
            if blueprints.index:
                targets.append(blueprints.index)
            if targets and not any(
                target.lower().endswith(HTML_SUFFIXES) for target in targets
            ):
                problems.append(
                    "[blueprints.states].selector_pending is declared but no blueprint or "
                    "index is HTML, so the selector can never match. Remove it and rely on "
                    "[blueprints.states].pending, or point index at the HTML page."
                )

    if blueprints.require_evidence and not blueprints.evidence.pattern:
        problems.append(
            "[blueprints].require_evidence is true but [blueprints.evidence].pattern is "
            "missing, so there is nothing to recognise a citation with"
        )
    if blueprints.evidence.pattern and not blueprints.evidence.roots:
        problems.append(
            "[blueprints.evidence].pattern is declared without roots, so a citation could "
            "not be resolved to a path on disk"
        )
    for root in blueprints.evidence.roots:
        if Path(root).is_absolute():
            problems.append(
                f"[blueprints.evidence].roots entry {root!r} is absolute; roots are relative "
                "to the project root so the config stays portable"
            )

    for trigger in blueprints.triggers:
        if trigger not in BLUEPRINT_TRIGGERS:
            problems.append(
                f"[blueprints].triggers has unknown value {trigger!r}; "
                f"known: {BLUEPRINT_TRIGGERS}"
            )
    if not blueprints.triggers:
        problems.append(
            "[blueprints].triggers is empty, so every edit would count as untriggered"
        )

    return problems
