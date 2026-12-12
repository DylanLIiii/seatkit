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
   rests on, as a path. Once `[blueprints.evidence]` says where evidence
   lives, `doctor` checks that each cited path exists, so a broken chain is an
   error rather than a footnote nobody rechecks. Until it does, nothing checks.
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
