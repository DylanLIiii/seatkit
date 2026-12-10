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


def main() -> int:
    wheels = sorted(glob.glob("dist/*.whl"))
    if not wheels:
        print("no wheel in dist/", file=sys.stderr)
        return 1
    wheel = wheels[-1]
    names = set(zipfile.ZipFile(wheel).namelist())
    needed = [f"seatkit/presets/{preset}/{name}" for preset in PRESETS for name in FILES]
    missing = [name for name in needed if name not in names]
    if missing:
        print(f"{wheel} is missing preset data: {missing}", file=sys.stderr)
        return 1
    print(f"{wheel}: all {len(needed)} preset files present")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
