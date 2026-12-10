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
