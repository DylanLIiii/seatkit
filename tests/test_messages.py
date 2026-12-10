from __future__ import annotations

from pathlib import Path

import pytest

from seatkit import inbox
from seatkit.cli import main
from seatkit.config import ConfigError
from seatkit.store import outbox_path


def _two_seats(tmp_path: Path) -> str:
    root = tmp_path / "proj"
    root.mkdir()
    main(["init", "--root", str(root), "--store", str(tmp_path / "store")])
    config_path = root / ".seatkit" / "seatkit.toml"
    config_path.write_text(
        config_path.read_text(encoding="utf-8")
        + '\n[seats.alpha]\nhost = "local"\n\n[seats.beta]\nhost = "local"\n',
        encoding="utf-8",
    )
    return str(config_path)


def test_an_envelope_is_stored_at_both_ends_with_one_id(project):
    record = inbox.leave(project, "alpha", "look at run 7", sender="coordinator", subject="run 7")
    assert inbox.pending(project, "alpha")[0]["id"] == record["id"]
    sender_copy = inbox.sent(project, "coordinator")
    assert [r["id"] for r in sender_copy] == [record["id"]]
    # `read` is the recipient's business and is not duplicated.
    assert "read" not in sender_copy[0]


def test_a_sender_that_is_not_a_seat_gets_no_copy(project):
    inbox.leave(project, "alpha", "hello", sender="somebody-else")
    assert inbox.sent(project, "somebody-else") == []
    assert not outbox_path(project, "somebody-else").exists()


def test_marking_read_does_not_touch_the_sender_copy(project):
    inbox.leave(project, "alpha", "hello", sender="coordinator")
    inbox.mark_read(project, "alpha")
    assert inbox.pending(project, "alpha") == []
    assert inbox.sent(project, "coordinator")[0].get("read") is None


def test_the_audit_view_shows_both_directions_in_order(project):
    inbox.leave(project, "alpha", "first", sender="coordinator")
    inbox.leave(project, "coordinator", "reply", sender="alpha")
    rows = inbox.conversation(project, "alpha")
    # Both land in the same second, so the order comes from the store-wide
    # counter, not from the timestamp.
    assert len({r["ts"] for r in rows}) == 1
    assert [r["seq"] for r in rows] == sorted(r["seq"] for r in rows)
    assert [r["direction"] for r in rows] == ["in", "out"]
    assert [r["text"] for r in rows] == ["first", "reply"]


def test_a_message_to_oneself_is_stored_once(project):
    inbox.leave(project, "alpha", "note to self", sender="alpha")
    assert len(inbox.received(project, "alpha")) == 1
    assert inbox.sent(project, "alpha") == []


def test_send_refuses_an_undeclared_seat(tmp_path: Path):
    config = _two_seats(tmp_path)
    with pytest.raises(SystemExit):
        main(["--config", config, "msg", "send"])  # argparse: --to/--from required
    assert main(["--config", config, "msg", "send", "hi", "--to", "nobody", "--from", "alpha"]) == 1


def test_send_inbox_and_log_from_the_command_line(tmp_path: Path, capsys):
    config = _two_seats(tmp_path)
    assert (
        main(
            [
                "--config", config, "msg", "send", "the loader is mine until Friday",
                "--to", "beta", "--from", "alpha", "--subject", "loader", "--kind", "handoff",
                "--ref", "abc123",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "→ beta (from alpha, handoff)" in out

    assert main(["--config", config, "msg", "inbox", "--seat", "beta"]) == 0
    out = capsys.readouterr().out
    assert "loader: the loader is mine until Friday" in out and "•" in out

    assert main(["--config", config, "digest", "--seat", "beta", "--ack"]) == 0
    capsys.readouterr()
    assert main(["--config", config, "msg", "inbox", "--seat", "beta"]) == 0
    assert "nothing unread for beta" in capsys.readouterr().out

    assert main(["--config", config, "msg", "log", "--seat", "alpha"]) == 0
    out = capsys.readouterr().out
    assert "→ beta" in out and "loader" in out


def test_refs_survive_so_a_message_can_be_tied_to_a_brief(tmp_path: Path, capsys):
    config = _two_seats(tmp_path)
    main(["--config", config, "brief", "new", "Thing", "--seat", "alpha"])
    brief_id = capsys.readouterr().out.split()[1]
    main(
        [
            "--config", config, "msg", "send", "blocked on the data",
            "--to", "beta", "--from", "alpha", "--ref", brief_id,
        ]
    )
    capsys.readouterr()
    assert main(["--config", config, "msg", "inbox", "--seat", "beta", "--json"]) == 0
    assert brief_id in capsys.readouterr().out


def test_ring_on_a_host_that_cannot_be_woken_still_keeps_the_message(tmp_path: Path, capsys):
    config = _two_seats(tmp_path)
    # exit 3 = left in the inbox, which is not an error.
    assert (
        main(
            ["--config", config, "msg", "send", "wake up", "--to", "beta", "--from", "alpha", "--ring"]
        )
        == 3
    )
    out = capsys.readouterr().out
    assert "could not wake beta" in out
    assert main(["--config", config, "msg", "inbox", "--seat", "beta"]) == 0
    assert "wake up" in capsys.readouterr().out
