"""Command line interface.

Fifteen top-level commands, deliberately bounded: ten implemented, five
declared. The five that are not implemented in this milestone say so and exit 2
rather than pretending to work.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from . import decisions as decisions_mod
from . import doctor as doctor_mod
from . import hosts, inbox, initialise, ledger, presets, registry
from .config import KNOWN_KINDS, Config, ConfigError, load
from .ledger import LedgerError

NOT_YET = {
    "brief": "assignment briefs with a mandatory report path",
    "report": "seat deliverables checked against the brief's required fields",
    "accept": "acceptance against the brief's declared checks",
    "msg": "enveloped messages between seats",
    "migrate": "one-off import of an existing Markdown ledger",
}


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
            mark = "ok  " if check.ok else "FAIL"
            _out(f"{mark} {check.name}: {check.detail}")
            if check.hint and not check.ok:
                _out(f"     → {check.hint}")
        _out()
        _out("all checks passed" if report.ok else "problems found")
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
        record = decisions_mod.resolve(config, args.id, answer=args.answer, by=args.by)
        _out(f"{record['id']} resolved: {record['answer']}")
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
        _out(f"  - {record['id']} from {record.get('from', '?')} at {record.get('ts')}: {record.get('text')}")
    _out()
    _out(f"open decisions you own ({len(open_for_seat)}):")
    for item in open_for_seat:
        _out(f"  - {item['id']} expires {item.get('expires_at')}: {item['question']}")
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


def cmd_preset(args: argparse.Namespace) -> int:
    if args.name:
        _out(presets.read(args.name, args.file))
        return 0
    for name in presets.AVAILABLE:
        first_line = presets.read(name, "instructions.md").splitlines()[0].lstrip("# ")
        _out(f"{name:<12} {first_line}")
    return 0


def cmd_not_yet(args: argparse.Namespace) -> int:
    what = NOT_YET[args.command]
    _out(f"`seatkit {args.command}` is not implemented in this milestone: {what}.")
    _out("Implemented so far: init, doctor, seat, log, render, archive, decide, ring, digest, preset.")
    return 2


# --- parser -----------------------------------------------------------------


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

    p_preset = subparsers.add_parser("preset", help="show the shipped setup presets")
    p_preset.add_argument("name", nargs="?", choices=presets.AVAILABLE)
    p_preset.add_argument("--file", default="instructions.md", choices=presets.FILES)
    p_preset.set_defaults(func=cmd_preset)

    for name, what in NOT_YET.items():
        stub = subparsers.add_parser(name, help=f"(not in this milestone) {what}")
        stub.add_argument("rest", nargs="*")
        stub.set_defaults(func=cmd_not_yet)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ConfigError, LedgerError, initialise.InitError, presets.PresetError) as exc:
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
