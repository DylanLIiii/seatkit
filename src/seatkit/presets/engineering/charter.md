# <project> charter

> Fill this in before the first brief. Keep it short enough that every seat
> actually reads it.

## What this project delivers

The product or service, who depends on it, and what "working" means to them.

## Interfaces and contracts

The public interfaces, schemas and protocols this project owns, and who must be
told before one changes.

## Milestones

| Milestone | What makes it done (verified where, by whom) | Target |
| --- | --- | --- |
|  |  |  |

## Seats and scope

| Seat | Scope | Decides alone | Escalates |
| --- | --- | --- | --- |
|  |  |  |  |

## Verification

The automated checks every change runs, the real-environment check each kind of
change needs, and who the human reviewer is for each area.

## Release and rollback

Release windows, who approves an exception, how a change is rolled back, and
what must never be touched without an owner's sign-off.

## Blueprints

The documents that state what is true now, one per area, each with an owning
seat. Declare them in `[blueprints]` so `doctor` holds them to the disciplines
in `.seatkit/instructions.md`; the index is the one page to read first.

| Blueprint | Owning seat | What it answers |
| --- | --- | --- |
| `<name>.md` | `<seat>` | `<the question a reader brings to it>` |

Index: `<path>` — the roll-up of everything waiting on a decision.
