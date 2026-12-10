from __future__ import annotations

from pathlib import Path

from seatkit import hosts, load
from seatkit.hosts import Capabilities


def _with_host(project, block: str):
    path = project.path
    path.write_text(path.read_text(encoding="utf-8") + block, encoding="utf-8")
    return load(path)


def test_local_host_cannot_be_woken_and_returns_a_pull_command(project):
    adapter = hosts.adapter(project, "local")
    assert adapter.capabilities() == Capabilities(can_inject=False, can_wake=False)
    result = adapter.ring("alpha", "please look")
    assert result.delivered is False
    assert result.pull_command


def test_host_without_smoke_command_fails_doctor_style_check(project):
    config = _with_host(project, '\n[hosts.ghost]\nkind = "command"\ncan_wake = true\n')
    result = hosts.adapter(config, "ghost").smoke()
    assert result.ok is False
    assert "smoke" in result.detail


def test_smoke_runs_a_real_command(project):
    config = _with_host(
        project, '\n[hosts.shell]\nkind = "command"\nsmoke = "true"\ncan_wake = false\n'
    )
    assert hosts.adapter(config, "shell").smoke().ok is True

    config = _with_host(
        config, '\n[hosts.broken]\nkind = "command"\nsmoke = "false"\ncan_wake = false\n'
    )
    broken = hosts.adapter(config, "broken").smoke()
    assert broken.ok is False
    assert "exited 1" in broken.detail


def test_host_that_cannot_wake_degrades_to_pull(project):
    config = _with_host(
        project,
        '\n[hosts.pullonly]\nkind = "command"\ncommand = "true"\nsmoke = "true"\n'
        "can_inject = false\ncan_wake = false\n",
    )
    result = hosts.adapter(config, "pullonly").ring("ref-1", "hello")
    assert result.delivered is False
    assert "cannot be woken" in result.detail


def test_ring_leaves_the_message_in_the_inbox_and_digest_shows_it(project, capsys):
    from seatkit import inbox
    from seatkit.cli import main

    config_arg = ["--config", str(project.path)]
    assert main([*config_arg, "ring", "--seat", "alpha", "--message", "look at run 7"]) == 3
    out = capsys.readouterr().out
    assert "inbox for alpha" in out

    waiting = inbox.pending(project, "alpha")
    assert [r["text"] for r in waiting] == ["look at run 7"]

    # digest shows it but does not consume it: a scheduled run must not eat mail
    assert main([*config_arg, "digest", "--seat", "alpha"]) == 0
    assert "look at run 7" in capsys.readouterr().out
    assert len(inbox.pending(project, "alpha")) == 1

    # the seat acks explicitly once it has read them
    assert main([*config_arg, "digest", "--seat", "alpha", "--ack"]) == 0
    assert "marked read" in capsys.readouterr().out
    assert inbox.pending(project, "alpha") == []


def test_digest_leaves_mail_unread_by_default(project, capsys):
    from seatkit import inbox
    from seatkit.cli import main

    inbox.leave(project, "alpha", "still waiting")
    assert main(["--config", str(project.path), "digest", "--seat", "alpha"]) == 0
    assert "still unread" in capsys.readouterr().out
    assert len(inbox.pending(project, "alpha")) == 1


def test_argv_is_built_from_config_not_hardcoded(project):
    config = _with_host(
        project,
        '\n[hosts.term]\nkind = "command"\ncommand = "hc send"\nsmoke = "hc ls"\n'
        "can_inject = true\ncan_wake = true\n",
    )
    adapter = hosts.adapter(config, "term")
    assert adapter.argv_for("abc123") == ["hc", "send", "abc123"]


def test_message_can_go_on_stdin(project, tmp_path):
    """A CLI that reads the body from stdin must not get it as an argument."""
    sink = tmp_path / "received.txt"
    config = _with_host(
        project,
        f'\n[hosts.piped]\nkind = "command"\ncommand = "tee {sink}"\n'
        'message_via = "stdin"\nsmoke = "true"\ncan_wake = true\n',
    )
    # tee writes stdin to the file; the ref is passed as an argument, so with
    # message_via = "arg" the body would end up in a file named after it.
    result = hosts.adapter(config, "piped").ring(str(tmp_path / "ref-arg"), "body-on-stdin")
    assert result.delivered is True
    assert sink.read_text() == "body-on-stdin"


def test_host_error_is_distinguished_from_cannot_be_woken(project, capsys):
    from seatkit.cli import main

    config = _with_host(
        project,
        '\n[hosts.failing]\nkind = "command"\ncommand = "false"\nsmoke = "true"\n'
        "can_wake = true\n\n[seats.gamma]\nhost = \"failing\"\nref = \"x\"\n",
    )
    # exit 4: the host was asked and refused. The message is still saved.
    assert main(["--config", str(config.path), "ring", "--seat", "gamma", "--message", "hi"]) == 4
    out = capsys.readouterr().out
    assert "reported a problem" in out

    from seatkit import inbox

    assert [r["text"] for r in inbox.pending(config, "gamma")] == ["hi"]

    # exit 3: a host that cannot be woken at all, which is normal operation.
    assert main(["--config", str(project.path), "ring", "--seat", "alpha", "--message", "hi"]) == 3
    assert "reported a problem" not in capsys.readouterr().out


def test_can_wake_without_a_command_is_a_config_problem(project):
    from seatkit.config import validate

    config = _with_host(project, '\n[hosts.halfdone]\nkind = "command"\ncan_wake = true\n')
    assert any("has nothing to call" in p or "no command" in p for p in validate(config))
