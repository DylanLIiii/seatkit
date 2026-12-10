from __future__ import annotations

from pathlib import Path

import pytest

from seatkit import initialise, load
from seatkit.config import ConfigError, find_config, validate


def test_init_writes_config_charter_and_store(tmp_path: Path):
    root = tmp_path / "proj"
    root.mkdir()
    result = initialise.run(root=root, store_path=tmp_path / "store", preset="research")

    assert result.config_path.is_file()
    assert result.charter_path.is_file()
    assert result.instructions_path.is_file()
    for sub in ("ledger", "decisions", "reports", "state", "rendered"):
        assert (result.store_path / sub).is_dir()

    config = load(result.config_path)
    assert config.preset == "research"
    assert config.store == (tmp_path / "store")
    assert validate(config) == []


def test_init_refuses_to_clobber_and_force_overrides(tmp_path: Path):
    root = tmp_path / "proj"
    root.mkdir()
    initialise.run(root=root, store_path=tmp_path / "store")
    with pytest.raises(initialise.InitError):
        initialise.run(root=root, store_path=tmp_path / "store")
    initialise.run(root=root, store_path=tmp_path / "store", force=True)


def test_init_requires_absolute_store(tmp_path: Path):
    root = tmp_path / "proj"
    root.mkdir()
    with pytest.raises(initialise.InitError):
        initialise.run(root=root, store_path=Path("relative/store"))


def test_preset_changes_required_report_fields(tmp_path: Path):
    research = tmp_path / "r"
    engineering = tmp_path / "e"
    for root, preset in ((research, "research"), (engineering, "engineering")):
        root.mkdir()
        initialise.run(root=root, store_path=root / "store", preset=preset)

    r = load(research / ".seatkit" / "seatkit.toml")
    e = load(engineering / ".seatkit" / "seatkit.toml")
    assert "hypothesis" in r.report.required
    assert "rollback" in e.report.required
    # Both presets must refuse to auto-execute a decision nobody answered.
    assert r.decisions.on_timeout == "escalate"
    assert e.decisions.on_timeout == "escalate"


def test_find_config_walks_up(tmp_path: Path):
    root = tmp_path / "proj"
    (root / "deep" / "deeper").mkdir(parents=True)
    initialise.run(root=root, store_path=tmp_path / "store")
    assert find_config(root / "deep" / "deeper") == root / ".seatkit" / "seatkit.toml"


def test_missing_config_is_an_error(tmp_path: Path):
    with pytest.raises(ConfigError):
        find_config(tmp_path)


def test_validate_reports_bad_enums_and_missing_store(tmp_path: Path):
    root = tmp_path / "proj"
    root.mkdir()
    initialise.run(root=root, store_path=tmp_path / "store")
    path = root / ".seatkit" / "seatkit.toml"
    path.write_text(
        path.read_text(encoding="utf-8")
        .replace('on_over_budget = "archive"', 'on_over_budget = "explode"')
        .replace('on_timeout = "escalate"', 'on_timeout = "whatever"'),
        encoding="utf-8",
    )
    problems = validate(load(path))
    assert any("on_over_budget" in p for p in problems)
    assert any("on_timeout" in p for p in problems)


def test_seat_on_undeclared_host_is_reported(tmp_path: Path):
    root = tmp_path / "proj"
    root.mkdir()
    initialise.run(root=root, store_path=tmp_path / "store")
    path = root / ".seatkit" / "seatkit.toml"
    path.write_text(
        path.read_text(encoding="utf-8") + '\n[seats.beta]\nhost = "ghost"\n', encoding="utf-8"
    )
    problems = validate(load(path))
    assert any("ghost" in p for p in problems)


def test_reserved_on_timeout_is_rejected_with_a_reason(tmp_path: Path):
    root = tmp_path / "proj"
    root.mkdir()
    initialise.run(root=root, store_path=tmp_path / "store")
    path = root / ".seatkit" / "seatkit.toml"
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            'on_timeout = "escalate"', 'on_timeout = "execute_default"'
        ),
        encoding="utf-8",
    )
    problems = validate(load(path))
    assert any("reserved and not implemented" in p for p in problems)
