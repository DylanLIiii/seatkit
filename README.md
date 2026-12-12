# seatkit

A small CLI that holds the coordination state for a project run by several
agent **seats** — one coordinator plus a few area owners, each running in its
own session on its own host.

The point is that coordination rules only survive if a command enforces them.
Written-down process drifts: the prose says "keep the ledger coarse" and a
year later the ledger is megabytes of running commentary; the prose says "no
scripts" and the project has a dozen; the prose assumes every host can be woken
from outside, and half of them cannot. seatkit takes the parts that must hold
and makes them the only way to write.

> **Status: alpha.** All sixteen commands are implemented and tested: config,
> ledger, registry, decision queue, host adapters, presets, `doctor`, the
> assignment loop (`brief` → `report` → `accept`), `msg`, `migrate` and
> `blueprint`. 268 tests cover them. Alpha still means the config schema may
> change before 1.0.

## Install

Python 3.11 or newer, no dependencies.

```sh
uv tool install git+https://github.com/DylanLIiii/seatkit
# or, inside a project
uv pip install git+https://github.com/DylanLIiii/seatkit
```

## Quick start

```sh
# 1. choose a working style and a store outside the repo
seatkit init --preset research --store ~/.local/share/seatkit/myproject

# 2. fill in .seatkit/charter.md, then declare seats in .seatkit/seatkit.toml
#    [seats.train]
#    host = "local"
#    scope = ["training", "data"]

# 3. check the setup
seatkit doctor

# 4. work
seatkit log "baseline reproduced at 41.2" --kind exp --seat train
seatkit decide ask "Drop the v1 protocol?" --owner alice --default no
seatkit render --seat train          # Markdown view, safe to delete
seatkit ring --seat train --message "look at run 7"
seatkit digest --seat train          # inbox + open decisions + recent entries
seatkit digest --seat train --ack    # ...and mark the inbox read

# 5. hand work out, and take it back
seatkit brief new "Tune the sampler" --seat train \
    --check "tests=pytest -q" --check "lint=ruff check" --due 2026-12-12
#   prints the seat's copy: required fields, the checks, the exact report command
seatkit report 7f1a2b --field hypothesis=… --field setup=…   # refused if one is missing
seatkit accept 7f1a2b              # runs the brief's own checks; exit 1 = rejected

# 6. talk to another seat, on the record
seatkit msg send "the loader is mine until Friday" --to eval --from train \
    --subject loader --kind handoff --ref 7f1a2b
seatkit msg log --seat train       # everything this seat sent and received

# 7. adopting seatkit on a project that already has a Markdown ledger
seatkit migrate --markdown ledger.md --registry registry.json --seat train
#   dry run: counts lines, shows entries, prints [seats.*] blocks to paste
seatkit migrate --markdown ledger.md --seat train --write
#   re-runnable: entries already imported from the same source are left alone
```

## The nine ideas

**Seats, not sessions.** A seat is a declared role with a scope, a host and a
reference the host can address. Declarations live in `.seatkit/seatkit.toml`,
which a human owns; the mutable part (last seen, current brief) lives in the
store. One source of truth each.

**The store is outside the repo.** Ledgers, reports and decisions go to a path
given once in `[project].store`. Absolute paths appear there and nowhere else,
so moving a machine or a filesystem is a one-line change rather than a
code-wide search.

**The ledger is append-only, through the CLI.** Entries are JSONL, written by
`seatkit log`. Markdown is a *rendered view* (`seatkit render`) that can be
deleted and rebuilt. Each seat's ledger has a size budget; crossing it archives
the oldest entries and leaves an index entry behind pointing at the archive
file, so history is never silently lost and the live file stays readable.

**A question with no answer is escalated, never executed.** `seatkit decide
ask` queues a question with an owner, a default and a deadline. When the
deadline passes, `doctor` reports it and nothing else happens. Auto-executing
the default (`on_timeout = "execute_default"`) is **reserved and not
implemented**: `doctor` rejects the value rather than accept a setting that
looks automatic while nothing acts on it.

**The bar is set before the work, by the same command that hands it out.**
`seatkit brief new` records the fields the report must contain and the shell
commands that will decide acceptance, and prints the seat's copy of both.
`seatkit report` refuses a delivery that is missing a required field, and
writes it to the path the brief declared — not one the seat picks — rotating
any previous attempt to `<name>.v1.md` so a rejection does not erase its
evidence. `seatkit accept` runs the brief's own checks and exits 1 if any
fails. Accepting anyway needs `--force --reason`, and the override is recorded
with the failure it overrode. The brief snapshots its required fields and
checks, so editing the config afterwards cannot move the bar for work already
handed out.

**A message between seats is stored at both ends.** `seatkit msg send` writes
one envelope — same id, a subject, a kind and optional refs to a brief or
decision — into the recipient's inbox and the sender's `sent.jsonl`, so
"I told you on Tuesday" is checkable from either side after the sessions are
gone. `--ring` additionally wakes the recipient's host; the envelope is stored
either way. Ordering across the two files comes from a store-wide counter,
because a one-second timestamp cannot order two messages sent in the same
second.

**An import accounts for every line.** `seatkit migrate` reads a hand-kept
Markdown ledger — dates in headings, times and kinds in line prefixes,
indented detail under a bullet — and reports how many source lines became how
many entries, with the remainder attached to the entry above. Lines whose date
cannot be found are imported and flagged `ts_estimated` rather than dropped,
every entry keeps a `file:line` pointer home, and a dry run is the default.
The registry side *prints* `[seats.*]` blocks for you to paste: it never edits
your config, because that file is your declaration.

**Hosts declare what they can do.** Some hosts accept injected content and can
be woken from outside; some can only be read when the seat itself asks.
`seatkit ring` delivers on the first kind and, on the second, writes the
message into the seat's inbox, prints the command the seat should run
(`seatkit digest`) and exits 3 — "left, not delivered", distinct from an error. seatkit hardcodes no
third-party command surface: `command`, `message_via` and `smoke` come from
config, and `doctor` runs the smoke check so a host CLI that changed under you
surfaces as a failure instead of silence. Verified recipes for agent terminals
and for a chat platform are in [docs/hosts.md](docs/hosts.md).

**A stream is not a current-state face.** The ledger and the decision record
only ever grow, so answering "what is true now, and what is waiting on me"
means replaying them. A *blueprint* is the other shape: one document per area,
at a fixed path, overwritten in place, which is what a human reads instead.
seatkit checks the parts a machine can check — the declared files exist with no
dated or `-v2` copies beside them, each has an owning seat, every causal
citation resolves to a real path once the project declares where its evidence
lives — and records a content hash plus the last
trigger, so a document edited for none of the three allowed reasons shows up
in `doctor` instead of being a matter of trust. Blueprints are **off until a project asks for them**: `seatkit init` writes no
`[blueprints]` section and no discipline, so a project that keeps no
current-state documents sees no blueprint output and no rules for them. Run
`seatkit blueprint init` once the main setup is done and it writes the
section, creates the directory and index, and appends the discipline to your
charter and instructions; read it first with
`seatkit preset <name> --file blueprint-instructions.md`. How a state mark is
recognised is declared in config, never guessed: counting the words undercounted a real
page by more than half, so with a structural anchor the rows are counted and
the number is authoritative, and without one every surface that prints it says
it is indicative. The anchor usually sits on the index page that aggregates
every area, so that is where the roll-up is counted; the per-document figures
are a breakdown and say so.

And one non-feature: **seatkit never leaves a resident process behind.**
Anything periodic is an idempotent command (`doctor`, `digest`) that the
machine's own scheduler calls. A coordinator process that quietly dies takes
the coordination with it.

## Commands

| Command | Status | What it does |
| --- | --- | --- |
| `init` | ✅ | write config, charter, instructions and the store skeleton |
| `doctor` | ✅ | every health check, read-only, `--json` for other tools |
| `seat` | ✅ | `list` / `show` / `set` / `rm` the registry |
| `log` | ✅ | append a ledger entry; enforces the budget |
| `render` | ✅ | write the Markdown view of a ledger |
| `archive` | ✅ | move older entries out, leaving an index entry |
| `decide` | ✅ | `ask` / `resolve` / `list` the decision queue |
| `ring` | ✅ | wake a seat, or leave it a pull command |
| `digest` | ✅ | a seat's inbox, open decisions, blueprints waiting on a call, recent entries (`--ack` to mark read) |
| `blueprint` | ✅ | `init` turns the feature on for a project; `list` / `touch` the current-state documents and what they are waiting on |
| `preset` | ✅ | show the shipped setup presets |
| `brief` | ✅ | `new` / `list` / `show` / `cancel`; mandatory report path and checks |
| `report` | ✅ | seat deliverable, refused if a required field is missing |
| `accept` | ✅ | run the brief's declared checks, record pass/reject |
| `msg` | ✅ | `send` / `inbox` / `log`; one envelope, stored at both ends |
| `migrate` | ✅ | import a Markdown ledger and registry; dry run by default |

## Presets

A preset is the project's working style, in three files: a charter template,
instructions for how coordination thinks, and the config defaults that enforce
them (what a report must contain, what reaches the decision record).

- **`research`** — for projects whose main risk is not knowing yet whether
  something works. Reports need a hypothesis, setup, baseline, result and
  decision; method choices reach the decision record.
- **`engineering`** — for delivery projects whose main risk is that something
  must keep working for other people. Reports need scope, change,
  verification, risk and rollback.

```sh
seatkit preset                                   # list them
seatkit preset research                          # read the instructions
seatkit preset engineering --file defaults.toml  # read the config defaults
```

The shipped presets are English templates; a project is expected to edit its
own copy in `.seatkit/`, in any language.

## Development

```sh
uv venv && uv pip install -e ".[dev]"
python -m pytest
```

The test worth reading first is
`test_concurrent_append_is_not_lost_by_an_archive`: it starts a second process
appending while the first archives, and it fails if the lock does not cover the
whole read-modify-write.

See [docs/design.md](docs/design.md) for why each piece is shaped the way it is,
and [docs/presets.md](docs/presets.md) for how to write your own preset.

MIT licensed.
