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
