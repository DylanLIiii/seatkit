from __future__ import annotations

from pathlib import Path

import pytest

from seatkit import initialise, load


@pytest.fixture()
def project(tmp_path: Path):
    """An initialised project with one declared seat, and its loaded config."""
    root = tmp_path / "proj"
    root.mkdir()
    initialise.run(root=root, store_path=tmp_path / "store", preset="research", name="demo")
    config_path = root / ".seatkit" / "seatkit.toml"
    config_path.write_text(
        config_path.read_text(encoding="utf-8")
        + '\n[seats.alpha]\nhost = "local"\nscope = ["things"]\n',
        encoding="utf-8",
    )
    return load(config_path)
