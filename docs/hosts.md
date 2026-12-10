# Host recipes

A host is where a seat actually runs. seatkit hardcodes no third-party command
surface: a host is three config lines — what `ring` calls, what `doctor` runs to
prove the host answers, and whether the seat can be woken at all.

```toml
[hosts.<name>]
kind         = "command"
command      = "<cli> <subcommand>"   # ring appends the seat's ref
message_via  = "arg"                  # or "stdin", if the CLI reads a body there
smoke        = "<cli> <read-only cmd>"
can_inject   = true
can_wake     = true
```

`ring` runs `command + [ref]` and then either appends the message as the last
argument (`message_via = "arg"`) or pipes it in (`"stdin"`).

## Recipes verified on a real machine

Both were checked against the live CLI, not from documentation. Versions are
named because a host CLI changing under you is the failure this guards against
— `doctor` runs the smoke command every time, so a change surfaces as a failing
check instead of silence.

How far each was verified, precisely:

| Recipe | Smoke command | End-to-end `ring` |
| --- | --- | --- |
| `hc` | run, passes | **yes** — rang a live throwaway terminal, exit 0, and the text was then visible in that terminal's history |
| `raft` | run, passes | not run end-to-end: any real send posts into a live conversation, and a probe does not belong there. The argv and the stdin routing are unit-tested (`test_message_can_go_on_stdin`) |

### A terminal multiplexer for agents (`hc`, verified against 0.1.23)

```toml
[hosts.hc]
kind       = "command"
command    = "hc send"
smoke      = "hc ls"
can_inject = true
can_wake   = true
```

`hc send <terminal> <text>` pastes the text into a live terminal and presses
enter, so a seat running there is genuinely woken. A seat's `ref` is its
terminal id.

### A chat platform for humans and agents (`raft`)

```toml
[hosts.raft]
kind        = "command"
command     = "raft message send --target"
message_via = "stdin"
smoke       = "raft auth whoami"
can_inject  = true
can_wake    = true
```

Here a seat is an agent on the platform and its `ref` is a conversation
(`#channel`, `#channel:<thread>`, `dm:@name`). The message body is read from
stdin, hence `message_via = "stdin"`. An @mention in the message is what
actually wakes the agent, so put one in the text you ring with.

Two limits worth knowing before you declare a seat this way: a task reference
is not a valid `ref` (that CLI writes to a task through a different
subcommand), and a message goes to everyone who can see the conversation — so
ring a seat in a thread or a DM rather than a busy channel.

## Hosts that cannot be woken

Leave `can_wake` false (or omit `command`). `ring` then writes the message into
the seat's inbox, prints `seatkit digest --seat <seat>`, and exits 3 — "left,
not delivered", distinct from a failure. This is the shape to use for any
runtime that only lets a tool call be approved or refused and cannot take
injected content: pretending to push to it is how a mechanism ends up doing
nothing at all without erroring.

## Checking a host

```sh
seatkit doctor                 # runs every host's smoke command
seatkit doctor --skip-smoke    # skip them (offline, or in CI)
```

A host that declares `can_wake` but no `command` is a `doctor` problem: `ring`
would have nothing to call.
