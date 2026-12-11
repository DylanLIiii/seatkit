"""The current-state face: evergreen blueprints.

The ledger and the decision record are a **stream** — append-only, they grow,
and reading them means replaying history. That is why they need a budget and an
archive. A blueprint is the opposite shape: a fixed path, overwritten in place,
bounded by construction, and the only thing a human should have to read.
`seatkit render` produces a view of the stream; that is not a blueprint.

Six disciplines make a blueprint stay evergreen. Three of them a tool can
check, and this module checks those:

  * one fixed path, overwritten in place, with no dated or `-v2` copies beside it
  * a declared state mark on every blueprint, and the pending ones rolled up
    into one list for the human
  * a causal evidence chain whose citations resolve to something that exists

The other three — link instead of copying, update only on one of the three
trigger events, keep the diagram in step — are partly social. What this module
adds is `state/blueprints.json`: a content hash plus the last recorded trigger,
which turns "it was edited without one of the three reasons" from a rule on
paper into something `doctor` can see.

What it cannot do, stated plainly so nobody reads more into a green check: it
has no way to tell whether a blueprint's content is actually true or current.
It shrinks the pile a human has to read. It does not remove the reading.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import presets, store
from .config import (
    CONFIG_NAME,
    HTML_SUFFIXES,
    Blueprint,
    Blueprints,
    Config,
    blueprints_from_toml,
    validate_blueprints,
)
from .selector import SelectorError
from .selector import count as selector_count

# Suffixes a dated or versioned sibling tends to carry. Derived from the
# declared stem, never matched against arbitrary names, so an unrelated file in
# the directory is not accused of being a copy.
_SHADOW_SUFFIX = re.compile(
    r"""^
    (?:[._-]?(?:
        \d{4}-?\d{2}-?\d{2}      # 2026-12-11 or 20261211
      | v\d+(?:\.\d+)*           # v2, v1.3
      | rev\d+ | r\d+
      | copy | old | bak | backup | final | draft | new
      | \d+                      # foo-2.md
    ))+
    $""",
    re.IGNORECASE | re.VERBOSE,
)

# A copy can also keep the stem and change only the extension: `architecture.bak`
# beside `architecture.md`. Only extensions that mean "a copy of something" count. A
# different *document* extension deliberately does not: `architecture.html` beside
# `architecture.md` is usually one rendered from the other, and accusing that would
# make the check cry wolf on every project that generates its pages.
_BACKUP_SUFFIXES = frozenset(
    {".bak", ".backup", ".old", ".orig", ".copy", ".save", ".swp", ".tmp"}
)


def _is_backup_suffix(suffix: str) -> bool:
    lowered = suffix.lower()
    # `architecture.md~` and `architecture~` are what an editor leaves behind.
    return lowered in _BACKUP_SUFFIXES or lowered.endswith("~")


# Enough to recognise a diagram in Markdown or HTML without prescribing either.
_DIAGRAM = re.compile(
    r"```\s*(?:mermaid|graphviz|dot|plantuml)|<svg[\s>]|<img[\s>]|!\[[^\]]*\]\(|"
    r"<(?:figure|canvas)[\s>]|class\s*=\s*[\"'][^\"']*(?:mermaid|diagram)",
    re.IGNORECASE,
)


class BlueprintError(Exception):
    """A blueprint operation that cannot proceed: unknown path, bad trigger."""


@dataclass
class Pending:
    """How many items a blueprint is waiting on a human for, and how we know."""

    count: int
    # "selector" is authoritative; "regex" is the fallback; "none" means the
    # project declared no way to recognise a pending mark at all.
    source: str
    detail: str = ""

    @property
    def authoritative(self) -> bool:
        return self.source == "selector"

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"count": self.count, "source": self.source}
        if self.detail:
            out["detail"] = self.detail
        return out


@dataclass
class Status:
    """Everything known about one declared blueprint."""

    path: str
    owners: tuple[str, ...]
    exists: bool
    absolute: Path
    pending: Pending = field(default_factory=lambda: Pending(0, "none"))
    marked: bool = False
    has_diagram: bool = False
    citations: tuple[str, ...] = ()
    broken_citations: tuple[str, ...] = ()
    untriggered: bool = False
    never_touched: bool = True
    needs_refresh: tuple[str, ...] = ()
    last_trigger: str | None = None
    last_touch: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "owners": list(self.owners),
            "exists": self.exists,
            "pending": self.pending.as_dict(),
            "marked": self.marked,
            "has_diagram": self.has_diagram,
            "citations": len(self.citations),
            "broken_citations": list(self.broken_citations),
            "untriggered": self.untriggered,
            "never_touched": self.never_touched,
            "needs_refresh": list(self.needs_refresh),
            "last_trigger": self.last_trigger,
            "last_touch": self.last_touch,
        }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# --- state file -------------------------------------------------------------


def read_state(config: Config) -> dict[str, Any]:
    path = store.blueprints_state_path(config)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def write_state(config: Config, state: dict[str, Any]) -> Path:
    """Write the state file atomically: a half-written baseline is worse than none."""
    path = store.blueprints_state_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f".tmp.{os.getpid()}")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)
    return path


# --- reading the declared blueprints ---------------------------------------


def declared(config: Config) -> tuple[Blueprint, ...]:
    return config.blueprints.files


def count_pending(config: Config, path: Path) -> Pending:
    """Count the items a blueprint is waiting on a human for.

    A structural selector counts the rows themselves and is authoritative. The
    regex is the fallback, and it is only a fallback: counting the words in the
    text undercounts badly, because the phrase appears in a heading or a legend
    but not once per row.
    """
    states = config.blueprints.states
    if not path.is_file():
        return Pending(0, "none", "file missing")
    text = path.read_text(encoding="utf-8", errors="replace")

    selector = states.selector_pending
    is_html = path.suffix.lower() in HTML_SUFFIXES
    if selector and is_html:
        try:
            found = selector_count(text, selector)
        except SelectorError as exc:  # pragma: no cover - validate() rejects these first
            raise BlueprintError(
                f"[blueprints.states].selector_pending is not usable: {exc}"
            ) from exc
        if found:
            return Pending(found, "selector", f"{selector} matched {found}")
        # A valid selector that matches nothing: fall back, and say so, rather
        # than report an authoritative zero.
        if states.pending:
            regex_found = len(re.findall(states.pending, text))
            return Pending(
                regex_found,
                "regex",
                f"selector {selector!r} matched nothing; counted the pending mark instead",
            )
        return Pending(0, "selector", f"{selector} matched nothing")

    if states.pending:
        return Pending(
            len(re.findall(states.pending, text)),
            "regex",
            "no structural anchor for this format; counted the pending mark",
        )
    return Pending(0, "none", "no pending mark or selector declared")


def _marked(config: Config, text: str) -> bool:
    states = config.blueprints.states
    patterns = [p for p in (states.verified, states.candidate, states.pending) if p]
    if not patterns:
        return True  # nothing declared, so nothing to require
    return any(re.search(pattern, text) for pattern in patterns)


def citations(config: Config, text: str) -> tuple[str, ...]:
    pattern = config.blueprints.evidence.pattern
    if not pattern:
        return ()
    found = []
    for match in re.finditer(pattern, text):
        value = match.group(0).strip()
        if value and value not in found:
            found.append(value)
    return tuple(found)


def broken_citations(config: Config, cited: tuple[str, ...]) -> tuple[str, ...]:
    """Citations that do not resolve to anything on disk under a declared root."""
    roots = config.blueprints.evidence.roots
    if not roots:
        return ()
    broken = []
    for citation in cited:
        # A citation may carry an anchor or a line reference; neither is part of
        # the path. A URL is somebody else's to keep alive, so it is skipped.
        if citation.startswith(("http://", "https://", "//")):
            continue
        bare = citation.split("#", 1)[0].split("?", 1)[0]
        # A citation sits in a sentence, so it collects the sentence's
        # punctuation: "…see exp/EXP-1/report.md." No path ends in any of
        # these, and leaving them on would report a working citation as broken,
        # which is the kind of false alarm that gets a check switched off.
        bare = bare.rstrip(".,;:!?)]}'\"<>|").rstrip("/")
        if not bare:
            continue
        if not any(bare == root or bare.startswith(f"{root}/") for root in roots):
            # Outside every declared root: the pattern matched something that is
            # not an evidence path, which is the project's business, not a break.
            continue
        if not (config.root / bare).exists():
            broken.append(citation)
    return tuple(broken)


def shadow_copies(config: Config) -> dict[str, list[str]]:
    """Files beside a declared blueprint that look like a dated or versioned copy.

    Only names derived from a declared stem are considered, so an unrelated
    document in the directory is never accused. `ignore` whitelists a name that
    legitimately looks like a copy, such as a blueprint genuinely called
    `v2-migration.md`.
    """
    blueprints = config.blueprints
    directory = config.blueprint_dir()
    if not directory.is_dir():
        return {}

    declared_names = {entry.path for entry in blueprints.files}
    if blueprints.index:
        declared_names.add(blueprints.index)
    ignored = set(blueprints.ignore)

    found: dict[str, list[str]] = {}
    for entry in sorted(declared_names):
        stem = Path(entry).stem
        parent = Path(entry).parent
        suspects: list[str] = []
        search_dir = directory / parent
        if not search_dir.is_dir():
            continue
        for candidate in sorted(search_dir.iterdir()):
            if not candidate.is_file():
                continue
            relative = str((parent / candidate.name)) if str(parent) != "." else candidate.name
            if relative in declared_names or relative in ignored or candidate.name in ignored:
                continue
            if not candidate.stem.startswith(stem):
                continue
            remainder = candidate.stem[len(stem):]
            if _is_backup_suffix(candidate.suffix):
                # architecture.bak, architecture.md.bak, architecture.md~
                suspects.append(relative)
            elif remainder and _SHADOW_SUFFIX.match(remainder):
                # architecture-v2.md, architecture-2026-12-11.md, architecture-old.md
                suspects.append(relative)
        if suspects:
            found[entry] = suspects
    return found


def index_mentions(config: Config) -> set[str]:
    """Which declared blueprints the index page refers to at all."""
    index = config.blueprint_index()
    if not index or not index.is_file():
        return set()
    text = index.read_text(encoding="utf-8", errors="replace")
    mentioned = set()
    for entry in config.blueprints.files:
        name = Path(entry.path).name
        if entry.path in text or name in text:
            mentioned.add(entry.path)
    return mentioned


def status(config: Config) -> list[Status]:
    """Read every declared blueprint. Read-only: the state file is not written."""
    state = read_state(config)
    out: list[Status] = []
    for entry in config.blueprints.files:
        absolute = config.blueprint_path(entry.path)
        record = state.get(entry.path, {}) if isinstance(state.get(entry.path), dict) else {}
        item = Status(
            path=entry.path,
            owners=entry.owners,
            exists=absolute.is_file(),
            absolute=absolute,
            last_trigger=record.get("last_trigger"),
            last_touch=record.get("last_touch"),
            never_touched=not record.get("hash"),
            needs_refresh=tuple(record.get("needs_refresh", ()) or ()),
        )
        if item.exists:
            text = absolute.read_text(encoding="utf-8", errors="replace")
            item.pending = count_pending(config, absolute)
            item.marked = _marked(config, text)
            item.has_diagram = bool(_DIAGRAM.search(text))
            item.citations = citations(config, text)
            item.broken_citations = broken_citations(config, item.citations)
            recorded = record.get("hash")
            # Content moved on with no trigger recorded since: discipline ④,
            # made mechanical. With no baseline at all this is "never touched",
            # which is a different and much milder thing.
            item.untriggered = bool(recorded) and digest(text) != recorded
        out.append(item)
    return out


def index_pending(config: Config) -> Pending | None:
    """The roll-up the index page states itself, when it can be counted exactly.

    This is the normal shape, and getting it wrong is easy: the structural
    anchor usually lives on the *index*, which aggregates every area, while the
    per-area documents carry only prose marks. Counting each document and
    adding up then misses the anchor entirely — on a real six-document set the
    per-document word counts summed to 12 where the index's own table had 17
    rows. So when the index can be counted, its number is the answer and the
    per-document figures are only a breakdown.

    Returns None when there is no authority to claim: no selector, no index, a
    Markdown index, or a selector that matches nothing there.
    """
    selector = config.blueprints.states.selector_pending
    if not selector:
        return None
    index = config.blueprint_index()
    if index is None or not index.is_file():
        return None
    if index.suffix.lower() not in HTML_SUFFIXES:
        return None
    try:
        found = selector_count(index.read_text(encoding="utf-8", errors="replace"), selector)
    except SelectorError as exc:  # pragma: no cover - validate() rejects these first
        raise BlueprintError(
            f"[blueprints.states].selector_pending is not usable: {exc}"
        ) from exc
    if not found:
        return None
    return Pending(found, "selector", f"counted on the index ({selector})")


def roll_up(config: Config, statuses: list[Status]) -> Pending:
    """The one number a human should see, and how it was arrived at."""
    from_index = index_pending(config)
    if from_index is not None:
        return from_index
    total = sum(item.pending.count for item in statuses)
    exact = bool(statuses) and all(
        item.pending.authoritative for item in statuses if item.exists
    )
    return Pending(
        total,
        "selector" if exact else "regex",
        "summed from each blueprint",
    )


# --- writing ----------------------------------------------------------------


def ensure_declared(config: Config, paths: list[str]) -> None:
    """Reject unknown blueprint paths *before* the caller does anything it cannot undo.

    `accept` and `decide resolve` record a verdict and then flag a blueprint.
    Checking the paths only at the flagging step means a typo fails after the
    verdict is already written, and the retry is refused because the brief is
    already accepted. So the check belongs before the irreversible half.
    """
    if not paths:
        return
    if not config.blueprints.declared:
        raise BlueprintError(
            "--blueprint was given but this project declares no [blueprints] section"
        )
    known = {entry.path for entry in config.blueprints.files}
    unknown = [path for path in paths if path not in known]
    if unknown:
        raise BlueprintError(
            f"not declared blueprints: {', '.join(unknown)}; "
            f"declared: {', '.join(sorted(known)) or '(none)'}"
        )


def touch(config: Config, path: str, *, trigger: str, by: str | None = None) -> dict[str, Any]:
    """Record that a blueprint was updated, and for which of the three reasons."""
    known = {entry.path for entry in config.blueprints.files}
    if path not in known:
        raise BlueprintError(
            f"{path!r} is not a declared blueprint; declared: {', '.join(sorted(known)) or '(none)'}"
        )
    if trigger not in config.blueprints.triggers:
        raise BlueprintError(
            f"unknown trigger {trigger!r}; this project allows: "
            f"{', '.join(config.blueprints.triggers)}"
        )
    absolute = config.blueprint_path(path)
    if not absolute.is_file():
        raise BlueprintError(f"blueprint file does not exist: {absolute}")

    state = read_state(config)
    record = {
        "hash": digest(absolute.read_text(encoding="utf-8", errors="replace")),
        "last_trigger": trigger,
        "last_touch": _now(),
        "by": by,
        "needs_refresh": [],
    }
    state[path] = record
    write_state(config, state)
    return {"path": path, **record}


def mark_refresh(config: Config, paths: list[str], reason: str) -> list[str]:
    """Flag blueprints a ruling has just made out of date.

    Two of the three trigger events already pass through this CLI — an
    acceptance that changes a default, and a resolved decision — so those two
    can flag the blueprint themselves instead of relying on a seat to remember.
    """
    known = {entry.path for entry in config.blueprints.files}
    unknown = [path for path in paths if path not in known]
    if unknown:
        raise BlueprintError(
            f"not declared blueprints: {', '.join(unknown)}; "
            f"declared: {', '.join(sorted(known)) or '(none)'}"
        )
    state = read_state(config)
    for path in paths:
        record = state.get(path)
        if not isinstance(record, dict):
            record = {"hash": None, "last_trigger": None, "last_touch": None, "by": None}
        pending_reasons = list(record.get("needs_refresh", ()) or ())
        if reason not in pending_reasons:
            pending_reasons.append(reason)
        record["needs_refresh"] = pending_reasons
        state[path] = record
    write_state(config, state)
    return paths


# --- enabling the feature -------------------------------------------------
#
# Blueprints are opt-in, and the opt-in is a deliberate step rather than a
# default. A project that has not chosen to keep current-state documents should
# not find a discipline for them sitting in its own charter, so `seatkit init`
# ships neither the `[blueprints]` section nor the prose. Both arrive here,
# together, when the project asks for them.

_DEFAULT_INDEX = "index.md"

# Mind the key order: `triggers`, `require_diagram` and `require_evidence` are
# keys of [blueprints] itself, so they must stay *above* the sub-tables.
# Written below them TOML would make them keys of the sub-table, and all three
# would silently stop working. The literal braces in the `files` comment are
# why this is substituted rather than str.format-ed.
_SECTION_TEMPLATE = """
[blueprints]
# The current-state face: one document per area, at a fixed path, overwritten
# in place. The ledger keeps the history; a blueprint is the present tense.
dir = "__DIR__"
index = "__INDEX__"      # the one page a human reads first
files = []               # { path = "<name>.md", owners = ["<seat>"] }
ignore = []              # names that only look like a dated or -v2 copy
# These three are keys of [blueprints] itself and must stay above the
# sub-tables below. Written under them they would belong to the sub-table.
triggers = [__TRIGGERS__]
require_diagram = false
require_evidence = false

[blueprints.states]
# How *this* project writes the three states, as regexes. Adapt them to your
# own wording rather than adopting these.
verified = "\\\\[verified\\\\]"
candidate = "\\\\[candidate\\\\]"
pending = "\\\\[pending\\\\]"
# An HTML index can be counted by its rows, which is the only way the pending
# total is authoritative: matching the words undercounts, because the phrase
# appears in the heading and the legend but not once per row. Omitted here
# because the index above is Markdown, where a selector could never match.
# Point `index` at an .html page first, then add:
# selector_pending = "#pending-table tbody tr"

# An evidence chain is not declared by default, because only this project knows
# where its evidence lives. Declare both keys together — a pattern with no
# roots cannot be resolved to a path on disk:
# [blueprints.evidence]
# pattern = "(exp|research)/[A-Za-z0-9._/-]+"
# roots = ["exp", "research"]
"""

_STUB_INDEX = """# Blueprints — what is true now

The one page to read first. Each blueprint below sits at a fixed path and is
overwritten in place; this index links them and rolls up what is waiting on a
decision.

| Blueprint | Owning seat | What it answers |
| --- | --- | --- |

## Waiting on a decision

Nothing yet. Declare blueprints in `[blueprints].files`, mark their claims, and
`seatkit digest` collects what is pending here.

State marks this project uses: `[verified]`, `[candidate]`, `[pending]`.
"""


@dataclass
class Enabled:
    """What `blueprint init` changed, so it can report and be run again.

    Each write is independent and skipped when already present. Refusing
    outright whenever `[blueprints]` exists would mean a run that wrote the
    section and then failed could never be finished.
    """

    config_path: Path
    # The real paths this run settled on. The caller's Config was loaded
    # before the section existed, so it cannot report them itself.
    directory: Path | None = None
    index_path: Path | None = None
    section_written: bool = False
    directory_created: bool = False
    index_created: bool = False
    appended: list[Path] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(
            self.section_written
            or self.directory_created
            or self.index_created
            or self.appended
        )


def _check_writable_name(flag: str, value: str) -> None:
    """Refuse what would break the generated TOML, and blame the right party.

    A quote or a backslash in the value would produce a section that does not
    parse, and the parse failure downstream reports itself as a bug in seatkit.
    It is not: it is this input, so it is refused here, by name.
    """
    if not value.strip():
        raise BlueprintError(f"{flag} cannot be empty")
    bad = {character for character in '"\\' if character in value}
    bad |= {character for character in value if ord(character) < 0x20}
    if bad:
        shown = ", ".join(sorted(repr(character) for character in bad))
        raise BlueprintError(
            f"{flag} cannot contain {shown}: the value goes into a TOML string in "
            f"{CONFIG_NAME}, and those characters would not survive it"
        )


def _render_section(directory: str, index: str, triggers: tuple[str, ...]) -> str:
    return (
        _SECTION_TEMPLATE.replace("__DIR__", directory)
        .replace("__INDEX__", index)
        .replace("__TRIGGERS__", ", ".join(f'"{trigger}"' for trigger in triggers))
    )


def _carries_discipline(text: str, target: str) -> bool:
    """True when this file already has the prose, however it got there."""
    if presets.DISCIPLINE_MARKER in text:
        return True
    # A project initialised by an older seatkit carries the prose under its
    # original heading, with no marker above it.
    return any(heading in text for heading in presets.LEGACY_HEADINGS.get(target, ()))


def enable(
    config: Config,
    *,
    directory: str | None = None,
    index: str | None = None,
) -> Enabled:
    """Turn blueprints on for this project: section, directory, index, prose.

    Everything is checked before anything is written. That includes parsing the
    generated section with the real config parser and running
    `validate_blueprints` on the result, so the template cannot ship a config
    that seatkit's own checks then reject.
    """
    if config.preset not in presets.AVAILABLE:
        raise BlueprintError(
            f"preset {config.preset!r} is not one this version ships, so there is no "
            f"blueprint discipline to install; available: {', '.join(presets.AVAILABLE)}"
        )

    result = Enabled(config_path=config.path)
    existing = config.path.read_text(encoding="utf-8")

    # --- preflight, before any write -------------------------------------
    section = ""
    if config.blueprints.declared:
        result.skipped.append(f"[blueprints] is already declared in {config.path}")
        if directory or index:
            # Saying nothing here would let someone believe they had moved the
            # directory. Changing a declared layout is an edit to the config,
            # not a re-run of this command.
            result.skipped.append(
                f"--dir/--index were ignored; the declared layout stands: "
                f"dir={config.blueprints.dir!r}, index={config.blueprints.index!r}"
            )
        target_dir: Path | None = config.blueprint_dir()
        index_name = config.blueprints.index
    else:
        directory = directory or Blueprints.dir
        index = index or _DEFAULT_INDEX
        _check_writable_name("--dir", directory)
        _check_writable_name("--index", index)
        if Path(directory).is_absolute():
            raise BlueprintError(f"--dir must be relative to the project root: {directory!r}")
        if "/" in index or "\\" in index:
            raise BlueprintError(
                f"--index must be a file name inside the blueprint directory, not a path: "
                f"{index!r}"
            )
        # `../elsewhere` passes the "is it relative" test and still leaves the
        # project. Resolve it and insist it stays inside.
        resolved = (config.root / directory).resolve()
        if not resolved.is_relative_to(config.root.resolve()):
            raise BlueprintError(
                f"--dir must stay inside the project at {config.root}: {directory!r} "
                f"resolves to {resolved}"
            )
        # `.` and `..` carry no slash, so the name check above lets them through,
        # and neither names a page: `.` is the directory itself, `..` is above
        # it. Accepting them cost nothing loudly and everything quietly — the
        # index is the authoritative anchor for the pending count, so a declared
        # index that is not a page silently demotes the roll-up to prose
        # matching. Resolve the pair and insist on a page directly inside.
        index_path = (resolved / index).resolve()
        if index_path.parent != resolved:
            raise BlueprintError(
                f"--index must name a page directly inside {directory!r}, but {index!r} "
                f"resolves to {index_path}"
            )
        if index_path.exists() and not index_path.is_file():
            kind = "a directory" if index_path.is_dir() else "not a regular file"
            raise BlueprintError(
                f"--index {index!r} is {kind} at {index_path}, so it cannot be the one "
                f"page a human reads"
            )
        section = _render_section(directory, index, config.blueprints.triggers)
        candidate = existing.rstrip("\n") + "\n" + section
        try:
            parsed = blueprints_from_toml(candidate)
        except Exception as exc:
            raise BlueprintError(
                f"the generated [blueprints] section is not valid TOML — this is a bug in "
                f"seatkit, not in your project: {exc}"
            ) from exc
        problems = validate_blueprints(replace(config, blueprints=parsed))
        if problems:
            raise BlueprintError(
                "the generated [blueprints] section does not pass seatkit's own checks — "
                "this is a bug in seatkit, not in your project: " + "; ".join(problems)
            )
        target_dir = config.root / directory
        index_name = index

    pending_appends: list[tuple[Path, str, str]] = []
    for target, fragment_name in presets.BLUEPRINT_FRAGMENTS.items():
        path = config.path.parent / target
        if not path.is_file():
            result.skipped.append(
                f"{target} is not in {config.path.parent}, so there was nothing to append to"
            )
            continue
        text = path.read_text(encoding="utf-8")
        if _carries_discipline(text, target):
            result.skipped.append(f"{target} already carries the blueprint discipline")
            continue
        pending_appends.append((path, text, presets.read(config.preset, fragment_name)))

    # --- writes ----------------------------------------------------------
    if section:
        config.path.write_text(existing.rstrip("\n") + "\n" + section, encoding="utf-8")
        result.section_written = True

    if target_dir is not None and not target_dir.is_dir():
        # A declared directory that is not there is a doctor *error*, so
        # enabling the feature must create it rather than hand the project a
        # red check for the decision it has just made.
        target_dir.mkdir(parents=True, exist_ok=True)
        result.directory_created = True

    result.directory = target_dir
    if index_name and target_dir is not None:
        index_path = target_dir / index_name
        result.index_path = index_path
        if index_path.is_dir():
            # Nothing to write and nothing to overwrite. Say so rather than
            # leaving a declared index that is not a page.
            result.skipped.append(
                f"{index_path} is a directory, so no index page was written there"
            )
        elif not index_path.exists():
            index_path.write_text(_STUB_INDEX, encoding="utf-8")
            result.index_created = True
        else:
            result.skipped.append(f"{index_path} already exists, left as it is")

    for path, text, fragment in pending_appends:
        body = text.rstrip("\n") + "\n\n" + presets.DISCIPLINE_MARKER + "\n" + fragment
        path.write_text(body, encoding="utf-8")
        result.appended.append(path)

    return result
