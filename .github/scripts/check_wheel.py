"""Assert the built wheel ships the preset data files.

The presets are Markdown and TOML, not Python, so a packaging mistake would
leave `seatkit init` broken for everyone who installs from a wheel while every
test passes from the source tree.
"""

from __future__ import annotations

import glob
import sys
import zipfile

PRESETS = ("research", "engineering")
FILES = ("charter.md", "instructions.md", "defaults.toml")
# The blueprint discipline ships beside the presets but *outside* the installed
# set: `seatkit blueprint init` appends it when a project opts in. Missing from
# the wheel, enabling blueprints would fail only for installed users.
FRAGMENTS = ("blueprint-charter.md", "blueprint-instructions.md")


def main() -> int:
    wheels = sorted(glob.glob("dist/*.whl"))
    if not wheels:
        print("no wheel in dist/", file=sys.stderr)
        return 1
    wheel = wheels[-1]
    archive = zipfile.ZipFile(wheel)
    names = set(archive.namelist())
    needed = [
        f"seatkit/presets/{preset}/{name}"
        for preset in PRESETS
        for name in FILES + FRAGMENTS
    ]
    missing = [name for name in needed if name not in names]
    if missing:
        print(f"{wheel} is missing preset data: {missing}", file=sys.stderr)
        return 1

    # The default charter and instructions must not mention blueprints: a
    # project that has not opted in should find no discipline for them. Checked
    # against the shipped bytes, because this is a promise about what a user
    # gets on `seatkit init`, not about the source tree.
    leaked = []
    for preset in PRESETS:
        for name in ("charter.md", "instructions.md"):
            entry = f"seatkit/presets/{preset}/{name}"
            if b"blueprint" in archive.read(entry).lower():
                leaked.append(entry)
    if leaked:
        print(
            f"{wheel}: blueprint text is back in the default presets: {leaked}",
            file=sys.stderr,
        )
        return 1

    print(f"{wheel}: all {len(needed)} preset files present, defaults free of blueprint text")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
