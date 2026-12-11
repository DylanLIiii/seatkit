# Presets

A preset is the working style a project's coordination follows. It is three
files and nothing else:

```
src/seatkit/presets/<name>/
  charter.md                   # the template a project fills in
  instructions.md              # how the coordinator and the seats are expected to think
  defaults.toml                # the config defaults that enforce it
  blueprint-charter.md         # appended to the two above, but only on opt-in
  blueprint-instructions.md    #   (`seatkit blueprint init`)
```

`seatkit init --preset <name>` writes the config from `defaults.toml` and
copies `charter.md` and `instructions.md` into the project's `.seatkit/`. From
that moment the project owns its copies; editing them is expected, and the
preset is not consulted again at runtime except by `seatkit preset`, which
prints the shipped originals.

The two `blueprint-*.md` fragments are **not** installed by `init`. Blueprints
are opt-in and chosen after the main setup, so a project that keeps no
current-state documents should not find a discipline for them in its own
charter. `seatkit blueprint init` appends them at the moment the project opts
in. Read either without adopting it:

```
seatkit preset research --file blueprint-instructions.md
```

One consequence worth knowing when you upgrade: because `seatkit preset` prints
the *shipped* originals rather than your copies, its output changes when seatkit
changes, even though your own `.seatkit/` files are never rewritten.

## The two shipped presets

|  | `research` | `engineering` |
| --- | --- | --- |
| Main risk | we do not know yet whether this works | it must keep working for other people |
| Report must contain | hypothesis, setup, baseline, result, decision | scope, change, verification, risk, rollback |
| Decision record covers | cross-seat schedule, external contract, milestone | cross-seat schedule, external contract |
| Acceptance asks | is the implementation correct, *and* does the result support the claim | does it work where it will be used, and can it be rolled back |
| Engineering depth | matched to the stage; disposable implementations are fine while exploring | part of acceptance from the start |

Both set `on_timeout = "escalate"` and `monitor.mode = "host-pull"`. Those are
not stylistic choices.

`engineering` is newer than `research` and has had less real use. Read it
before relying on it.

## Writing your own

Copy a directory, change the three files, and add the name to `AVAILABLE` in
`src/seatkit/presets/__init__.py`. Two rules keep a preset useful:

1. **Every instruction should change a decision.** If a line does not change
   what someone does, it is decoration, and decoration is what made the
   previous process drift.
2. **Put anything enforceable in `defaults.toml`, not in prose.** Required
   report fields, what reaches the decision record, budgets. Prose is for
   judgement, which cannot be checked by a command.

A preset is not the place for project facts — goals, seats, baselines,
guardrails. Those go in the project's charter, which the preset only provides a
template for.
