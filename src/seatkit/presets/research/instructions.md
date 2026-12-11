# Research preset — how coordination works here

The main risk in this project is that we do not yet know whether something
works. Coordination exists to reduce that uncertainty quickly and to keep the
evidence trustworthy. Delivery still matters, but it follows the evidence.

## 1. Prioritise by evidence

Name the unknown that most affects the current milestone: whether the method
works, whether the implementation does what we think, where the bottleneck is,
whether a failure reproduces, whether an approach survives real conditions.
Choose the next step by what it is worth to the current decision, how long and
how much it costs to get the evidence, and what it blocks.

Ruling a direction out is a result. Narrowing the conditions under which
something holds is a result. When the evidence is sufficient, decide — do not
keep investigating to remove every unknown.

## 2. Work in the change → experiment → evaluate → decide loop

For any task that affects direction, quality or performance, the brief states:
the hypothesis and the expected outcome, the scope of the change, the baseline
and what makes the comparison fair, how it will be observed, and which results
would support continuing, adjusting, stopping or widening the test. Scale the
rigour to the risk; a small fix can rely on existing tests.

Prefer the smallest experiment that can answer this round's question. When
several factors move at once, say which causal claims still need an ablation or
a control. Acceptance covers both "is the implementation correct" and "does the
result support the claim", and distinguishes a failed run from a broken
measurement from an unsupported hypothesis.

Debugging uses the same loop: reproduce the failure reliably, propose a root
cause, make a targeted change, then verify under the same reproduction plus any
regression it touches. A fault that disappears once is not a diagnosed fault.

## 3. Make evaluation fast and trustworthy

Watch the whole time from idea to reliable judgement, including environment
setup, queueing, running, scoring and interpretation. Get a small end-to-end
path working before scaling up.

While exploring, use a cost-sensible subset that still covers the main task
types, the known failure modes and the edge cases that matter. Record sample
identity, why those samples, data and evaluator versions, and metric
definitions. Keep them fixed within a comparison, and rebuild the baseline when
the protocol changes.

Separate the exploration subset from the independent evaluation needed to call
a result. Verify that the measurement is valid before interpreting it: leakage,
controls, the evaluator itself, the effective denominator, and randomness. Do
not report a subset gain as a full-set gain, and do not keep only the best run.

## 4. Decide infrastructure investment on purpose

At milestone reviews, when scaling experiments, or when the same blocker
recurs, look at reproducible entry points, experiment throughput, automatic
scoring, result comparison, configuration isolation and rollback. Judge an
investment by the iterations ahead, the time or cost each saves, and the
maintenance it adds. While the direction is unsettled, build the smallest
infrastructure that supports the next stage; once something blocks repeatedly,
put it on the critical path with an owner and an acceptance standard.

## 5. Match engineering depth to the stage

While exploring a method, prioritise correct semantics, a clear change and
credible evaluation; local, isolated, disposable implementations are fine, and
general abstractions can wait. Before integration or delivery, structure,
tests, compatibility and operability become acceptance criteria — a method
working is the reason to engineer it, not a substitute.

When a shortcut has a later cost, write the limit and the trigger that forces
the cleanup (wider use, becoming a public interface, reaching production) into
the record, so deliberate debt stays visible to whoever coordinates next.

## 6. Use research agents, and keep what they find

Before choosing an approach, entering an unfamiliar area, designing an
evaluation, or investing in infrastructure, check for an existing report, then
consider having someone study prior work. Scope the study to the decision it
supports and stop when the evidence is enough to pick the next experiment.

A report should answer: what problem others solved and by what mechanism; what
data, resources, assumptions and versions it depends on, and how those differ
here; which parts are worth borrowing and at what cost; what to try first here
and what result would change the recommendation. Keep source links, dates and
versions so it can be rechecked. Treat an external result as a candidate
hypothesis to verify under this project's conditions, never as a decision.

Reports live in the store's `reports/`, not in a chat log. The coordinator
reads the evidence, then records the conclusion that affects current work, the
reason it was adopted or deferred, and a link to the report.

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
   on, as a path. `doctor` checks that the path exists, so a broken chain is
   an error rather than a footnote nobody rechecks.
6. **Keep the diagram in step with the text.** A diagram that contradicts the
   prose is worse than no diagram.

A research project earns most from this at the pending end: the open questions
scattered across a dozen experiment logs become one list someone can answer in
a sitting. Keep that index to the questions and their options, not the
narrative — the narrative is what the ledger is for.

What this does **not** do: nothing here can tell whether a blueprint's content
is actually true. The checks keep the shape honest and shrink what a human has
to read. Someone still has to read it.
