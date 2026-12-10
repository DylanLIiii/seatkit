"""Setup instruction presets: the working style a project's coordination follows.

A preset is three things, no more:
  * `charter.md`      — the template a project fills in
  * `instructions.md` — how the coordinator and the seats are expected to think
  * `defaults.toml`   — the config defaults that enforce it

`research` is for projects whose main risk is "we do not know yet whether this
works". `engineering` is for delivery projects whose main risk is "it must keep
working for other people". They differ in what a report must contain, what goes
into the decision record, and what acceptance checks.
"""

from __future__ import annotations

import tomllib
from importlib import resources
from pathlib import Path

AVAILABLE = ("research", "engineering")
FILES = ("charter.md", "instructions.md", "defaults.toml")


class PresetError(Exception):
    pass


def read(name: str, filename: str) -> str:
    if name not in AVAILABLE:
        raise PresetError(f"unknown preset {name!r}; available: {', '.join(AVAILABLE)}")
    if filename not in FILES:
        raise PresetError(f"unknown preset file {filename!r}")
    return (resources.files(__package__) / name / filename).read_text(encoding="utf-8")


def defaults(name: str) -> dict:
    return tomllib.loads(read(name, "defaults.toml"))


def install(name: str, target_dir: Path) -> list[Path]:
    """Copy charter and instructions into a project's .seatkit directory."""
    target_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for filename in ("charter.md", "instructions.md"):
        path = target_dir / filename
        path.write_text(read(name, filename), encoding="utf-8")
        written.append(path)
    return written
