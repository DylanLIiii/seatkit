"""`seatkit doctor`: the single health check.

Every check is read-only and reports a problem rather than fixing it. It is an
idempotent command so the machine's own scheduler can run it; seatkit never
leaves a resident process behind.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import assignments
from . import decisions as decisions_mod
from . import hosts, ledger, presets, registry
from .config import Config, validate


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    hint: str | None = None

    def as_dict(self) -> dict[str, Any]:
        out = {"name": self.name, "ok": self.ok, "detail": self.detail}
        if self.hint:
            out["hint"] = self.hint
        return out


@dataclass
class Report:
    checks: list[Check] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(check.ok for check in self.checks)

    def add(self, name: str, ok: bool, detail: str, hint: str | None = None) -> None:
        self.checks.append(Check(name=name, ok=ok, detail=detail, hint=hint))

    def as_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "checks": [c.as_dict() for c in self.checks]}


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
