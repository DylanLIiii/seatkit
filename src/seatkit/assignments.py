"""The assignment loop: brief → report → accept.

The rule this module exists to enforce is that the bar is set *before* the
work, not negotiated after it. A brief names the seat, the fields the report
must contain and the commands that will decide acceptance; all three are
snapshotted into the brief record, so editing the config later cannot change
what was agreed. `report` refuses a delivery that is missing a required field,
and `accept` runs the brief's own checks rather than asking a human to
remember them.

Three facts worth knowing before reading on:

* **Acceptance checks are shell commands.** `accept` executes them, in the
  project root, with a timeout. A brief is therefore as trusted as the config.
* **A report lands at the path the brief declared**, not at a path the seat
  picks, which is what makes "where is the report for X" answerable. A
  re-delivery after a rejection rotates the previous file to `.v<n>.md` instead
  of overwriting the evidence.
* **Status changes happen under the file's lock** (`jsonl.update`) with a
  state check, so two seats reporting at once cannot both win. The ledger
  append that follows is a separate write; the orders are chosen so that a
  crash between the two leaves a state `doctor` can see (see `doctor.py`).
"""

from __future__ import annotations

import re
import subprocess
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from . import jsonl
from .config import Config
from .store import assignments_path, acceptances_path

OPEN = "open"
REPORTED = "reported"
ACCEPTED = "accepted"
REJECTED = "rejected"
CANCELLED = "cancelled"
STATUSES = (OPEN, REPORTED, ACCEPTED, REJECTED, CANCELLED)

DEFAULT_CHECK_TIMEOUT = 300
OUTPUT_TAIL_CHARS = 2000


class AssignmentError(Exception):
    """A brief does not exist, or the requested move is not legal from here."""


@dataclass(frozen=True)
class CheckResult:
    name: str
    command: str
    ok: bool
    exit_code: int | None
    output: str = ""
    timed_out: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "command": self.command,
            "ok": self.ok,
            "exit": self.exit_code,
            "output": self.output,
            "timed_out": self.timed_out,
        }


@dataclass(frozen=True)
class Delivery:
    brief: dict[str, Any]
    path: Path
    rotated_to: Path | None = None


@dataclass(frozen=True)
class Acceptance:
    brief: dict[str, Any]
    ok: bool
    checks: tuple[CheckResult, ...] = ()
    forced: bool = False
    reason: str | None = None
    missing: tuple[str, ...] = ()
    record: dict[str, Any] = field(default_factory=dict)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


# --- naming and paths -------------------------------------------------------


def slugify(text: str, *, fallback: str = "brief", limit: int = 48) -> str:
    """A filename-safe slug. Keeps CJK, drops anything that could leave a directory.

    Titles are written by humans and agents, so a slug has to survive slashes,
    dots, quotes and emoji without ever producing `..` or an empty name.
    """
    text = unicodedata.normalize("NFKC", text)
    kept = []
    for ch in text:
        if ch.isalnum():
            kept.append(ch.lower())
        elif ch in " -_/\\.,:;·—–":
            kept.append("-")
    slug = re.sub(r"-{2,}", "-", "".join(kept)).strip("-")
    slug = slug[:limit].strip("-")
    return slug or fallback


def report_path(config: Config, *, seat: str, slug: str, brief_id: str, date: str | None = None) -> Path:
    """Render `report.path_template`, then prove the result stays where it belongs.

    The template is config, not user input, but the values that go into it are
    not, so every one of them is slugified first and the resolved path is
    checked against the store and the project root.
    """
    values = {
        "store": str(config.store),
        "root": str(config.root),
        "seat": slugify(seat, fallback="seat"),
        "slug": slug,
        "id": slugify(brief_id, fallback="id"),
        "date": date or _today(),
        "name": slugify(config.name, fallback="project"),
    }
    try:
        rendered = config.report.path_template.format(**values)
    except KeyError as exc:
        raise AssignmentError(
            f"report.path_template uses unknown placeholder {exc.args[0]!r}; "
            f"available: {', '.join(sorted(values))}"
        ) from None
    path = Path(rendered).expanduser()
    if not path.is_absolute():
        path = (config.root / path).resolve()
    else:
        path = path.resolve()
    allowed = [config.store.resolve(), config.root.resolve()]
    if not any(path == base or base in path.parents for base in allowed):
        raise AssignmentError(
            f"report.path_template resolves to {path}, which is outside both the store "
            f"({config.store}) and the project root ({config.root})"
        )
    return path


def _rotate(path: Path) -> Path | None:
    """Move an existing report aside as `<stem>.v<n><suffix>`; keep the evidence."""
    if not path.exists():
        return None
    index = 1
    while True:
        candidate = path.with_name(f"{path.stem}.v{index}{path.suffix}")
        if not candidate.exists():
            break
        index += 1
    path.replace(candidate)
    return candidate


# --- required fields --------------------------------------------------------


def _normalise(name: str) -> str:
    """Compare field names ignoring case, spaces, hyphens and underscores."""
    return re.sub(r"[\s_\-]+", "", unicodedata.normalize("NFKC", name)).casefold()


def parse_sections(text: str) -> dict[str, str]:
    """Markdown headings → section body, keyed by normalised heading."""
    sections: dict[str, str] = {}
    current: str | None = None
    buffer: list[str] = []
    in_fence = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
        heading = None
        if not in_fence:
            match = re.match(r"^\s{0,3}(#{1,6})\s+(.*)$", line)
            if match:
                heading = match.group(2).strip().rstrip("#").strip()
        if heading is not None:
            if current is not None:
                sections[current] = "\n".join(buffer).strip()
            current = _normalise(heading)
            buffer = []
            continue
        if current is not None:
            buffer.append(line)
    if current is not None:
        sections[current] = "\n".join(buffer).strip()
    return sections


def missing_fields(text: str, required: Iterable[str]) -> tuple[str, ...]:
    """Required fields with no heading, or a heading with nothing under it."""
    sections = parse_sections(text)
    return tuple(name for name in required if not sections.get(_normalise(name)))


def heading_for(name: str) -> str:
    """`accept_check` → `Accept check`; CJK and anything else is left alone."""
    pretty = name.replace("_", " ").replace("-", " ").strip()
    if pretty and pretty.isascii():
        pretty = pretty[0].upper() + pretty[1:]
    return pretty or name


def compose(required: Iterable[str], fields: dict[str, str], *, title: str | None = None) -> str:
    """Build a report from `--field` values, in the order the brief declares them."""
    by_norm = {_normalise(k): v for k, v in fields.items()}
    lines: list[str] = []
    if title:
        lines += [f"# {title}", ""]
    used: set[str] = set()
    for name in required:
        key = _normalise(name)
        used.add(key)
        lines += [f"## {heading_for(name)}", "", (by_norm.get(key) or "").strip(), ""]
    for name, value in fields.items():
        if _normalise(name) in used:
            continue
        lines += [f"## {heading_for(name)}", "", value.strip(), ""]
    return "\n".join(lines).rstrip() + "\n"


# --- records ----------------------------------------------------------------


def parse_check(raw: str) -> dict[str, str]:
    """`name=command`, splitting on the first `=` so commands may contain one."""
    name, sep, command = raw.partition("=")
    if not sep or not name.strip() or not command.strip():
        raise AssignmentError(
            f"check {raw!r} is not in `name=command` form, e.g. --check 'tests=pytest -q'"
        )
    return {"name": name.strip(), "command": command.strip()}


def create(
    config: Config,
    *,
    seat: str,
    title: str,
    body: str = "",
    checks: Iterable[dict[str, str]] = (),
    required: Iterable[str] | None = None,
    due: str | None = None,
    slug: str | None = None,
    check_timeout: int = DEFAULT_CHECK_TIMEOUT,
    created_by: str = "coordinator",
) -> dict[str, Any]:
    config.seat(seat)  # raises for an unknown seat
    title = title.strip()
    if not title:
        raise AssignmentError("a brief needs a title")
    brief_id = uuid.uuid4().hex[:6]
    resolved_slug = slugify(slug or title)
    path = report_path(config, seat=seat, slug=resolved_slug, brief_id=brief_id)
    # The default template is date + slug, so two briefs to one seat with the
    # same title on the same day would share a path — and the second delivery
    # would rotate the first brief's report aside as if it were an earlier
    # attempt at the same work. Make the path unique when it is already taken.
    taken = {row.get("report_path") for row in jsonl.read(assignments_path(config))}
    if str(path) in taken:
        path = path.with_name(f"{path.stem}-{brief_id}{path.suffix}")
    record = {
        "id": brief_id,
        "ts": _now(),
        "seat": seat,
        "title": title,
        "body": body.strip(),
        "slug": resolved_slug,
        # Snapshotted on purpose: a later config edit must not move the bar for
        # work already handed out.
        "required": list(required if required is not None else config.report.required),
        "checks": [dict(check) for check in checks],
        "check_timeout": int(check_timeout),
        "report_path": str(path),
        "due": due,
        "status": OPEN,
        "created_by": created_by,
        "attempts": 0,
    }
    jsonl.append(assignments_path(config), record)
    return record


def listing(
    config: Config, *, seat: str | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    rows = list(jsonl.read(assignments_path(config)))
    if seat:
        rows = [r for r in rows if r.get("seat") == seat]
    if status:
        rows = [r for r in rows if r.get("status") == status]
    return rows


def show(config: Config, brief_id: str) -> dict[str, Any]:
    matches = [r for r in jsonl.read(assignments_path(config)) if r.get("id") == brief_id]
    if not matches:
        known = [r.get("id", "?") for r in jsonl.read(assignments_path(config))]
        raise AssignmentError(
            f"no brief {brief_id!r}; known briefs: {', '.join(known[-8:]) or '(none)'}"
        )
    return matches[-1]


def _transition(
    config: Config,
    brief_id: str,
    allowed_from: tuple[str, ...],
    mutate: Callable[[dict[str, Any]], None],
) -> dict[str, Any]:
    """Change one brief's state under the file's lock, or refuse and say why."""

    def change(records: list[dict[str, Any]]):
        for record in records:
            if record.get("id") != brief_id:
                continue
            current = record.get("status", OPEN)
            if current not in allowed_from:
                raise AssignmentError(
                    f"brief {brief_id} is {current}; this needs it to be "
                    f"{' or '.join(allowed_from)}"
                )
            mutate(record)
            return records, dict(record)
        raise AssignmentError(f"no brief {brief_id!r}")

    return jsonl.update(assignments_path(config), change)


def deliver(config: Config, brief_id: str, text: str, *, seat: str | None = None) -> Delivery:
    """Validate a report, write it where the brief said, and mark the brief reported."""
    brief = show(config, brief_id)
    if seat is not None and seat != brief.get("seat"):
        raise AssignmentError(
            f"brief {brief_id} belongs to seat {brief.get('seat')!r}, not {seat!r}"
        )
    status = brief.get("status", OPEN)
    if status not in (OPEN, REPORTED, REJECTED):
        # Check before writing: rotating and writing first would displace the
        # accepted report and only then raise.
        raise AssignmentError(
            f"brief {brief_id} is {status}; this needs it to be "
            f"{OPEN}, {REPORTED} or {REJECTED}"
        )
    missing = missing_fields(text, brief.get("required", ()))
    if missing:
        raise AssignmentError(
            "report is missing required field(s): "
            + ", ".join(missing)
            + ". Each must be a `## <field>` heading with something under it."
        )
    path = Path(brief["report_path"])
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write the file first. If the process dies here the brief is still open
    # with a report file present, which `doctor` reports as an unregistered
    # delivery — recoverable, and visible.
    rotated = _rotate(path)
    path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
    record = _transition(
        config,
        brief_id,
        (OPEN, REPORTED, REJECTED),
        lambda r: r.update(
            {
                "status": REPORTED,
                "reported_at": _now(),
                "attempts": int(r.get("attempts", 0)) + 1,
            }
        ),
    )
    return Delivery(brief=record, path=path, rotated_to=rotated)


# --- acceptance -------------------------------------------------------------


def _tail(text: str) -> str:
    text = text.strip()
    if len(text) <= OUTPUT_TAIL_CHARS:
        return text
    return "…(truncated)…\n" + text[-OUTPUT_TAIL_CHARS:]


def run_checks(config: Config, brief: dict[str, Any]) -> tuple[CheckResult, ...]:
    """Run the brief's declared commands in the project root, with a timeout."""
    timeout = int(brief.get("check_timeout") or DEFAULT_CHECK_TIMEOUT)
    results: list[CheckResult] = []
    for check in brief.get("checks", ()):
        command = check.get("command", "")
        name = check.get("name", command[:20] or "check")
        try:
            completed = subprocess.run(
                command,
                shell=True,
                cwd=str(config.root),
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            results.append(
                CheckResult(
                    name=name,
                    command=command,
                    ok=False,
                    exit_code=None,
                    output=f"no result after {timeout}s",
                    timed_out=True,
                )
            )
            continue
        output = _tail((completed.stdout or "") + (completed.stderr or ""))
        results.append(
            CheckResult(
                name=name,
                command=command,
                ok=completed.returncode == 0,
                exit_code=completed.returncode,
                output=output,
            )
        )
    return tuple(results)


def accept(
    config: Config,
    brief_id: str,
    *,
    force: bool = False,
    reason: str | None = None,
    skip_checks: bool = False,
) -> Acceptance:
    """Decide a reported brief by running its own checks.

    `force` accepts in spite of a failure and demands a reason; the failure is
    still recorded, because an acceptance that hides what it overrode is worse
    than no record at all.
    """
    brief = show(config, brief_id)
    status = brief.get("status")
    if status in (ACCEPTED, CANCELLED):
        raise AssignmentError(f"brief {brief_id} is already {status}")
    if status != REPORTED and not force:
        raise AssignmentError(
            f"brief {brief_id} is {status}: there is no report to accept yet "
            f"(expected report at {brief.get('report_path')})"
        )
    if force and not (reason or "").strip():
        raise AssignmentError("--force needs --reason: what is being overridden, and why")

    path = Path(brief.get("report_path", ""))
    missing: tuple[str, ...] = ()
    if path.is_file():
        missing = missing_fields(path.read_text(encoding="utf-8"), brief.get("required", ()))
    elif status == REPORTED:
        missing = ("(the report file is gone)",)

    checks = () if skip_checks else run_checks(config, brief)
    passed = all(check.ok for check in checks) and not missing and path.is_file()
    ok = passed or force

    record = {
        "id": uuid.uuid4().hex[:8],
        "ts": _now(),
        "brief": brief_id,
        "seat": brief.get("seat"),
        "ok": ok,
        "passed_on_its_own": passed,
        "forced": bool(force and not passed),
        "reason": (reason or "").strip() or None,
        "missing": list(missing),
        "checks": [check.as_dict() for check in checks],
        "skipped_checks": bool(skip_checks),
        "report_path": str(path),
    }
    # Audit record first: an acceptance recorded without a matching brief
    # status is visible to `doctor`, whereas a status with no record is a
    # decision with no evidence.
    jsonl.append(acceptances_path(config), record)
    updated = _transition(
        config,
        brief_id,
        (OPEN, REPORTED, REJECTED),
        lambda r: r.update(
            {
                "status": ACCEPTED if ok else REJECTED,
                "decided_at": _now(),
                "last_acceptance": record["id"],
            }
        ),
    )
    return Acceptance(
        brief=updated,
        ok=ok,
        checks=checks,
        forced=bool(force and not passed),
        reason=record["reason"],
        missing=missing,
        record=record,
    )


def acceptances(config: Config, brief_id: str | None = None) -> list[dict[str, Any]]:
    rows = list(jsonl.read(acceptances_path(config)))
    if brief_id:
        rows = [r for r in rows if r.get("brief") == brief_id]
    return rows


def cancel(config: Config, brief_id: str, reason: str) -> dict[str, Any]:
    if not reason.strip():
        raise AssignmentError("cancelling a brief needs a reason")
    return _transition(
        config,
        brief_id,
        (OPEN, REPORTED, REJECTED),
        lambda r: r.update(
            {"status": CANCELLED, "decided_at": _now(), "cancel_reason": reason.strip()}
        ),
    )


# --- the text handed to the seat -------------------------------------------


def handout(config: Config, brief: dict[str, Any]) -> str:
    """The paste-ready assignment text, including the bar it will be judged by."""
    lines = [
        f"Brief {brief['id']} for {brief['seat']}: {brief['title']}",
    ]
    if brief.get("due"):
        lines.append(f"Due: {brief['due']}")
    if brief.get("body"):
        lines += ["", brief["body"]]
    lines += [
        "",
        "Your report must contain these fields, each as a `## <field>` heading:",
    ]
    lines += [f"  - {name}" for name in brief.get("required", ())]
    if brief.get("checks"):
        lines += ["", "It will be accepted by running:"]
        lines += [f"  - {c['name']}: {c['command']}" for c in brief["checks"]]
    else:
        lines += ["", "No automated checks are declared; acceptance is a human read."]
    fields = " ".join(f"--field {name}=…" for name in brief.get("required", ()))
    lines += [
        "",
        f"Deliver it with:  seatkit report {brief['id']} --file <your-report>.md",
        f"or, for a short one:  seatkit report {brief['id']} {fields}".rstrip(),
        f"It will be stored at: {brief['report_path']}",
    ]
    return "\n".join(lines)
