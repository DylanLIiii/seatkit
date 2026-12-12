"""`seatkit doctor`: the single health check.

Every check is read-only and reports a problem rather than fixing it. It is an
idempotent command so the machine's own scheduler can run it; seatkit never
leaves a resident process behind.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import assignments, blueprints
from . import decisions as decisions_mod
from . import hosts, ledger, presets, registry
from .config import Config, validate, validate_blueprints


ERROR = "error"
WARN = "warn"


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    hint: str | None = None
    # A warning is visible but does not fail the run. Three of the blueprint
    # disciplines are conventions a project may reasonably be partway through
    # adopting; turning those red would train people to ignore a red doctor.
    severity: str = ERROR

    @property
    def failed(self) -> bool:
        return not self.ok and self.severity == ERROR

    @property
    def warned(self) -> bool:
        return not self.ok and self.severity == WARN

    def as_dict(self) -> dict[str, Any]:
        out = {
            "name": self.name,
            "ok": self.ok,
            "detail": self.detail,
            "severity": self.severity,
        }
        if self.hint:
            out["hint"] = self.hint
        return out


@dataclass
class Report:
    checks: list[Check] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True when nothing failed. Warnings do not change the exit code."""
        return not any(check.failed for check in self.checks)

    @property
    def warnings(self) -> list[Check]:
        return [check for check in self.checks if check.warned]

    def add(
        self,
        name: str,
        ok: bool,
        detail: str,
        hint: str | None = None,
        severity: str = ERROR,
    ) -> None:
        self.checks.append(
            Check(name=name, ok=ok, detail=detail, hint=hint, severity=severity)
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "warnings": len(self.warnings),
            "checks": [c.as_dict() for c in self.checks],
        }


def run(config: Config, *, skip_smoke: bool = False) -> Report:
    report = Report()

    problems = validate(config)
    report.add(
        "config",
        not problems,
        "config and store are consistent" if not problems else "; ".join(problems),
        hint=f"edit {config.path}" if problems else None,
    )

    if config.preset not in presets.AVAILABLE:
        report.add(
            "preset",
            False,
            f"[project].preset is {config.preset!r}, which this version does not ship",
            hint=f"available: {', '.join(presets.AVAILABLE)}",
        )
    else:
        report.add("preset", True, f"preset {config.preset}")

    sizes = ledger.seat_sizes(config)
    over = {
        name: kb for name, kb in sizes.items() if kb > config.ledger.budget_seat_kb
    }
    total = ledger.total_kb(config)
    report.add(
        "ledger-budget",
        not over and total <= config.ledger.budget_total_kb,
        (
            f"total {total:.1f} KB of {config.ledger.budget_total_kb} KB"
            + (
                "; over budget: "
                + ", ".join(f"{n} {kb:.0f} KB" for n, kb in sorted(over.items()))
                if over
                else ""
            )
        ),
        hint="seatkit archive --seat <seat>" if over or total > config.ledger.budget_total_kb else None,
    )

    stale = registry.unknown_state_seats(config)
    report.add(
        "registry",
        not stale,
        f"{len(config.seats)} seat{'s' if len(config.seats) != 1 else ''} declared"
        + (f"; state for undeclared seats: {', '.join(stale)}" if stale else ""),
        hint="seatkit seat rm <seat>" if stale else None,
    )

    expired = decisions_mod.expired(config)
    open_count = len(decisions_mod.open_items(config))
    report.add(
        "decisions",
        not expired,
        f"{open_count} open"
        + (
            f"; {len(expired)} past their deadline: "
            + ", ".join(f"{d['id']} ({d.get('owner', '?')})" for d in expired)
            if expired
            else ""
        ),
        hint="seatkit decide list --expired" if expired else None,
    )

    # Two writes make an assignment move: the brief's status and the report
    # file (or the acceptance record). Neither order is atomic, so look for the
    # states a crash between them would leave rather than assuming they agree.
    briefs = assignments.listing(config)
    stranded: list[str] = []
    orphan_reports: list[str] = []
    undecided: list[str] = []
    decided_ids = {record.get("brief") for record in assignments.acceptances(config)}
    for brief in briefs:
        status = brief.get("status")
        exists = Path(brief.get("report_path", "")).is_file()
        if status in (assignments.OPEN, assignments.CANCELLED) and exists:
            orphan_reports.append(f"{brief['id']} ({status}, report on disk)")
        if status == assignments.REPORTED and not exists:
            stranded.append(f"{brief['id']} (reported, report missing)")
        if status in (assignments.ACCEPTED, assignments.REJECTED) and brief["id"] not in decided_ids:
            undecided.append(f"{brief['id']} ({status}, no acceptance record)")
    trouble = orphan_reports + stranded + undecided
    open_briefs = [b for b in briefs if b.get("status") in (assignments.OPEN, assignments.REPORTED)]
    report.add(
        "assignments",
        not trouble,
        f"{len(briefs)} brief{'s' if len(briefs) != 1 else ''}, {len(open_briefs)} still open"
        + ("; " + ", ".join(trouble) if trouble else ""),
        hint="seatkit brief show <id> — a half-written move needs a human" if trouble else None,
    )

    _blueprint_checks(config, report)

    for host_name in sorted(config.hosts):
        adapter = hosts.adapter(config, host_name)
        caps = adapter.capabilities()
        if skip_smoke:
            report.add(
                f"host:{host_name}",
                True,
                f"declared (inject={caps.can_inject}, wake={caps.can_wake}); smoke skipped",
            )
            continue
        result = adapter.smoke()
        report.add(
            f"host:{host_name}",
            result.ok,
            f"{result.detail} (inject={caps.can_inject}, wake={caps.can_wake})",
            hint=f"check [hosts.{host_name}] in {config.path}" if not result.ok else None,
        )

    return report


def _index_check(
    config: Config, report: Report, statuses: list[blueprints.Status]
) -> None:
    """The index: does it exist, is it a page, does it reach every blueprint.

    Missing stays a warning, as it always has been — a project may declare the
    page before writing it. Pointing the key at a directory is an error instead:
    a directory can never become the page, and leaving it green costs the
    pending roll-up its authoritative anchor without saying so.
    """
    if not config.blueprints.index:
        return
    index = config.blueprint_index()
    if index is not None and index.exists() and not index.is_file():
        kind = "a directory" if index.is_dir() else "not a regular file"
        report.add(
            "blueprint:index",
            False,
            f"[blueprints].index is {kind}, so it cannot be the one page a human reads: {index}",
            hint=f"point [blueprints].index at a file in {config.blueprints.dir}",
        )
        return
    if index is None or not index.is_file():
        report.add(
            "blueprint:index",
            False,
            f"[blueprints].index does not exist: {index}",
            hint="the index is the one page a human reads; create it or drop the key",
            severity=WARN,
        )
        return
    if not index.is_relative_to(config.blueprint_dir()):
        # The config spells a page inside the directory, so validation passed;
        # a link took it somewhere else. Readers and the pending count would
        # follow that page while the directory holds a different story.
        report.add(
            "blueprint:index",
            False,
            f"[blueprints].index {config.blueprints.index!r} resolves outside "
            f"{config.blueprints.dir}: {index}",
            hint="make the index a page inside the blueprint directory, not a link out of it",
            severity=WARN,
        )
        return
    if not statuses:
        report.add(
            "blueprint:index",
            True,
            f"{config.blueprints.index} is there; no blueprints declared yet to link",
        )
        return
    mentioned = blueprints.index_mentions(config)
    absent = [item.path for item in statuses if item.path not in mentioned]
    report.add(
        "blueprint:index",
        not absent,
        f"the index links all {len(statuses)} blueprints"
        if not absent
        else "not reachable from the index: " + ", ".join(absent),
        hint="a blueprint nobody can find from the index is not doing its job"
        if absent
        else None,
        severity=WARN,
    )


def _blueprint_checks(config: Config, report: Report) -> None:
    """The evergreen-blueprint checks.

    Silent unless the project declares [blueprints]: with no section there is
    no layout to assume, and a project that does not use blueprints should see
    no blueprint output at all.

    This function reads and never writes. In particular it does not create a
    baseline in `state/blueprints.json` — only `blueprint touch` does that, so
    `doctor` stays safe for a scheduler to run.
    """
    if not config.blueprints.declared:
        return

    # A malformed [blueprints] — an unsupported selector, a bad regex — would
    # make the reads below raise and take the whole report with it. The point
    # of doctor is to list every problem at once, so stop at a named failure
    # here and let the rest of the checks still run.
    config_problems = validate_blueprints(config)
    if config_problems:
        report.add(
            "blueprint:config",
            False,
            "; ".join(config_problems),
            hint=f"fix [blueprints] in {config.path}",
        )
        return

    directory = config.blueprint_dir()
    if not directory.is_relative_to(config.root.resolve()):
        # A shared docs location outside the project may be deliberate, so
        # this reads on and warns. `blueprint init` refuses to write there.
        report.add(
            "blueprint:dir",
            False,
            f"[blueprints].dir resolves outside the project: {directory}",
            hint="blueprints are this project's current state; keep them in the project",
            severity=WARN,
        )
    if not directory.is_dir():
        report.add(
            "blueprint:files",
            False,
            f"[blueprints].dir does not exist: {directory}",
            hint=f"create it or fix [blueprints].dir in {config.path}",
        )
        return

    statuses = blueprints.status(config)
    if not statuses:
        report.add(
            "blueprint:files",
            True,
            f"none declared; the directory is {config.blueprints.dir}",
        )
        # A project that has just turned blueprints on declares no files yet, so
        # returning here skipped the index check in exactly the state where a
        # bad index is most likely and least visible.
        _index_check(config, report, statuses)
        return

    # --- errors ---

    missing = [item.path for item in statuses if not item.exists]
    pending = blueprints.roll_up(config, statuses)
    report.add(
        "blueprint:files",
        not missing,
        f"{len(statuses)} declared, {pending.count} pending"
        + (
            f" ({pending.detail})"
            if pending.authoritative
            else " (indicative: no structural anchor to count)"
        )
        + (f"; missing: {', '.join(missing)}" if missing else ""),
        hint="a declared blueprint must exist, or stop declaring it" if missing else None,
    )

    shadows = blueprints.shadow_copies(config)
    flat = [f"{name} ← {', '.join(copies)}" for name, copies in sorted(shadows.items())]
    report.add(
        "blueprint:shadows",
        not shadows,
        "no dated or versioned copies beside a blueprint"
        if not shadows
        else "; ".join(flat),
        hint=(
            "a blueprint is overwritten in place; delete the copy, or whitelist the name "
            "in [blueprints].ignore if it is legitimate"
            if shadows
            else None
        ),
    )

    unowned: list[str] = []
    for item in statuses:
        for owner in item.owners:
            if owner not in config.seats:
                unowned.append(f"{item.path} → {owner}")
    report.add(
        "blueprint:owners",
        not unowned,
        "every blueprint is owned by a declared seat"
        if not unowned
        else "owners that are not declared seats: " + ", ".join(unowned),
        hint="seatkit seat set <seat> …, or fix the owners in [blueprints].files" if unowned else None,
    )

    if config.blueprints.require_evidence or config.blueprints.evidence.pattern:
        broken = [
            f"{item.path} → {citation}"
            for item in statuses
            for citation in item.broken_citations
        ]
        cited = sum(len(item.citations) for item in statuses)
        no_evidence = [
            item.path
            for item in statuses
            if item.exists and config.blueprints.require_evidence and not item.citations
        ]
        trouble = broken + [f"{path} (cites nothing)" for path in no_evidence]
        report.add(
            "blueprint:evidence",
            not trouble,
            f"{cited} citation{'s' if cited != 1 else ''} all resolve"
            if not trouble
            else "; ".join(trouble),
            hint=(
                "a causal evidence chain has to point at something that exists"
                if trouble
                else None
            ),
        )

    # --- warnings ---

    unmarked = [item.path for item in statuses if item.exists and not item.marked]
    report.add(
        "blueprint:states",
        not unmarked,
        "every blueprint carries a state mark"
        if not unmarked
        else "no state mark found in: " + ", ".join(unmarked),
        hint="mark the content verified / candidate / pending" if unmarked else None,
        severity=WARN,
    )

    if config.blueprints.require_diagram:
        no_diagram = [item.path for item in statuses if item.exists and not item.has_diagram]
        report.add(
            "blueprint:diagram",
            not no_diagram,
            "every blueprint has a diagram"
            if not no_diagram
            else "no diagram found in: " + ", ".join(no_diagram),
            hint="the diagram is meant to stay in step with the text" if no_diagram else None,
            severity=WARN,
        )

    _index_check(config, report, statuses)

    untriggered = [item.path for item in statuses if item.untriggered]
    needs_refresh = [
        f"{item.path} ({'; '.join(item.needs_refresh)})"
        for item in statuses
        if item.needs_refresh
    ]
    never = [item.path for item in statuses if item.exists and item.never_touched]
    detail_parts = []
    if untriggered:
        detail_parts.append("changed with no trigger recorded: " + ", ".join(untriggered))
    if needs_refresh:
        detail_parts.append("a ruling says these need updating: " + ", ".join(needs_refresh))
    if never:
        detail_parts.append(f"{len(never)} with no baseline yet")
    report.add(
        "blueprint:stale",
        not (untriggered or needs_refresh),
        "; ".join(detail_parts) if detail_parts else "all baselines current",
        hint=(
            "record the reason with: seatkit blueprint touch <path> --trigger <trigger>"
            if untriggered or needs_refresh or never
            else None
        ),
        severity=WARN,
    )
