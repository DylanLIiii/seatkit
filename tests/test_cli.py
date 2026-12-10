from __future__ import annotations

import re
from pathlib import Path

from seatkit.cli import IMPLEMENTED, main


def _brief_id(out: str) -> str:
    """Pull the id out of the handout, rather than trusting a word position."""
    match = re.search(r"^Brief ([0-9a-f]+) for ", out, re.M)
    assert match, out
    return match.group(1)


def test_init_then_doctor_is_clean(tmp_path: Path, capsys):
    root = tmp_path / "proj"
    root.mkdir()
    assert main(["init", "--root", str(root), "--store", str(tmp_path / "store")]) == 0
    config = str(root / ".seatkit" / "seatkit.toml")
    assert main(["--config", config, "doctor"]) == 0
    assert "all checks passed" in capsys.readouterr().out


def test_log_render_and_seat_list(tmp_path: Path, capsys):
    root = tmp_path / "proj"
    root.mkdir()
    main(["init", "--root", str(root), "--store", str(tmp_path / "store")])
    config = str(root / ".seatkit" / "seatkit.toml")
    capsys.readouterr()

    assert main(["--config", config, "log", "started", "--kind", "progress"]) == 0
    assert main(["--config", config, "render"]) == 0
    assert main(["--config", config, "seat", "list"]) == 0
    out = capsys.readouterr().out
    assert "coordinator" in out


def test_every_declared_command_is_implemented(capsys):
    """The ⏳ convention is honest only while it is accurate: nothing is a stub now."""
    from seatkit.cli import build_parser

    actions = [a for a in build_parser()._actions if getattr(a, "choices", None)]
    commands = sorted(set(actions[0].choices))
    assert len(commands) == 15, commands
    for name in commands:
        assert name in IMPLEMENTED, name


def test_doctor_json_reports_failure_exit_code(tmp_path: Path, capsys):
    root = tmp_path / "proj"
    root.mkdir()
    main(["init", "--root", str(root), "--store", str(tmp_path / "store")])
    config_path = root / ".seatkit" / "seatkit.toml"
    config_path.write_text(
        config_path.read_text(encoding="utf-8").replace(
            'budget_seat_kb = 200', 'budget_seat_kb = 0'
        ),
        encoding="utf-8",
    )
    capsys.readouterr()
    assert main(["--config", str(config_path), "doctor", "--json"]) == 1
    assert '"ok": false' in capsys.readouterr().out


def test_preset_listing_and_body(capsys):
    assert main(["preset"]) == 0
    listing = capsys.readouterr().out
    assert "research" in listing and "engineering" in listing

    assert main(["preset", "engineering", "--file", "defaults.toml"]) == 0
    assert "rollback" in capsys.readouterr().out


def test_missing_config_fails_with_message(tmp_path: Path, capsys):
    assert main(["--config", str(tmp_path / "nope.toml"), "doctor"]) == 1
    assert "cannot read" in capsys.readouterr().err


def _project_with_seat(tmp_path: Path) -> str:
    root = tmp_path / "proj"
    root.mkdir()
    main(["init", "--root", str(root), "--store", str(tmp_path / "store")])
    config_path = root / ".seatkit" / "seatkit.toml"
    config_path.write_text(
        config_path.read_text(encoding="utf-8") + '\n[seats.alpha]\nhost = "local"\n',
        encoding="utf-8",
    )
    return str(config_path)


def test_the_whole_loop_from_the_command_line(tmp_path: Path, capsys):
    config = _project_with_seat(tmp_path)
    assert (
        main(
            [
                "--config", config, "brief", "new", "Tune the sampler",
                "--seat", "alpha", "--check", "ok=true",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    brief_id = _brief_id(out)
    assert "seatkit report" in out and "inbox" in out

    # A partial delivery is refused and the exit code says so.
    assert main(["--config", config, "report", brief_id, "--field", "hypothesis=only one"]) == 1
    capsys.readouterr()

    fields: list[str] = []
    for name in ("hypothesis", "setup", "baseline", "result", "decision"):
        fields += ["--field", f"{name}=filled in"]
    assert main(["--config", config, "report", brief_id, *fields]) == 0
    assert main(["--config", config, "accept", brief_id]) == 0
    assert "accepted" in capsys.readouterr().out

    assert main(["--config", config, "render"]) == 0
    assert main(["--config", config, "doctor"]) == 0
    assert "all checks passed" in capsys.readouterr().out


def test_a_rejected_brief_exits_one_and_names_the_failing_check(tmp_path: Path, capsys):
    config = _project_with_seat(tmp_path)
    main(["--config", config, "brief", "new", "Flaky", "--seat", "alpha", "--check", "no=exit 3"])
    brief_id = _brief_id(capsys.readouterr().out)
    fields: list[str] = []
    for name in ("hypothesis", "setup", "baseline", "result", "decision"):
        fields += ["--field", f"{name}=filled in"]
    main(["--config", config, "report", brief_id, *fields])
    capsys.readouterr()
    assert main(["--config", config, "accept", brief_id]) == 1
    out = capsys.readouterr().out
    assert "FAIL no" in out and "exit 3" in out and "REJECTED" in out


def test_report_without_file_or_field_says_what_is_needed(tmp_path: Path, capsys):
    config = _project_with_seat(tmp_path)
    main(["--config", config, "brief", "new", "Thing", "--seat", "alpha"])
    brief_id = _brief_id(capsys.readouterr().out)
    assert main(["--config", config, "report", brief_id]) == 1
