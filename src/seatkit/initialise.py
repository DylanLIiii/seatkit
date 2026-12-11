"""`seatkit init`: write the project's config, charter and store skeleton."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import presets, store
from .config import CONFIG_DIR, CONFIG_NAME


class InitError(Exception):
    pass


@dataclass(frozen=True)
class InitResult:
    config_path: Path
    charter_path: Path
    instructions_path: Path
    store_path: Path
    preset: str


def _toml_string(value: object) -> str:
    """A TOML basic string: backslashes and quotes escaped."""
    text = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def _toml_table(name: str, values: dict) -> list[str]:
    lines = [f"[{name}]"]
    for key, value in values.items():
        if isinstance(value, bool):
            lines.append(f"{key} = {str(value).lower()}")
        elif isinstance(value, (int, float)):
            lines.append(f"{key} = {value}")
        elif isinstance(value, (list, tuple)):
            rendered = ", ".join(_toml_string(item) for item in value)
            lines.append(f"{key} = [{rendered}]")
        else:
            lines.append(f"{key} = {_toml_string(value)}")
    return lines


def render_config(*, name: str, store_path: Path, preset: str) -> str:
    defaults = presets.defaults(preset)
    lines = [
        f"# seatkit config for {name}. Written by `seatkit init --preset {preset}`.",
        "# Absolute paths belong here and nowhere else.",
        "",
        "[project]",
        f"name = {_toml_string(name)}",
        f"preset = {_toml_string(preset)}",
        f"charter = {_toml_string(f'{CONFIG_DIR}/charter.md')}",
        f"store = {_toml_string(store_path)}",
        "",
    ]
    for section in ("ledger", "decisions", "report", "monitor"):
        if section in defaults:
            lines.extend(_toml_table(section, defaults[section]))
            lines.append("")
    lines.extend(
        [
            "[hosts]",
            'default = "local"',
            "",
            "# Declare a host by the CLI that drives it. seatkit hardcodes no",
            "# third-party command surface: `command` is what `ring` calls, and",
            "# `smoke` is what `doctor` runs to prove the host still answers.",
            "# Verified recipes live in docs/hosts.md. Two of them:",
            "#",
            "# [hosts.hc]                     # agent terminals",
            '# kind = "command"',
            '# command = "hc send"            # ring: hc send <ref> <text>',
            '# smoke = "hc ls"',
            "# can_inject = true",
            "# can_wake = true",
            "#",
            "# [hosts.raft]                   # a chat platform; ref is a conversation",
            '# kind = "command"',
            '# command = "raft message send --target"',
            '# message_via = "stdin"          # the body is read from stdin',
            '# smoke = "raft auth whoami"',
            "# can_inject = true",
            "# can_wake = true",
            "",
            "# The current-state face: documents a human reads instead of",
            "# replaying the ledger. Left commented out because there is nothing",
            "# to check until you say which documents these are — declare the",
            "# section and `doctor` starts holding them to the disciplines in",
            "# .seatkit/instructions.md.",
            "#",
            "# Mind the order: triggers, require_diagram and require_evidence are",
            "# keys of [blueprints] itself, so they must come before the two",
            "# sub-tables. Written after them they would belong to the sub-table.",
            "#",
            "# [blueprints]",
            '# dir = "docs/blueprints"',
            '# index = "README.md"            # the one page a human reads; may be .html',
            "# files = [",
            '#   { path = "<name>.md", owners = ["<seat>"] },',
            "# ]",
            '# ignore = []                    # names that only look like copies',
            '# triggers = ["verdict_changes_default", "release_freeze", "owner_ruling"]',
            "# require_diagram = false",
            "# require_evidence = false",
            "#",
            "# [blueprints.states]            # how *this* project writes the three states",
            '# verified = "\\\\[verified\\\\]"',
            '# candidate = "\\\\[candidate\\\\]"',
            '# pending = "\\\\[pending\\\\]"',
            "# # Only when the index or a blueprint is HTML. It counts the rows",
            "# # themselves, which is the only way the number is authoritative —",
            "# # matching the words undercounts, because the phrase appears in the",
            "# # heading and the legend but not once per row. Left doubly",
            "# # commented because the index above is Markdown, where it could",
            "# # never match:",
            '# # selector_pending = "#pending-table tbody tr"',
            "#",
            "# [blueprints.evidence]          # how a causal citation is recognised",
            '# pattern = "(exp|research)/[A-Za-z0-9._/-]+"',
            '# roots = ["exp", "research"]',
            "",
            "# One table per seat. `ref` is how the host addresses it.",
            "[seats.coordinator]",
            'host = "local"',
            'role = "coordinator"',
            "",
        ]
    )
    return "\n".join(lines)


def run(
    *,
    root: Path,
    store_path: Path,
    preset: str = "research",
    name: str | None = None,
    force: bool = False,
) -> InitResult:
    if preset not in presets.AVAILABLE:
        raise InitError(f"unknown preset {preset!r}; available: {', '.join(presets.AVAILABLE)}")

    config_dir = root / CONFIG_DIR
    config_path = config_dir / CONFIG_NAME
    if config_path.exists() and not force:
        raise InitError(f"{config_path} already exists; pass --force to overwrite the config")

    store_path = store_path.expanduser()
    if not store_path.is_absolute():
        raise InitError(f"--store must be an absolute path, got {store_path}")

    project_name = name or root.resolve().name
    config_dir.mkdir(parents=True, exist_ok=True)
    config_path.write_text(
        render_config(name=project_name, store_path=store_path, preset=preset), encoding="utf-8"
    )
    charter_path, instructions_path = presets.install(preset, config_dir)
    store.ensure(store_path)

    return InitResult(
        config_path=config_path,
        charter_path=charter_path,
        instructions_path=instructions_path,
        store_path=store_path,
        preset=preset,
    )
