# <project> charter

> Fill this in before the first brief. Keep it short enough that every seat
> actually reads it; detail belongs in the ledger, not here.

## Goal

What the project is trying to establish or deliver, in two or three sentences.

## Key uncertainties

The unknowns that currently decide the milestone, most important first. Each
one names the evidence that would resolve it.

1.
2.

## Milestones

| Milestone | What makes it done (evidence, not activity) | Target |
| --- | --- | --- |
|  |  |  |

## Seats and scope

Who coordinates, who holds which area, and what each seat decides alone.
Seats are declared in `.seatkit/seatkit.toml`; this section says what they own.

| Seat | Scope | Decides alone | Escalates |
| --- | --- | --- | --- |
|  |  |  |  |

## Evidence and acceptance

The baseline, the evaluation subset and the metric definitions this project
compares against, and what a report must show before work is accepted.

## Guardrails

Shared resources, time windows to avoid, anything that must not be touched
without an owner's sign-off, and where the escalation path goes.

## Blueprints

The documents that state what is true now, one per area, each with an owning
seat. Declare them in `[blueprints]` so `doctor` holds them to the disciplines
in `.seatkit/instructions.md`; the index is the one page to read first.

| Blueprint | Owning seat | What it answers |
| --- | --- | --- |
| `<name>.md` | `<seat>` | `<the question a reader brings to it>` |

Index: `<path>` — the roll-up of everything waiting on a decision.
