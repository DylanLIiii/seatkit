"""Command line interface.

Sixteen top-level commands, deliberately bounded. The count is a design red
line, not an accident: `blueprint` was added for the current-state face and
the pending roll-up was folded into `digest` rather than given a command of its
own, so the surface grew by one.

Enabling blueprints is `blueprint init`, a subcommand rather than a
seventeenth top-level command, for the same reason.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from . import assignments, blueprints
from . import decisions as decisions_mod
from . import doctor as doctor_mod
from . import hosts, inbox, initialise, ledger, presets, registry
from . import migrate as migrate_mod
from .assignments import AssignmentError
from .blueprints import BlueprintError
from .config import BLUEPRINT_TRIGGERS, KNOWN_KINDS, Config, ConfigError, load
from .ledger import LedgerError

IMPLEMENTED = (
    "init, doctor, seat, log, render, archive, decide, ring, digest, blueprint, "
    "preset, brief, report, accept, msg, migrate"
)


def _out(text: str = "") -> None:
    print(text)


def _load(args: argparse.Namespace) -> Config:
    return load(Path(args.config) if getattr(args, "config", None) else None)


# --- commands ---------------------------------------------------------------


def cmd_init(args: argparse.Namespace) -> int:
    result = initialise.run(
        root=Path(args.root).resolve(),
        store_path=Path(args.store),
        preset=args.preset,
        name=args.name,
        force=args.force,
    )
    _out(f"preset       {result.preset}")
    _out(f"config       {result.config_path}")
    _out(f"charter      {result.charter_path}")
    _out(f"instructions {result.instructions_path}")
    _out(f"store        {result.store_path}")
    _out()
    _out("Next: fill in the charter, declare your seats in the config, then `seatkit doctor`.")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    config = _load(args)
    report = doctor_mod.run(config, skip_smoke=args.skip_smoke)
    if args.json:
        _out(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    else:
        for check in report.checks:
            if check.ok:
                mark = "ok  "
            elif check.warned:
                mark = "warn"
            else:
                mark = "FAIL"
            _out(f"{mark} {check.name}: {check.detail}")
            if check.hint and not check.ok:
                _out(f"     → {check.hint}")
        _out()
        warnings = len(report.warnings)
        tail = f", {warnings} warning{'s' if warnings != 1 else ''}" if warnings else ""
        _out(("all checks passed" if report.ok else "problems found") + tail)
    return 0 if report.ok else 1


def cmd_seat(args: argparse.Namespace) -> int:
    config = _load(args)
    if args.seat_command == "list":
        rows = registry.listing(config)
        if args.json:
            _out(json.dumps(rows, ensure_ascii=False, indent=2))
            return 0
        if not rows:
            _out("no seats declared; add a [seats.<id>] table to the config")
            return 0
        width = max(len(row["id"]) for row in rows)
        for row in rows:
            scope = ",".join(row.get("scope") or []) or "-"
            seen = row.get("seen_at", "never")
            _out(f"{row['id']:<{width}}  {row['host']:<8} {row.get('ref') or '-':<12} {scope:<24} seen {seen}")
        return 0

    if args.seat_command == "show":
        row = registry.show(config, args.id)
        _out(json.dumps(row, ensure_ascii=False, indent=2))
        return 0

    if args.seat_command == "set":
        # The declaration lives in the config file, which a human owns; printing
        # the block keeps one source of truth instead of two writers.
        from .config import Seat

        seat = Seat(
            id=args.id,
            host=args.host or config.default_host,
            ref=args.ref,
            role=args.role or "seat",
            provider=args.provider,
            model=args.model,
            scope=tuple(args.scope or ()),
        )
        block = registry.render_config_block(seat)
        if args.id in config.seats:
            registry.touch(config, args.id, note="updated via seat set")
            _out(f"seat {args.id} already declared; its state was touched.")
        _out(f"Add or update this block in {config.path}:")
        _out()
        _out(block)
        return 0

    if args.seat_command == "rm":
        removed = registry.forget(config, args.id)
        _out(
            f"state for {args.id} removed; delete its [seats.{args.id}] table from {config.path} too"
            if removed
            else f"no stored state for {args.id}"
        )
        return 0
    return 2


def cmd_log(args: argparse.Namespace) -> int:
    config = _load(args)
    result = ledger.append(
        config, kind=args.kind, text=args.text, seat=args.seat, refs=args.ref or ()
    )
    _out(f"{result.entry['id']} {result.entry['kind']} → {result.path}")
    if result.archived_to:
        _out(f"budget reached, older entries archived to {result.archived_to}")
    for warning in result.warnings:
        _out(f"note: {warning}")
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    config = _load(args)
    target = ledger.render(config, args.seat)
    _out(f"rendered {target}")
    return 0


def cmd_archive(args: argparse.Namespace) -> int:
    config = _load(args)
    target = ledger.archive(config, args.seat)
    _out(f"archived to {target}" if target else "nothing to archive")
    return 0


def cmd_decide(args: argparse.Namespace) -> int:
    config = _load(args)
    if args.decide_command == "ask":
        record = decisions_mod.ask(
            config,
            question=args.question,
            owner=args.owner,
            options=args.option,
            default=args.default,
            timeout_hours=args.timeout_hours,
        )
        _out(f"{record['id']} queued for {record['owner']}, expires {record['expires_at']}")
        if record["on_timeout"] == "escalate":
            _out("on timeout: escalate (nothing is executed without an answer)")
        else:
            _out(f"on timeout: execute the default ({record['default']!r})")
        return 0

    if args.decide_command == "resolve":
        blueprints.ensure_declared(config, list(args.blueprint or ()))
        record = decisions_mod.resolve(config, args.id, answer=args.answer, by=args.by)
        _out(f"{record['id']} resolved: {record['answer']}")
        _blueprint_followup(config, args, f"decision {record['id']} resolved")
        return 0

    items = decisions_mod.expired(config) if args.expired else decisions_mod.open_items(config)
    if args.json:
        _out(json.dumps(items, ensure_ascii=False, indent=2))
        return 0
    if not items:
        _out("no expired decisions" if args.expired else "no open decisions")
        return 0
    for item in items:
        _out(f"{item['id']}  {item.get('owner', '?'):<16} expires {item.get('expires_at')}  {item['question']}")
    return 0


def cmd_ring(args: argparse.Namespace) -> int:
    config = _load(args)
    seat = config.seat(args.seat)
    adapter = hosts.adapter(config, seat.host)
    result = adapter.ring(seat.ref, args.message)
    if result.delivered:
        _out(result.detail)
        return 0
    # Either way the message is saved, so nothing is lost. The exit code says
    # which happened: 3 = this host cannot be woken, which is normal; 4 = the
    # host was asked and refused or broke, which someone has to fix.
    record = inbox.leave(config, seat.id, args.message)
    _out(f"{result.detail}; left as {record['id']} in the inbox for {seat.id}")
    _out(f"the seat collects it with: seatkit digest --seat {seat.id}")
    if result.error:
        _out(f"note: the host reported a problem — check [hosts.{seat.host}] and the seat's ref")
        return 4
    return 3


def cmd_digest(args: argparse.Namespace) -> int:
    config = _load(args)
    seat = config.seat(args.seat)
    open_for_seat = [d for d in decisions_mod.open_items(config) if d.get("owner") == seat.id]
    waiting = inbox.pending(config, seat.id)
    recent = ledger.entries(config, seat.id, limit=args.limit)

    _out(f"# {config.name} — digest for {seat.id}")
    _out()
    _out(f"scope: {', '.join(seat.scope) or '(not set in config)'}")
    _out()
    _out(f"inbox ({len(waiting)} unread):")
    for record in waiting:
        _out(
            f"  - {record['id']} from {record.get('from', '?')} at {record.get('ts')}: "
            + inbox.summarise(record)
        )
    _out()
    _out(f"open decisions you own ({len(open_for_seat)}):")
    for item in open_for_seat:
        _out(f"  - {item['id']} expires {item.get('expires_at')}: {item['question']}")
    if config.blueprints.declared and not config.blueprints.files:
        # Just opted in: nothing to roll up, so the section stays silent —
        # unless the index is already broken, which is the one thing worth
        # telling a seat that has no blueprints yet.
        index = config.blueprint_index()
        if index is not None and _index_problem(config, index) is not None:
            _out()
            _out(f"blueprints: the one page to read: {_index_line(config, index)}")
    if config.blueprints.declared and config.blueprints.files:
        # A digest is what a scheduler runs for a seat. A malformed
        # [blueprints] must not cost the seat its inbox and its decisions, so
        # this section degrades to one line instead of raising.
        try:
            statuses = blueprints.status(config)
            pending = blueprints.roll_up(config, statuses)
        except BlueprintError as exc:
            _out()
            _out(f"blueprints: cannot be read — {exc}")
            statuses = []
            pending = None
        if pending is not None:
            flagged = [item for item in statuses if item.needs_refresh]
            _out()
            _out(
                f"blueprints: {pending.count} pending"
                + ("" if pending.authoritative else " (indicative)")
                + (f", {len(flagged)} flagged for update" if flagged else "")
            )
            for item in statuses:
                if not item.pending.count and not item.needs_refresh and item.exists:
                    continue
                mine = " ← yours" if seat.id in item.owners else ""
                notes = []
                if not item.exists:
                    notes.append("MISSING")
                if item.needs_refresh:
                    notes.append("needs refresh: " + "; ".join(item.needs_refresh))
                if item.pending.source == "regex":
                    notes.append("count is indicative")
                tail = f" [{'; '.join(notes)}]" if notes else ""
                _out(f"  - {item.path}: {item.pending.count} pending{mine}{tail}")
            index = config.blueprint_index()
            if index:
                _out(f"  the one page to read: {_index_line(config, index)}")

    _out()
    _out(f"last {len(recent)} ledger entries:")
    for entry in recent:
        _out(f"  - {entry.get('ts')} {entry.get('kind')}: {entry.get('text')}")

    # Default is to leave the inbox unread: digest is designed to be called by
    # the machine's scheduler, and a cron run whose output nobody reads must not
    # silently consume a seat's messages. The seat acks when it has read them.
    if waiting and args.ack:
        inbox.mark_read(config, seat.id)
        _out()
        _out(f"{len(waiting)} message(s) marked read")
    elif waiting:
        _out()
        _out(f"still unread; the seat acks them with: seatkit digest --seat {seat.id} --ack")
    registry.touch(config, seat.id)
    return 0


def _index_problem(config: Config, index: Path) -> str | None:
    """Why the declared index is not the page it claims to be, or None."""
    if not index.is_file():
        return "a directory, not a page" if index.is_dir() else "missing, not a page"
    if not index.is_relative_to(config.blueprint_dir()):
        # The config spells a page inside the directory; a link took it out.
        return f"outside {config.blueprints.dir}, so not the declared page"
    return None


def _index_line(config: Config, index: Path) -> str:
    """The index path, with a word when it is not actually the page.

    `blueprint init` refuses an index that is not a page inside the blueprint
    directory, but a config written by hand — or a link — can still declare
    one. Printing such a path bare offers it as "the one page to read".
    """
    problem = _index_problem(config, index)
    if problem is None:
        return str(index)
    return f"{index} — {problem}; run seatkit doctor"


def _blueprint_followup(config: Config, args: argparse.Namespace, reason: str) -> None:
    """Flag the blueprints a ruling just made out of date, or remind the caller.

    Two of the three trigger events pass through this CLI — an acceptance that
    changes a default, and a resolved decision — so the tool can flag the
    blueprint itself rather than trust a seat to remember. It is a flag and
    never a prompt: both commands are run by agents and by the machine's
    scheduler, so nothing here may wait on stdin.
    """
    if not config.blueprints.declared:
        return
    chosen = list(getattr(args, "blueprint", None) or ())
    if chosen:
        blueprints.mark_refresh(config, chosen, reason)
        _out()
        _out(f"blueprint(s) flagged for update: {', '.join(chosen)}")
        _out("clear each one with: seatkit blueprint touch <path> --trigger <trigger>")
        return
    if getattr(args, "no_blueprint", False):
        return
    _out()
    _out(
        "note: if this changed a default or froze an interface, say which blueprint "
        "it affects with --blueprint <path> (or --no-blueprint to say none)"
    )


def _blueprint_init(config: Config, args: argparse.Namespace) -> int:
    """Report what enabling changed, and say plainly when it changed nothing."""
    result = blueprints.enable(
        config, directory=getattr(args, "directory", None), index=getattr(args, "index", None)
    )
    if result.section_written:
        _out(f"[blueprints] added to {result.config_path}")
    if result.directory_created:
        _out(f"created {result.directory}")
    if result.index_created:
        _out(f"created the index: {result.index_path}")
    for path in result.appended:
        _out(f"blueprint discipline appended to {path}")
    for note in result.skipped:
        _out(f"already done: {note}")
    for note in result.notes:
        _out(f"note: {note}")
    for problem in result.incomplete:
        _out(f"not done: {problem}")
    _out()
    if result.incomplete:
        # Whatever else this run managed, the project is not set up yet, and a
        # zero exit would tell a script that it is.
        _out("blueprints are not fully set up; see `not done` above")
        return 1
    if not result.changed:
        _out("nothing to do — blueprints are already set up for this project")
        return 0
    _out("Next: declare your documents in [blueprints].files, give each an owning seat,")
    _out("then `seatkit doctor` holds them to the discipline.")
    return 0


def cmd_blueprint(args: argparse.Namespace) -> int:
    config = _load(args)

    # `init` is the one subcommand that runs *before* the guard below: it is
    # how a project stops being undeclared.
    if args.blueprint_command == "init":
        return _blueprint_init(config, args)

    if not config.blueprints.declared:
        _out("this project declares no [blueprints] section, so there is nothing to list")
        _out("turn them on with: seatkit blueprint init")
        return 2

    if args.blueprint_command == "touch":
        record = blueprints.touch(config, args.path, trigger=args.trigger, by=args.by)
        _out(f"{record['path']} baseline recorded: {record['hash']} ({record['last_trigger']})")
        ledger.append(
            config,
            kind="progress",
            text=f"blueprint {record['path']} updated ({record['last_trigger']})",
            seat=args.by,
            refs=[record["path"]],
        )
        return 0

    statuses = blueprints.status(config)
    if args.json:
        _out(
            json.dumps(
                {
                    "dir": config.blueprints.dir,
                    "index": config.blueprints.index,
                    "blueprints": [item.as_dict() for item in statuses],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    pending = blueprints.roll_up(config, statuses)
    _out(f"# {config.name} — blueprints in {config.blueprints.dir}")
    _out()
    for item in statuses:
        flags = []
        if not item.exists:
            flags.append("MISSING")
        if item.untriggered:
            flags.append("changed with no trigger")
        if item.needs_refresh:
            flags.append("needs refresh")
        if item.exists and item.never_touched:
            flags.append("no baseline")
        if item.broken_citations:
            flags.append(f"{len(item.broken_citations)} broken citation(s)")
        # Say so per row: these are prose matches, so they will not add up to
        # an index roll-up, and a reader comparing the two deserves to know
        # which number to trust.
        if item.exists and not item.pending.authoritative:
            flags.append("count is a prose match")
        suffix = f"  [{'; '.join(flags)}]" if flags else ""
        owners = ", ".join(item.owners) or "(nobody)"
        _out(f"  {item.path}  — {owners}  {item.pending.count} pending{suffix}")
    _out()
    _out(
        f"{pending.count} pending in total"
        + (
            f" — {pending.detail}"
            if pending.authoritative
            else " (indicative: no structural anchor to count; the per-document"
            " figures above are prose matches)"
        )
    )
    if config.blueprints.index:
        index = config.blueprint_path(config.blueprints.index)
        _out(f"the one page to read: {_index_line(config, index)}")
    return 0


def cmd_preset(args: argparse.Namespace) -> int:
    if args.name:
        _out(presets.read(args.name, args.file))
        return 0
    for name in presets.AVAILABLE:
        first_line = presets.read(name, "instructions.md").splitlines()[0].lstrip("# ")
        _out(f"{name:<12} {first_line}")
    return 0


def cmd_brief(args: argparse.Namespace) -> int:
    config = _load(args)
    if args.brief_command == "list":
        rows = assignments.listing(config, seat=args.seat, status=args.status)
        if args.json:
            _out(json.dumps(rows, ensure_ascii=False, indent=2))
            return 0
        if not rows:
            _out("no briefs yet; hand work out with `seatkit brief new`")
            return 0
        for row in rows:
            due = f" due {row['due']}" if row.get("due") else ""
            _out(f"{row['id']}  {row.get('status','?'):<9} {row.get('seat','?'):<10} {row.get('title','')}{due}")
        return 0

    if args.brief_command == "show":
        brief = assignments.show(config, args.id)
        if args.json:
            _out(json.dumps(brief, ensure_ascii=False, indent=2))
            return 0
        if args.handout:
            _out(assignments.handout(config, brief))
            return 0
        _out(f"brief    {brief['id']} [{brief.get('status')}]")
        _out(f"seat     {brief.get('seat')}")
        _out(f"title    {brief.get('title')}")
        if brief.get("due"):
            _out(f"due      {brief['due']}")
        _out(f"report   {brief.get('report_path')}")
        _out(f"required {', '.join(brief.get('required', ())) or '(none)'}")
        for check in brief.get("checks", ()):
            _out(f"check    {check['name']}: {check['command']}")
        if brief.get("body"):
            _out()
            _out(brief["body"])
        for record in assignments.acceptances(config, brief["id"]):
            verdict = "accepted" if record.get("ok") else "rejected"
            forced = " (forced)" if record.get("forced") else ""
            _out(f"decided  {record.get('ts')} {verdict}{forced} {record.get('reason') or ''}".rstrip())
        return 0

    if args.brief_command == "cancel":
        record = assignments.cancel(config, args.id, args.reason)
        ledger.append(
            config,
            kind="brief",
            text=f"brief {record['id']} cancelled: {args.reason}",
            seat=record.get("seat"),
            refs=[record["id"]],
        )
        _out(f"brief {record['id']} cancelled")
        return 0

    # new
    checks = [assignments.parse_check(raw) for raw in (args.check or [])]
    brief = assignments.create(
        config,
        seat=args.seat,
        title=args.title,
        body=args.body or "",
        checks=checks,
        required=args.required,
        due=args.due,
        slug=args.slug,
        check_timeout=args.check_timeout,
        created_by=args.by,
    )
    result = ledger.append(
        config,
        kind="brief",
        # A pointer, not the body: the ledger has a byte budget and the brief
        # itself is already stored in full.
        text=f"brief {brief['id']} → {brief['seat']}: {brief['title']}",
        seat=brief["seat"],
        refs=[brief["id"], brief["report_path"]],
    )
    notice = f"Brief {brief['id']}: {brief['title']} — run `seatkit brief show {brief['id']} --handout`"
    record = inbox.leave(config, brief["seat"], notice, sender=args.by)
    _out(assignments.handout(config, brief))
    _out()
    _out(f"left in {brief['seat']}'s inbox as {record['id']}")
    for warning in result.warnings:
        _out(f"note: {warning}")
    if args.ring:
        seat = config.seat(brief["seat"])
        adapter = hosts.adapter(config, seat.host)
        ring = adapter.ring(seat.ref, notice)
        if ring.delivered:
            _out(f"rang {brief['seat']}: {ring.detail}")
            return 0
        _out(f"could not wake {brief['seat']}: {ring.detail}")
        _out(f"the seat collects it with: seatkit digest --seat {brief['seat']}")
        return 4 if ring.error else 3
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    config = _load(args)
    brief = assignments.show(config, args.id)
    if args.file:
        text = Path(args.file).read_text(encoding="utf-8")
    else:
        fields: dict[str, str] = {}
        for raw in args.field or []:
            name, sep, value = raw.partition("=")
            if not sep or not name.strip():
                raise AssignmentError(
                    f"field {raw!r} is not in `name=value` form, e.g. --field scope='the data loader'"
                )
            fields[name.strip()] = value
        if not fields:
            raise AssignmentError(
                "nothing to report: pass --file <report.md>, or one --field per required field "
                f"({', '.join(brief.get('required', ())) or 'none declared'})"
            )
        text = assignments.compose(brief.get("required", ()), fields, title=brief.get("title"))

    delivery = assignments.deliver(config, args.id, text, seat=args.seat)
    result = ledger.append(
        config,
        kind="report",
        text=f"report for brief {delivery.brief['id']} ({delivery.brief['title']})",
        seat=delivery.brief["seat"],
        refs=[delivery.brief["id"], str(delivery.path)],
    )
    _out(f"report written to {delivery.path}")
    if delivery.rotated_to:
        _out(f"the previous one was kept as {delivery.rotated_to.name}")
    _out(f"attempt {delivery.brief.get('attempts')}; brief {delivery.brief['id']} is now reported")
    _out(f"the coordinator accepts it with: seatkit accept {delivery.brief['id']}")
    for warning in result.warnings:
        _out(f"note: {warning}")
    return 0


def cmd_accept(args: argparse.Namespace) -> int:
    config = _load(args)
    # Before the verdict is written: a typo here must not leave the brief
    # accepted and the command failed.
    blueprints.ensure_declared(config, list(args.blueprint or ()))
    outcome = assignments.accept(
        config,
        args.id,
        force=args.force,
        reason=args.reason,
        skip_checks=args.skip_checks,
    )
    for check in outcome.checks:
        mark = "ok  " if check.ok else "FAIL"
        where = "timed out" if check.timed_out else f"exit {check.exit_code}"
        _out(f"{mark} {check.name}: {check.command} ({where})")
        if not check.ok and check.output:
            for line in check.output.splitlines()[-12:]:
                _out(f"     | {line}")
    if outcome.missing:
        _out(f"FAIL required field(s) missing from the report: {', '.join(outcome.missing)}")
    if args.skip_checks:
        _out("note: --skip-checks was used, so no declared check was run")
    _out()
    if outcome.ok and outcome.forced:
        _out(f"brief {args.id} ACCEPTED under --force: {outcome.reason}")
        _out("the failure above is recorded in the acceptance log")
    elif outcome.ok:
        _out(f"brief {args.id} accepted")
    else:
        _out(f"brief {args.id} REJECTED; the seat can deliver again with `seatkit report {args.id} …`")
    ledger.append(
        config,
        kind="accept",
        text=(
            f"brief {args.id} {'accepted' if outcome.ok else 'rejected'}"
            + (f" (forced: {outcome.reason})" if outcome.forced else "")
        ),
        seat=outcome.brief.get("seat"),
        refs=[args.id, outcome.record.get("id", "")],
    )
    if outcome.ok:
        _blueprint_followup(config, args, f"accepted brief {args.id}")
    return 0 if outcome.ok else 1


def cmd_msg(args: argparse.Namespace) -> int:
    config = _load(args)
    if args.msg_command == "send":
        config.seat(args.to)  # both ends must be declared seats
        config.seat(args.sender)
        record = inbox.leave(
            config,
            args.to,
            args.text,
            sender=args.sender,
            subject=args.subject,
            kind=args.kind,
            refs=args.ref or [],
        )
        _out(f"{record['id']} → {args.to} (from {args.sender}, {args.kind})")
        if not args.ring:
            _out(f"the seat sees it with: seatkit digest --seat {args.to}")
            return 0
        seat = config.seat(args.to)
        adapter = hosts.adapter(config, seat.host)
        ring = adapter.ring(seat.ref, inbox.summarise(record))
        if ring.delivered:
            _out(f"rang {args.to}: {ring.detail}")
            return 0
        # The envelope is already stored, so nothing is lost either way; the
        # exit code distinguishes "cannot be woken" from "the host broke".
        _out(f"could not wake {args.to}: {ring.detail}")
        _out(f"the seat collects it with: seatkit digest --seat {args.to}")
        return 4 if ring.error else 3

    if args.msg_command == "inbox":
        config.seat(args.seat)
        rows = inbox.received(config, args.seat) if args.all else inbox.pending(config, args.seat)
        if args.json:
            _out(json.dumps(rows, ensure_ascii=False, indent=2))
            return 0
        if not rows:
            _out(f"nothing {'' if args.all else 'unread '}for {args.seat}")
            return 0
        for record in rows:
            mark = " " if record.get("read") else "•"
            _out(f"{mark} {record['id']} {record.get('ts')} from {record.get('from')}: {inbox.summarise(record)}")
        if not args.all:
            _out()
            _out(f"mark them read with: seatkit digest --seat {args.seat} --ack")
        return 0

    # log
    config.seat(args.seat)
    rows = inbox.conversation(config, args.seat)
    if args.json:
        _out(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        _out(f"no messages to or from {args.seat}")
        return 0
    for record in rows:
        arrow = "←" if record.get("direction") == "in" else "→"
        other = record.get("from") if record.get("direction") == "in" else record.get("to")
        _out(f"{record.get('ts')} {arrow} {other:<10} {record['id']}  {inbox.summarise(record)}")
    return 0


def cmd_migrate(args: argparse.Namespace) -> int:
    config = _load(args)
    result = migrate_mod.run(
        config,
        markdown=[Path(p) for p in (args.markdown or [])],
        registry=Path(args.registry) if args.registry else None,
        seat=args.seat,
        write_it=args.write,
        append=args.append,
        fallback_date=args.fallback_date,
    )
    if not args.markdown and not args.registry:
        _out("nothing to import: pass --markdown <file> (repeatable) and/or --registry <file>")
        return 2

    if args.markdown:
        _out(
            f"{result.source_lines} content line(s) → {len(result.entries)} entr(y/ies)"
            + (f", {result.attached} line(s) attached to the entry above" if result.attached else "")
        )
        _out(f"{result.skipped_headings} heading(s) skipped")
        kinds: dict[str, int] = {}
        seats: dict[str, int] = {}
        for entry in result.entries:
            kinds[entry.kind] = kinds.get(entry.kind, 0) + 1
            seats[entry.seat or "(global)"] = seats.get(entry.seat or "(global)", 0) + 1
        _out("by kind: " + ", ".join(f"{k} {v}" for k, v in sorted(kinds.items())))
        _out("by seat: " + ", ".join(f"{k} {v}" for k, v in sorted(seats.items())))
        # The invariant this command exists to keep.
        _out(
            "every content line is accounted for"
            if result.accounted
            else f"MISMATCH: {result.source_lines} lines but {len(result.entries)} entries"
        )
    for warning in result.warnings:
        _out(f"note: {warning}")
    if result.seat_blocks:
        _out()
        _out(f"# {len(result.seat_blocks)} seat(s) found; paste into {config.path}:")
        for block in result.seat_blocks:
            _out()
            _out(block)
    if args.write:
        _out()
        if result.written:
            _out("written: " + ", ".join(f"{k} {v}" for k, v in sorted(result.written.items())))
            _out("the config block above is still yours to paste; migrate never edits the config")
        else:
            _out("nothing written")
    elif result.entries:
        _out()
        _out("this was a dry run; re-run with --write to append these entries")
        if args.sample:
            _out()
            for entry in result.entries[: args.sample]:
                text = entry.text.replace("\n", " ⏎ ")
                _out(f"  {entry.ts} [{entry.kind}] {entry.seat or '(global)'}: {text}")
    return 0 if result.accounted or not args.markdown else 1


# --- parser -----------------------------------------------------------------


def _add_blueprint_followup_args(parser: argparse.ArgumentParser) -> None:
    """Flags shared by the two commands that can make a blueprint out of date."""
    parser.add_argument(
        "--blueprint",
        action="append",
        metavar="PATH",
        help="repeatable; a blueprint this ruling makes out of date",
    )
    parser.add_argument(
        "--no-blueprint",
        action="store_true",
        help="this ruling affects no blueprint (silences the reminder)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="seatkit",
        description="Coordination core for a project run by several agent seats.",
    )
    parser.add_argument("--version", action="version", version=f"seatkit {__version__}")
    parser.add_argument("--config", help="path to .seatkit/seatkit.toml (default: search upwards)")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_init = subparsers.add_parser("init", help="write config, charter and store skeleton")
    p_init.add_argument("--store", required=True, help="absolute path of the external store")
    p_init.add_argument("--preset", default="research", choices=presets.AVAILABLE)
    p_init.add_argument("--root", default=".", help="project root (default: cwd)")
    p_init.add_argument("--name", help="project name (default: the root directory's name)")
    p_init.add_argument("--force", action="store_true", help="overwrite an existing config")
    p_init.set_defaults(func=cmd_init)

    p_doctor = subparsers.add_parser("doctor", help="run every health check (read-only)")
    p_doctor.add_argument("--json", action="store_true")
    p_doctor.add_argument("--skip-smoke", action="store_true", help="do not run host smoke commands")
    p_doctor.set_defaults(func=cmd_doctor)

    p_seat = subparsers.add_parser("seat", help="the seat registry")
    seat_sub = p_seat.add_subparsers(dest="seat_command", required=True)
    s_list = seat_sub.add_parser("list")
    s_list.add_argument("--json", action="store_true")
    s_show = seat_sub.add_parser("show")
    s_show.add_argument("id")
    s_set = seat_sub.add_parser("set", help="print the config block for a seat")
    s_set.add_argument("id")
    s_set.add_argument("--host")
    s_set.add_argument("--ref")
    s_set.add_argument("--role")
    s_set.add_argument("--provider")
    s_set.add_argument("--model")
    s_set.add_argument("--scope", nargs="*")
    s_rm = seat_sub.add_parser("rm", help="forget a seat's stored state")
    s_rm.add_argument("id")
    p_seat.set_defaults(func=cmd_seat)

    p_log = subparsers.add_parser("log", help="append a ledger entry")
    p_log.add_argument("text")
    p_log.add_argument("--kind", default="progress", choices=KNOWN_KINDS)
    p_log.add_argument("--seat", help="seat ledger to append to (default: the global one)")
    p_log.add_argument("--ref", action="append", help="repeatable reference")
    p_log.set_defaults(func=cmd_log)

    p_render = subparsers.add_parser("render", help="write the Markdown view of a ledger")
    p_render.add_argument("--seat")
    p_render.set_defaults(func=cmd_render)

    p_archive = subparsers.add_parser("archive", help="move older entries out of a ledger")
    p_archive.add_argument("--seat")
    p_archive.set_defaults(func=cmd_archive)

    p_decide = subparsers.add_parser("decide", help="decision record and queue")
    decide_sub = p_decide.add_subparsers(dest="decide_command", required=True)
    d_ask = decide_sub.add_parser("ask")
    d_ask.add_argument("question")
    d_ask.add_argument("--owner", required=True, help="who must answer")
    d_ask.add_argument("--option", action="append")
    d_ask.add_argument("--default")
    d_ask.add_argument("--timeout-hours", type=int)
    d_resolve = decide_sub.add_parser("resolve")
    d_resolve.add_argument("id")
    d_resolve.add_argument("--answer", required=True)
    d_resolve.add_argument("--by", required=True)
    _add_blueprint_followup_args(d_resolve)
    d_list = decide_sub.add_parser("list")
    d_list.add_argument("--expired", action="store_true")
    d_list.add_argument("--json", action="store_true")
    p_decide.set_defaults(func=cmd_decide)

    p_ring = subparsers.add_parser(
        "ring",
        help="wake a seat, or leave the message in its inbox (exit 3 by design, 4 on host error)",
    )
    p_ring.add_argument("--seat", required=True)
    p_ring.add_argument("--message", required=True)
    p_ring.set_defaults(func=cmd_ring)

    p_digest = subparsers.add_parser("digest", help="what a seat owes, for the machine's scheduler")
    p_digest.add_argument("--seat", required=True)
    p_digest.add_argument("--limit", type=int, default=10)
    p_digest.add_argument(
        "--ack",
        action="store_true",
        help="mark the inbox messages read (the seat does this once it has read them)",
    )
    p_digest.set_defaults(func=cmd_digest)

    p_blueprint = subparsers.add_parser(
        "blueprint",
        help="the current-state documents: what is pending, and what changed without a reason",
    )
    blueprint_sub = p_blueprint.add_subparsers(dest="blueprint_command", required=True)
    bp_init = blueprint_sub.add_parser(
        "init",
        help="turn blueprints on for this project: config, directory, index and the discipline",
    )
    bp_init.add_argument(
        "--dir",
        dest="directory",
        help="where the blueprints live, relative to the project root "
        "(default: docs/blueprints)",
    )
    bp_init.add_argument(
        "--index",
        help="file name of the one page a human reads first (default: index.md)",
    )
    bp_list = blueprint_sub.add_parser("list", help="every declared blueprint and its state")
    bp_list.add_argument("--json", action="store_true")
    bp_touch = blueprint_sub.add_parser(
        "touch", help="record that a blueprint was updated, and for which trigger"
    )
    bp_touch.add_argument("path", help="the blueprint's path, as declared in [blueprints].files")
    bp_touch.add_argument(
        "--trigger",
        required=True,
        help=f"why it changed; one of: {', '.join(BLUEPRINT_TRIGGERS)}",
    )
    bp_touch.add_argument("--by", help="which seat updated it")
    p_blueprint.set_defaults(func=cmd_blueprint)

    p_brief = subparsers.add_parser(
        "brief", help="hand work to a seat with a report path and acceptance checks"
    )
    brief_sub = p_brief.add_subparsers(dest="brief_command", required=True)
    b_new = brief_sub.add_parser("new", help="write a brief and tell the seat")
    b_new.add_argument("title")
    b_new.add_argument("--seat", required=True)
    b_new.add_argument("--body", help="what the work is, in full")
    b_new.add_argument(
        "--check",
        action="append",
        metavar="NAME=COMMAND",
        help="repeatable; run by `seatkit accept` in the project root",
    )
    b_new.add_argument(
        "--required",
        nargs="*",
        help="override the report fields this brief demands (default: report.required)",
    )
    b_new.add_argument("--due")
    b_new.add_argument("--slug", help="override the slug used in the report filename")
    b_new.add_argument(
        "--check-timeout",
        type=int,
        default=assignments.DEFAULT_CHECK_TIMEOUT,
        help=f"seconds per check (default {assignments.DEFAULT_CHECK_TIMEOUT})",
    )
    b_new.add_argument("--by", default="coordinator", help="who is handing this out")
    b_new.add_argument(
        "--ring", action="store_true", help="also wake the seat through its host"
    )
    b_list = brief_sub.add_parser("list")
    b_list.add_argument("--seat")
    b_list.add_argument("--status", choices=assignments.STATUSES)
    b_list.add_argument("--json", action="store_true")
    b_show = brief_sub.add_parser("show")
    b_show.add_argument("id")
    b_show.add_argument("--json", action="store_true")
    b_show.add_argument("--handout", action="store_true", help="print only the seat's copy")
    b_cancel = brief_sub.add_parser("cancel")
    b_cancel.add_argument("id")
    b_cancel.add_argument("--reason", required=True)
    p_brief.set_defaults(func=cmd_brief)

    p_report = subparsers.add_parser(
        "report", help="deliver a brief; refused if a required field is missing"
    )
    p_report.add_argument("id")
    p_report.add_argument("--file", help="a Markdown report with one `## <field>` per required field")
    p_report.add_argument(
        "--field",
        action="append",
        metavar="NAME=VALUE",
        help="repeatable; composes a short report instead of writing a file",
    )
    p_report.add_argument("--seat", help="assert the brief belongs to this seat")
    p_report.set_defaults(func=cmd_report)

    p_accept = subparsers.add_parser(
        "accept", help="run the brief's checks and record the verdict (exit 1 = rejected)"
    )
    p_accept.add_argument("id")
    p_accept.add_argument("--force", action="store_true", help="accept in spite of a failure")
    p_accept.add_argument("--reason", help="required with --force")
    p_accept.add_argument(
        "--skip-checks",
        action="store_true",
        help="do not run the declared checks (recorded in the acceptance log)",
    )
    _add_blueprint_followup_args(p_accept)
    p_accept.set_defaults(func=cmd_accept)

    p_msg = subparsers.add_parser(
        "msg", help="an envelope between two seats, stored at both ends"
    )
    msg_sub = p_msg.add_subparsers(dest="msg_command", required=True)
    m_send = msg_sub.add_parser("send")
    m_send.add_argument("text")
    m_send.add_argument("--to", required=True)
    m_send.add_argument("--from", dest="sender", required=True)
    m_send.add_argument("--subject")
    m_send.add_argument("--kind", default="note", choices=inbox.KINDS)
    m_send.add_argument("--ref", action="append", help="repeatable: a brief or decision id")
    m_send.add_argument("--ring", action="store_true", help="also wake the recipient's host")
    m_inbox = msg_sub.add_parser("inbox")
    m_inbox.add_argument("--seat", required=True)
    m_inbox.add_argument("--all", action="store_true", help="include messages already read")
    m_inbox.add_argument("--json", action="store_true")
    m_log = msg_sub.add_parser("log", help="everything a seat sent and received")
    m_log.add_argument("--seat", required=True)
    m_log.add_argument("--json", action="store_true")
    p_msg.set_defaults(func=cmd_msg)

    p_preset = subparsers.add_parser("preset", help="show the shipped setup presets")
    p_preset.add_argument("name", nargs="?", choices=presets.AVAILABLE)
    # READABLE, not FILES: the blueprint discipline is not installed by default,
    # so the only way to judge it before adopting it is to read it here.
    p_preset.add_argument("--file", default="instructions.md", choices=presets.READABLE)
    p_preset.set_defaults(func=cmd_preset)

    p_migrate = subparsers.add_parser(
        "migrate", help="import an existing Markdown ledger and registry (dry run by default)"
    )
    p_migrate.add_argument("--markdown", action="append", help="repeatable: a Markdown ledger")
    p_migrate.add_argument("--registry", help="a registry JSON file to turn into config blocks")
    p_migrate.add_argument(
        "--seat",
        help="attribute every entry to this seat; without it, a heading that is exactly "
        "a seat name owns the entries under it",
    )
    p_migrate.add_argument("--write", action="store_true", help="actually append the entries")
    p_migrate.add_argument(
        "--append", action="store_true", help="allow writing into a ledger that already has entries"
    )
    p_migrate.add_argument(
        "--fallback-date",
        help="timestamp for entries with no discoverable date (default: the import time)",
    )
    p_migrate.add_argument("--sample", type=int, default=5, help="entries to show in a dry run")
    p_migrate.set_defaults(func=cmd_migrate)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (
        ConfigError,
        LedgerError,
        AssignmentError,
        BlueprintError,
        migrate_mod.MigrateError,
        initialise.InitError,
        presets.PresetError,
    ) as exc:
        print(f"seatkit: {exc}", file=sys.stderr)
        return 1
    except FileNotFoundError as exc:
        print(f"seatkit: {exc}", file=sys.stderr)
        return 1
    except decisions_mod.DecisionError as exc:
        print(f"seatkit: {exc}", file=sys.stderr)
        return 1
    except KeyError as exc:
        print(f"seatkit: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
