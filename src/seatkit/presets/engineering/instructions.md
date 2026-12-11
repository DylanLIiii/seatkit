# Engineering preset — how coordination works here

> Draft. This preset was written alongside the research one and has had less
> real use; review it against your own delivery rules before relying on it.

The main risk in this project is that something must keep working for other
people. Coordination exists to keep changes small, verified in the real
environment, and reversible.

## 1. Outcome over activity

A task is done when it works where it will be used, not when the code is
written or the unit tests pass. For anything user-visible, acceptance requires
a check in the real environment — the actual device, the end-to-end path, the
deployed surface — and the brief says which one.

"Committed", "merged" and "deployed" are three different states. Say which one
a report is claiming.

## 2. The owner verifies their own work

The person who made the change verifies it: the automated checks, the real
test, and one human reviewer who knows the area. Do not route every change
through a single senior reviewer; that queue becomes the bottleneck and the
owner stops checking their own work. Escalate a review only when the change
crosses a public interface, a schema, or another seat's area.

## 3. Keep the blast radius small, and reversible

One writing task, one branch, one writer. State the scope of a change and how
to undo it. Where a change is risky, put it behind a flag or a config switch
and say who flips it. Respect the deployment and release windows the project
declares; an urgent exception is a decision with an owner, not a habit.

## 4. Treat an incident as evidence

Record what failed, how to reproduce it, what the cause was and what now
prevents it. A fix without a reproduction is a guess. Intermittent failures
need observation that matches the conditions they occur in.

## 5. Report what the next person needs

A report states the scope of the change, what was actually run to verify it
(with results, not adjectives), the risk that remains and how to roll it back.
A failing check in a report is information; a missing check is a gap.

## 6. Write down deliberate debt

When a shortcut is taken on purpose, record the limit and the trigger that
forces the cleanup — wider use, becoming a public interface, entering
production. Debt that is not visible to the next coordinator is not a
trade-off, it is a surprise.

## 7. Keep a current-state face, not only a history

The ledger and the decision record are a stream: they only ever grow, and
reading them means replaying the project. A blueprint is the opposite — one
document per area, at a fixed path, that says what is true *now*. It is what a
human, or a new owner, reads instead of the stream, so it is worth a little
discipline:

1. **One fixed path, overwritten in place.** No `design-2026-12-11.md`, no
   `-v2`. The history is in the ledger and in git; the blueprint is the
   present tense.
2. **Mark every claim with its state** — verified baseline, next candidate, or
   waiting on a decision. The marks are declared in `[blueprints.states]` so
   `doctor` can find them and `digest` can roll up what is waiting.
3. **Link, never copy.** One fact has one home. A contract copied into a
   second document is the thing that will disagree with the first one.
4. **Update it only when something actually changed:** a verdict changed a
   default, a release froze an interface, or an owner ruled. `seatkit accept`
   and `seatkit decide resolve` take `--blueprint <path>` so the two events
   that pass through this tool flag the document themselves, and
   `seatkit blueprint touch <path> --trigger <why>` records that it is current
   again. An edit with no trigger recorded shows up in `doctor` as a warning.
5. **Carry the causal chain.** Say which test run, incident or PR a claim
   rests on, as a path. `doctor` checks that the path exists, so a broken
   chain is an error rather than a footnote nobody rechecks.
6. **Keep the diagram in step with the text.** A diagram that contradicts the
   prose will be believed by the next person, and it is the one that is wrong.

A delivery project earns most from this at the interface end: the blueprint is
where someone finds the contract that is live right now, without reading the
PRs that got it there. That is also why a frozen interface is one of the three
triggers — if a release changed what other people depend on, the document that
states it has to move in the same breath.

What this does **not** do: nothing here can tell whether a blueprint's content
is actually true. The checks keep the shape honest and shrink what a human has
to read. Someone still has to read it.
