from __future__ import annotations

from pathlib import Path

from seatkit.cli import main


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


def test_unimplemented_commands_exit_two(tmp_path: Path, capsys):
    for name in ("brief", "report", "accept", "msg", "migrate"):
        assert main([name]) == 2
        assert "not implemented in this milestone" in capsys.readouterr().out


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
