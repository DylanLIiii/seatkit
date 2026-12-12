# Design notes

Why each piece is shaped the way it is. The short version: this tool exists
because a coordination process that was written down only as prose drifted from
what the project actually ran, and the parts that held were exactly the parts a
command or a hook enforced.

## The failure modes this is a response to

Written coordination process drifts from what a project actually runs. These are
the failure modes this tool is shaped against. None of them needs a villain —
each is what happens when a rule has no enforcement point.

- **Size rules do not hold.** "Keep the ledger coarse, do not write a running
  commentary" is unenforceable prose. An agent appending on every step turns a
  ledger into megabytes, and restatements of a goal bury the few real
  decisions.
- **Two sources of truth appear.** When the seat roster exists both as a
  constant in code and as a config file, whichever one a given script reads
  becomes the real one, and they diverge silently.
- **Hardcoded absolute paths break together.** One storage path written in
  several files means a filesystem move breaks all of them at once.
- **A resident coordinator is a single point of silence.** A long-running
  process driven by a session-local scheduler stops when the session or the
  machine goes away, and nothing reports that coordination has ceased.
- **Hooks behave differently per host.** One agent runtime may accept injected
  content while another only lets a tool call be approved or refused. Any
  mechanism built on injection does nothing at all on the second kind, without
  erroring.

Every design decision below is one of those, inverted.

## Decisions

### The ledger is JSONL and the CLI is the only writer

An entry is a record with a timestamp, a kind, a seat and text. Markdown is
produced by `render` and carries a generated-file banner. If agents can edit
the Markdown, then the Markdown is the state, and nothing can enforce a budget
or a schema on it.

The budget is per seat and global, in kilobytes, with `on_over_budget =
"archive"` by default. Archiving moves the oldest entries into
`ledger/archive/<seat>-<n>.jsonl` and leaves one index entry in the live file
naming the archive and the time range it covers. Nothing is deleted, the live
file stays small, and a reader can see that there is more.

`warn` exists for projects that would rather be told than have files move. It
is a worse default: a warning that nobody reads is how the original ledger
reached megabytes.

### The store is external and declared once

`[project].store` is the only absolute path in the system. The repo holds
`.seatkit/seatkit.toml` and a charter; everything mutable — ledgers, reports,
decisions, seat state — lives in the store. This keeps generated state out of
pull requests and makes a filesystem migration a one-line edit.

### Config declares, store records

A seat's identity (host, ref, scope, model) is a declaration a human owns, so
it belongs in the config file under version control. A seat's state (last seen,
current brief) is recorded by the tool, so it belongs in the store.

`seat set` therefore prints the TOML block to add rather than writing the
config itself. Two writers to one file is how the roster split into two shapes
last time.

### Decisions escalate by default

`decide ask` takes an owner, options, a default and a deadline. At the deadline,
with `on_timeout = "escalate"` (the default), `doctor` reports it as a problem
and nothing happens on its own.

The alternative — executing the default when the deadline passes — is
genuinely useful for an unattended queue. It is **reserved and not implemented**
in 0.1.0: `on_timeout = "execute_default"` is rejected by `doctor` rather than
accepted, because a setting that looks automatic while nothing acts on it is
worse than no setting. Acting for someone because they were slow to answer is
also a governance choice an owner has to make deliberately, not a default a
tool ships.

### Hosts declare capabilities; nothing is assumed

A host adapter answers two questions: can content be injected, and can the seat
be woken from outside. `ring` has both shapes:

- woken host → deliver, exit 0;
- pull-only host → write the message into the seat's inbox, print the command
  the seat should run, exit 3.

`digest` shows the inbox but does not consume it. Marking mail read needs
`--ack`, because `digest` is meant to be called by a scheduler, and a scheduled
run whose output nobody reads must not silently eat a seat's messages.

Exit 3 is distinct so a caller can tell "not delivered, by design" from a
failure. A pull-only host is not a degraded host; it is the common case, and
treating it as the fallback shape is what keeps the tool honest on hosts that
cannot be pushed to.

`command`, `message_via` and `smoke` are config, not code. Third-party CLIs
change; `doctor` runs the smoke command so that shows up as a failing check.
Some CLIs take a message body only on stdin, which is what `message_via`
exists for. Verified recipes: [hosts.md](hosts.md).

### The bar is set before the work

An assignment is a record, not a conversation. `brief new` writes the required
report fields and the acceptance commands into the brief itself, and
`accept` runs those commands rather than asking whoever is reviewing to
remember what was agreed. Three consequences are deliberate:

* **The brief snapshots the bar.** `required` and `checks` are copied into the
  record at creation. Editing `[report].required` afterwards changes the next
  brief, never one already handed out. Without this, a config edit silently
  re-judges work in flight.
* **Acceptance checks are shell commands, executed.** They run in the project
  root, with a per-brief timeout, and their output is captured and truncated
  into the acceptance record. A brief is therefore as trusted as the config it
  came from; this is the same trust model as a host's `command` and `smoke`.
* **A forced acceptance records what it overrode.** `--force` demands
  `--reason`, and the failing check stays in the acceptance log with its exit
  code. An override that erases its own cause is worse than no record.

The report lands at the path the brief declared, which is what makes "where is
the report for X" answerable a year later. A re-delivery after a rejection
rotates the previous file to `<name>.v1.md` rather than overwriting it: the
rejected attempt is evidence about the loop, not litter.

### Two writes, and the state a crash leaves

A status change is one write (the brief) and the thing that justifies it is
another (the report file, or the acceptance record). Nothing makes the pair
atomic. The status flip happens inside the locked read-modify-write with a
state check, so two seats cannot both win a transition — and the order is
chosen so that an interruption leaves a state `doctor` can name:

| Interrupted after | State on disk | `doctor` says |
| --- | --- | --- |
| writing the report | brief still `open`, report on disk | unregistered delivery |
| flipping to `reported` | `reported`, report missing | stranded brief |
| writing the acceptance | decided status, no acceptance record | decision without evidence |

The alternative — flipping status first — would leave a brief claiming a report
that was never written, which looks exactly like a healthy brief.

### An envelope, not a chat

`msg` exists because host-native chat disappears with the session, and because
"who was told what" is a coordination fact, not a transcript. One envelope is
written to the recipient's inbox and to the sender's `sent.jsonl` with a single
id; `read` belongs to the recipient and is not copied. A seat's audit view
merges both files, ordered by a store-wide counter — timestamps have
one-second resolution, which cannot order two messages sent in the same second,
and the counter costs one locked increment per message at a volume measured in
messages per hour.

seatkit does not try to be the chat. `--ring` hands the notification to the
host that already wakes people; the envelope is the record that outlives it.

### No resident process

`doctor` and `digest` are idempotent commands that print and exit. Whatever
runs them on a schedule is the machine's own scheduler, owned by whoever owns
the machine. seatkit installs no cron entry, no daemon, no watcher. The failure
mode of a scheduler the operator already watches is visible; the failure mode
of a tool's own background process is silence.

### Sixteen top-level commands, and a visible edge

Command count is a budget: sixteen, all implemented. `blueprint` is the only
one added since milestone 3, and the pending roll-up it needed went into
`digest` rather than becoming a command of its own, which is what a budget is
for. Enabling the feature went the same way: `blueprint init` is a subcommand,
not a seventeenth command. While
one was not, it stayed declared, documented as ⏳, and exited 2 with a message
naming what was missing — rather than being absent (so a script "works" by
doing nothing) or stubbed to return success. The convention stays for the next
thing that lands half-built; a test asserts the ⏳ list is empty so the README
cannot quietly lie about it.

### An import that cannot quietly drop a line

`migrate` reads files with no schema: a Markdown ledger keeps dates in
headings, times and kinds in line prefixes, and detail indented under a
bullet. Rather than pretend to understand such a file, the command accounts
for it — every content line becomes an entry or is attached to the one above,
and the run prints `N lines → M entries + K attached` with an explicit verdict.
A line whose date cannot be found is imported with the import time and flagged
`ts_estimated`; dropping it would be the one unrecoverable outcome. Each entry
keeps a `file:line` ref, so an import can be audited against its source.

Two deliberate refusals: a dry run is the default, because an import that half
happened is worse than one that did not, and writing into a ledger that
already has entries needs `--append`. And the registry importer *prints*
`[seats.*]` blocks instead of editing `seatkit.toml` — the config is the
human's declaration, and a tool that rewrites it turns a review into a
surprise.

### A stream and a current-state face are different objects

The ledger and the decision record are a stream: append-only, they grow, and
reading them means replaying the project. That shape is why they need a budget
and an archive. It is the wrong shape for the question a human actually
arrives with — *what is true now, and what is waiting on me* — because
answering it from a stream means reading all of it and hoping nothing later
contradicts what you just read.

So a blueprint is a separate object with the opposite properties: a fixed
path, overwritten in place, bounded by construction.

It is also **opt-in, and opted into after the main setup** (the project
owner's decision). A project configures coordination first and then
chooses whether it keeps current-state documents, so the default charter
and instructions say nothing about blueprints at all:
a discipline for documents you have not chosen to keep is noise in your own
charter. `seatkit blueprint init` writes the section, creates the directory
and the index, and appends the discipline — one step, so the rules and the
thing they govern arrive together. An earlier revision shipped the section as
a commented-out template instead; that template had to stay parseable and in
step with the checks, and it failed both at least once, so generating it from
code that validates its own output through the real parser replaced it.
A re-run holds a layout that is already declared to the same checks as a new
one, because a re-run writes to it just the same: nothing is created outside
the project or written through a link out of the blueprint directory, and a
file standing where a directory has to go is refused before anything is
written. The directory and index are written before the config section, so a
run that fails part-way has declared nothing and a corrected re-run is still
honoured; each file is replaced by rename, so an interruption leaves the old
one. A run that could not finish — the charter it should append to is
missing, say — exits 1 instead of reporting the project as set up. `render` does not cover
this; its output is a view of the stream. The tool checks the three
disciplines a machine can check — the declared files exist with no dated or
versioned copies beside them, each has an owning seat, and every causal
citation resolves — and `state/blueprints.json` makes a fourth checkable by
recording a content hash and the last trigger, so an edit made for none of the
three allowed reasons is visible rather than a matter of trust.

Two choices inside that are worth stating, because both were mistakes first:

**How a mark is recognised is declared, never guessed.** Counting the words in
the text was tried against a real index page and undercounted by more than
half: the phrase appears in the heading and the legend, but a table does not
repeat it once per row, so a page with 17 pending items contained the phrase
8 times. A number that is wrong by half is worse than no number, because it
looks like a measurement.

The same mistake has a second floor, worth recording because it was made
twice: counting those occurrences with `grep -c` gives 7, not 8, because
`grep -c` reports matching *lines*. So three plausible ways of asking "how
many are pending" gave 7, 8 and 17 on one unchanged page, and only the one
that counts the rows is right. With a structural anchor (`selector_pending`) the rows themselves
are counted and the figure is authoritative; without one the regex is a
fallback and every surface that prints the number says it is indicative.

**An unsupported selector is a config error, not a fallback.** A typo that
quietly returned zero would read as "nothing is pending", which is the exact
failure this feature exists to prevent. Only a *valid* selector that matches
nothing falls back to the regex, and it says so when it does.

**The roll-up comes from the index, not from adding up the documents.** This
was wrong first, and the mistake is worth keeping written down because the
unit tests all passed while it was wrong. The anchor lives on the index page,
which aggregates every area; the per-area documents carry only prose marks. So
applying the selector to each declared document finds nothing, falls back to
the regex on all of them, and never counts the index at all — on a real
six-document set that reported 12 where the index's table had 17 rows. A
feature whose whole claim is "a number you can trust" therefore did not engage
in the layout it was designed for, and a test against a single copied page
could not see it. The index is asked first; the per-document figures remain as
a breakdown, each labelled a prose match, so six rows adding to 12 under a
total of 17 is self-explaining rather than alarming.

The honest limit: none of this can tell whether a blueprint's content is true.
It keeps the shape honest and shrinks what a human has to read. Someone still
has to read it.

## What is deliberately out of scope

- **Worker or account pools.** Load-balancing short-lived workers across
  accounts, with trust files, is the most project-specific machinery in the
  system that inspired this, and the hardest to generalise. Later, as an
  optional plugin, if at all.
- **A scheduler.** See above.
- **A review or PR gate.** Projects already have CI for this.
- **Cost accounting and dashboards.** Read the JSONL.

### Concurrency, honestly

Appends and rewrites take an advisory `flock` on a sidecar lock file, so an
`archive` that rewrites a ledger cannot drop a concurrent append from another
seat. That covers seats on one machine, which is what seatkit is for. It is not
a distributed lock: two machines writing one store over a network filesystem is
out of scope.

### Sizes are measured in bytes

The ledger budget is bytes on disk, not characters. A ledger written in Chinese,
Japanese or Korean costs about three bytes per character, so counting characters
would leave a file over budget immediately after archiving — and then archive
again on the next append, producing one tiny archive file per entry.

### What the importer was tried on

Synthetic fixtures cover the shapes; the numbers that mattered came from a
real one — about 3 MB of hand-kept Markdown, 7,515 content lines across seven
seat and global ledgers. It produced 4,613 entries with 2,902 lines attached
to the entry above them, every line accounted for in every file, and after
`seatkit archive` the live files were 657 KB of a 1 MB budget with nothing
lost (archived + live = imported + index entries).

What that trial did **not** cover: decision records and decision queues, which
in that project are separate Markdown files. `migrate` has no path into the
decision store, so adopting seatkit on a project with decision history means
re-recording it by hand or leaving it where it is. Worth knowing before
planning a cutover.

Three faults only that run could have found, all now fixed and tested: a
heading that merely *mentioned* another seat's name moved every entry after it
into that seat's ledger; a numbered sub-list under a bullet became thousands
of separate entries instead of detail of the one above; and entry ids came
from Python's per-process-salted `hash()`, so re-running an import duplicated
everything instead of recognising what was already there.

## Testing

`pytest`. The tests that matter most are the ones asserting the invariants
above: archiving loses no entries and leaves an index entry, a CJK ledger is
under budget after archiving and does not re-archive on the next append, `warn`
mode does not move files, `digest` does not consume mail without `--ack`, a seat
on an undeclared host is a `doctor` problem, a host without a smoke command
fails its check, a reserved `on_timeout` is rejected with a reason, and
unimplemented commands exit 2.
