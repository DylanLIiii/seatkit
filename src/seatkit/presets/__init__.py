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

# The blueprint discipline is *not* part of the files above. A project that has
# not chosen to keep current-state documents should not find a discipline for
# them in its own charter, so these fragments sit outside the installed set and
# are appended by `seatkit blueprint init` — the moment the project opts in.
# Keyed by the installed file each one is appended to.
BLUEPRINT_FRAGMENTS = {
    "charter.md": "blueprint-charter.md",
    "instructions.md": "blueprint-instructions.md",
}
FRAGMENTS = tuple(BLUEPRINT_FRAGMENTS.values())

# Written above an appended fragment so a second `blueprint init` can see its
# own earlier work instead of appending the discipline twice.
DISCIPLINE_MARKER = "<!-- seatkit:blueprint-discipline -->"
# Headings the discipline shipped *inside* the default charter and instructions
# before it moved out of them. A project initialised by an older seatkit
# already carries the prose under one of these, with no marker above it, so an
# upgraded project must be recognised and left alone.
LEGACY_HEADINGS = {
    "charter.md": ("## Blueprints",),
    "instructions.md": ("## 7. Keep a current-state face, not only a history",),
}
# Readable with `seatkit preset <name> --file <f>`: a fragment is readable so
# the discipline can be judged *before* adopting it, which is not the same as
# having it written into your project.
READABLE = FILES + FRAGMENTS


class PresetError(Exception):
    pass


def read(name: str, filename: str) -> str:
    if name not in AVAILABLE:
        raise PresetError(f"unknown preset {name!r}; available: {', '.join(AVAILABLE)}")
    if filename not in READABLE:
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
