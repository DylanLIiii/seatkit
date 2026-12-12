## 7. Keep a current-state face, not only a history

The ledger and the decision record are a stream: they only ever grow, and
reading them means replaying the project. A blueprint is the opposite — one
document per area, at a fixed path, that says what is true *now*. It is what a
human reads instead of the stream, so it is worth a little discipline:

1. **One fixed path, overwritten in place.** No `plan-2026-12-11.md`, no
   `-v2`. The history is in the ledger; the blueprint is the present tense.
2. **Mark every claim with its state** — verified baseline, next candidate, or
   waiting on a decision. The marks are declared in `[blueprints.states]` so
   `doctor` can find them and `digest` can roll up what is waiting.
3. **Link, never copy.** One fact has one home. A copied number goes stale
   silently; a link cannot.
4. **Update it only when something actually changed:** a verdict changed a
   default, a release froze an interface, or an owner ruled. `seatkit accept`
   and `seatkit decide resolve` take `--blueprint <path>` so the two events
   that pass through this tool flag the document themselves, and
   `seatkit blueprint touch <path> --trigger <why>` records that it is current
   again. An edit with no trigger recorded shows up in `doctor` as a warning.
5. **Carry the causal chain.** Say which experiment or source a claim rests
   on, as a path. Once `[blueprints.evidence]` says where evidence lives,
   `doctor` checks that each cited path exists, so a broken chain is an error
   rather than a footnote nobody rechecks. Until it does, nothing checks.
6. **Keep the diagram in step with the text.** A diagram that contradicts the
   prose is worse than no diagram.

A research project earns most from this at the pending end: the open questions
scattered across a dozen experiment logs become one list someone can answer in
a sitting. Keep that index to the questions and their options, not the
narrative — the narrative is what the ledger is for.

What this does **not** do: nothing here can tell whether a blueprint's content
is actually true. The checks keep the shape honest and shrink what a human has
to read. Someone still has to read it.
