"""Evergreen blueprints: config shape, counting, shadow copies, evidence, staleness."""

from __future__ import annotations

from pathlib import Path

import pytest

from seatkit import blueprints, doctor, load
from seatkit.blueprints import BlueprintError
from seatkit.config import validate, validate_blueprints

INDEX_HTML = """<!doctype html><html><body>
<table id="pending-table">
  <thead><tr><th>domain</th></tr></thead>
  <tbody>
    <tr><td>a — see <a href="architecture.md">architecture.md</a></td>
    <tr><td>b</td>
  </tbody>
</table>
<a href="interfaces.md">interfaces.md</a>
</body></html>
"""

ARCHITECTURE = """# Architecture

[verified] the training route is Route A.
[pending] whether phase 0 starts now.

Evidence: exp/EXP-1/report.md

```mermaid
graph TD; A-->B;
```
"""

INTERFACES = """# Interfaces

[pending] duplex staging.
[pending] barge-in threshold.
Evidence: exp/EXP-missing/report.md
"""


def _write_project(project, *, extra: str = "", files: str | None = None) -> Path:
    """Append a [blueprints] section to the fixture project and lay out the docs."""
    root = project.root
    directory = root / "docs" / "blueprints"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "index.html").write_text(INDEX_HTML, encoding="utf-8")
    (directory / "architecture.md").write_text(ARCHITECTURE, encoding="utf-8")
    (directory / "interfaces.md").write_text(INTERFACES, encoding="utf-8")
    (root / "exp" / "EXP-1").mkdir(parents=True, exist_ok=True)
    (root / "exp" / "EXP-1" / "report.md").write_text("done", encoding="utf-8")

    declared = files if files is not None else (
        '  { path = "architecture.md", owners = ["alpha"] },\n'
        '  { path = "interfaces.md", owners = ["alpha"] },\n'
    )
    section = f"""
[blueprints]
dir = "docs/blueprints"
index = "index.html"
triggers = ["verdict_changes_default", "release_freeze", "owner_ruling"]
require_evidence = false
files = [
{declared}]
{extra}
[blueprints.states]
verified = "\\\\[verified\\\\]"
candidate = "\\\\[candidate\\\\]"
pending = "\\\\[pending\\\\]"
selector_pending = "#pending-table tbody tr"

[blueprints.evidence]
pattern = "exp/[A-Za-z0-9._/-]+"
roots = ["exp"]
"""
    config_path = root / ".seatkit" / "seatkit.toml"
    # Idempotent: drop a section written by an earlier call, so a test may
    # rewrite the project without declaring [blueprints] twice.
    existing = config_path.read_text(encoding="utf-8").split("\n[blueprints]")[0].rstrip() + "\n"
    config_path.write_text(existing + section, encoding="utf-8")
    return config_path


@pytest.fixture()
def bp(project):
    return load(_write_project(project))


# --- config -----------------------------------------------------------------


def test_absent_section_means_every_blueprint_check_is_off(project):
    assert project.blueprints.declared is False
    assert project.blueprints.files == ()
    report = doctor.run(project, skip_smoke=True)
    assert not [c for c in report.checks if c.name.startswith("blueprint:")]


def test_declared_section_parses(bp):
    assert bp.blueprints.declared is True
    assert [entry.path for entry in bp.blueprints.files] == ["architecture.md", "interfaces.md"]
    assert bp.blueprints.files[0].owners == ("alpha",)
    assert bp.blueprints.states.selector_pending == "#pending-table tbody tr"
    assert bp.blueprints.triggers == (
        "verdict_changes_default",
        "release_freeze",
        "owner_ruling",
    )
    assert validate(bp) == []


def test_top_level_keys_after_a_subtable_would_belong_to_it(project):
    """The TOML ordering trap: misplaced keys read as absent, not half-applied."""
    config_path = project.root / ".seatkit" / "seatkit.toml"
    config_path.write_text(
        config_path.read_text(encoding="utf-8")
        + '\n[blueprints]\ndir = "docs/bp"\n[blueprints.states]\n'
          'pending = "x"\nrequire_diagram = true\n',
        encoding="utf-8",
    )
    config = load(config_path)
    # It landed in [blueprints.states], so require_diagram keeps its default.
    assert config.blueprints.require_diagram is False


def test_duplicate_and_unowned_declarations_are_config_problems(project):
    config = load(
        _write_project(
            project,
            files='  { path = "architecture.md", owners = ["alpha"] },\n'
                  '  { path = "architecture.md", owners = ["alpha"] },\n'
                  '  { path = "interfaces.md" },\n',
        )
    )
    problems = " ".join(validate(config))
    assert "twice" in problems
    assert "no owners" in problems


def test_an_unsupported_selector_is_a_config_error(project):
    config_path = _write_project(project)
    config_path.write_text(
        config_path.read_text(encoding="utf-8").replace(
            '"#pending-table tbody tr"', '"#pending-table > tbody tr"'
        ),
        encoding="utf-8",
    )
    problems = " ".join(validate(load(config_path)))
    assert "selector_pending" in problems and "child combinator" in problems


def test_a_selector_with_no_html_target_is_a_config_error(project):
    config = load(
        _write_project(
            project,
            files='  { path = "architecture.md", owners = ["alpha"] },\n',
        )
    )
    # index is HTML here, so it is fine; drop the index and it cannot ever match.
    assert validate(config) == []
    path = config.path
    path.write_text(
        path.read_text(encoding="utf-8").replace('index = "index.html"', ""), encoding="utf-8"
    )
    problems = " ".join(validate(load(path)))
    assert "can never match" in problems


def test_bad_state_regex_and_absolute_evidence_root_are_reported(project):
    config_path = _write_project(project)
    config_path.write_text(
        config_path.read_text(encoding="utf-8")
        .replace('pending = "\\\\[pending\\\\]"', 'pending = "[unclosed"')
        .replace('roots = ["exp"]', 'roots = ["/abs/exp"]'),
        encoding="utf-8",
    )
    problems = " ".join(validate(load(config_path)))
    assert "not a valid regular expression" in problems
    assert "absolute" in problems


def test_unknown_trigger_is_reported(project):
    config_path = _write_project(project)
    config_path.write_text(
        config_path.read_text(encoding="utf-8").replace(
            '"owner_ruling"]', '"owner_ruling", "because_i_said_so"]'
        ),
        encoding="utf-8",
    )
    assert "unknown value" in " ".join(validate(load(config_path)))


# --- counting ---------------------------------------------------------------


def test_the_selector_counts_rows_and_is_authoritative(bp):
    index = bp.blueprint_path("index.html")
    pending = blueprints.count_pending(bp, index)
    assert (pending.count, pending.source) == (2, "selector")
    assert pending.authoritative


def test_markdown_falls_back_to_the_regex_and_says_so(bp):
    pending = blueprints.count_pending(bp, bp.blueprint_path("interfaces.md"))
    assert (pending.count, pending.source) == (2, "regex")
    assert not pending.authoritative
    assert "no structural anchor" in pending.detail


def test_a_valid_selector_matching_nothing_falls_back_to_the_regex(project):
    config_path = _write_project(project)
    config_path.write_text(
        config_path.read_text(encoding="utf-8").replace(
            '"#pending-table tbody tr"', '"#nothing-like-this tbody tr"'
        ),
        encoding="utf-8",
    )
    config = load(config_path)
    # The index page has no [pending] marks, so the fallback count is 0 — but
    # the source must say it was a fallback rather than claim authority.
    pending = blueprints.count_pending(config, config.blueprint_path("index.html"))
    assert pending.source == "regex"
    assert "matched nothing" in pending.detail


def test_the_roll_up_comes_from_the_index_not_the_sum(bp):
    """The bug this guards against, found on a real six-document set.

    The structural anchor lives on the index, which aggregates every area; the
    per-area documents carry only prose marks. Summing the documents misses
    the anchor entirely — on the real set that gave 12 where the index's own
    table had 17 rows.
    """
    statuses = blueprints.status(bp)
    per_file = sum(item.pending.count for item in statuses)
    assert per_file == 3  # architecture 1 + interfaces 2, both by regex

    pending = blueprints.roll_up(bp, statuses)
    assert pending.count == 2  # the index's own table
    assert pending.source == "selector" and pending.authoritative
    assert "index" in pending.detail


def test_the_roll_up_falls_back_to_summing_without_an_html_index(project):
    config_path = _write_project(project)
    config_path.write_text(
        config_path.read_text(encoding="utf-8").replace('index = "index.html"', ""),
        encoding="utf-8",
    )
    config = load(config_path)
    pending = blueprints.roll_up(config, blueprints.status(config))
    assert pending.count == 3
    assert not pending.authoritative
    assert "summed" in pending.detail


def test_index_pending_claims_nothing_when_it_cannot_count(project):
    config_path = _write_project(project)
    config_path.write_text(
        config_path.read_text(encoding="utf-8").replace(
            '"#pending-table tbody tr"', '"#absent-table tbody tr"'
        ),
        encoding="utf-8",
    )
    config = load(config_path)
    assert blueprints.index_pending(config) is None


# --- shadow copies ----------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "architecture-2026-12-11.md",
        "architecture-20261211.md",
        "architecture-v2.md",
        "architecture-rev3.md",
        "architecture.bak",
        "architecture.md.bak",
        "architecture.md~",
        "architecture-old.md",
        "architecture-2.md",
        "architecture-copy.md",
    ],
)
def test_a_dated_or_versioned_sibling_is_a_shadow_copy(bp, name):
    (bp.blueprint_dir() / name).write_text("copy", encoding="utf-8")
    assert name in blueprints.shadow_copies(bp).get("architecture.md", [])


def test_an_unrelated_file_is_not_accused(bp):
    (bp.blueprint_dir() / "glossary.md").write_text("words", encoding="utf-8")
    assert blueprints.shadow_copies(bp) == {}


def test_a_rendered_sibling_in_another_format_is_not_accused(bp):
    """`architecture.html` is usually generated from `architecture.md`, not a stale copy."""
    (bp.blueprint_dir() / "architecture.html").write_text("<p>rendered</p>", encoding="utf-8")
    assert blueprints.shadow_copies(bp) == {}


def test_a_longer_name_that_merely_starts_the_same_is_not_accused(bp):
    (bp.blueprint_dir() / "architecture-routing-notes.md").write_text("notes", encoding="utf-8")
    assert blueprints.shadow_copies(bp) == {}


def test_a_legitimately_versioned_name_can_be_whitelisted(project):
    """False positive guard: a blueprint genuinely called v2-migration."""
    config = load(_write_project(project))
    (config.blueprint_dir() / "architecture-v2.md").write_text("real", encoding="utf-8")
    assert blueprints.shadow_copies(config)

    config_path = _write_project(project, extra='ignore = ["architecture-v2.md"]\n')
    assert blueprints.shadow_copies(load(config_path)) == {}


def test_a_declared_blueprint_is_never_its_own_shadow(bp):
    assert "architecture.md" not in blueprints.shadow_copies(bp).get("architecture.md", [])


# --- evidence ---------------------------------------------------------------


def test_a_citation_that_resolves_is_not_broken(bp):
    statuses = {item.path: item for item in blueprints.status(bp)}
    assert statuses["architecture.md"].citations == ("exp/EXP-1/report.md",)
    assert statuses["architecture.md"].broken_citations == ()


def test_a_citation_pointing_nowhere_is_broken(bp):
    statuses = {item.path: item for item in blueprints.status(bp)}
    assert statuses["interfaces.md"].broken_citations == ("exp/EXP-missing/report.md",)


def test_an_anchor_is_stripped_before_resolving(bp):
    assert blueprints.broken_citations(bp, ("exp/EXP-1/report.md#section",)) == ()


@pytest.mark.parametrize("tail", [".", ",", ";", ")", "].", "'", '"'])
def test_sentence_punctuation_does_not_make_a_citation_look_broken(bp, tail):
    """A citation sits in a sentence and collects its punctuation."""
    assert blueprints.broken_citations(bp, (f"exp/EXP-1/report.md{tail}",)) == ()


def test_a_citation_in_running_prose_still_resolves(bp):
    bp.blueprint_path("architecture.md").write_text(
        "[verified] it holds, see exp/EXP-1/report.md. Next question below.\n",
        encoding="utf-8",
    )
    statuses = {item.path: item for item in blueprints.status(bp)}
    assert statuses["architecture.md"].broken_citations == ()


# --- the pre-flight on --blueprint -----------------------------------------


def test_ensure_declared_accepts_known_paths(bp):
    blueprints.ensure_declared(bp, ["architecture.md"])  # no raise


def test_ensure_declared_rejects_an_unknown_path(bp):
    with pytest.raises(BlueprintError, match="not declared blueprints"):
        blueprints.ensure_declared(bp, ["architecture.md", "nope.md"])


def test_ensure_declared_rejects_the_flag_without_a_section(project):
    with pytest.raises(BlueprintError, match="declares no \\[blueprints\\]"):
        blueprints.ensure_declared(project, ["anything.md"])


def test_ensure_declared_is_a_no_op_without_paths(project):
    blueprints.ensure_declared(project, [])  # no raise even with no section


def test_a_url_is_not_ours_to_keep_alive(bp):
    assert blueprints.broken_citations(bp, ("https://example.invalid/exp/x",)) == ()


def test_a_citation_outside_every_root_is_not_a_break(bp):
    assert blueprints.broken_citations(bp, ("somewhere/else.md",)) == ()


# --- state, triggers, staleness --------------------------------------------


def test_touch_records_a_hash_and_the_trigger(bp):
    record = blueprints.touch(bp, "architecture.md", trigger="release_freeze", by="alpha")
    assert record["last_trigger"] == "release_freeze"
    assert record["hash"]
    state = blueprints.read_state(bp)
    assert state["architecture.md"]["by"] == "alpha"


def test_touch_rejects_an_undeclared_path(bp):
    with pytest.raises(BlueprintError, match="not a declared blueprint"):
        blueprints.touch(bp, "nope.md", trigger="release_freeze")


def test_touch_rejects_an_unknown_trigger(bp):
    with pytest.raises(BlueprintError, match="unknown trigger"):
        blueprints.touch(bp, "architecture.md", trigger="because_i_said_so")


def test_a_fresh_blueprint_is_never_touched_not_untriggered(bp):
    statuses = {item.path: item for item in blueprints.status(bp)}
    assert statuses["architecture.md"].never_touched is True
    assert statuses["architecture.md"].untriggered is False


def test_an_edit_after_a_baseline_reads_as_untriggered(bp):
    blueprints.touch(bp, "architecture.md", trigger="release_freeze")
    path = bp.blueprint_path("architecture.md")
    path.write_text(ARCHITECTURE + "\nchanged with no reason\n", encoding="utf-8")
    statuses = {item.path: item for item in blueprints.status(bp)}
    assert statuses["architecture.md"].untriggered is True


def test_touching_again_clears_the_untriggered_flag(bp):
    blueprints.touch(bp, "architecture.md", trigger="release_freeze")
    path = bp.blueprint_path("architecture.md")
    path.write_text(ARCHITECTURE + "\nnow explained\n", encoding="utf-8")
    blueprints.touch(bp, "architecture.md", trigger="owner_ruling")
    statuses = {item.path: item for item in blueprints.status(bp)}
    assert statuses["architecture.md"].untriggered is False


def test_mark_refresh_flags_a_blueprint_and_touch_clears_it(bp):
    blueprints.mark_refresh(bp, ["interfaces.md"], "decision d-1 resolved")
    statuses = {item.path: item for item in blueprints.status(bp)}
    assert statuses["interfaces.md"].needs_refresh == ("decision d-1 resolved",)

    blueprints.touch(bp, "interfaces.md", trigger="verdict_changes_default")
    statuses = {item.path: item for item in blueprints.status(bp)}
    assert statuses["interfaces.md"].needs_refresh == ()


def test_mark_refresh_rejects_an_undeclared_path(bp):
    with pytest.raises(BlueprintError, match="not declared"):
        blueprints.mark_refresh(bp, ["nope.md"], "whatever")


def test_status_does_not_write_the_state_file(bp):
    blueprints.status(bp)
    from seatkit import store

    assert not store.blueprints_state_path(bp).exists()


def test_the_state_file_survives_being_corrupted(bp):
    from seatkit import store

    blueprints.touch(bp, "architecture.md", trigger="release_freeze")
    store.blueprints_state_path(bp).write_text("{not json", encoding="utf-8")
    assert blueprints.read_state(bp) == {}
    assert blueprints.status(bp)  # still readable, just without baselines


# --- the index --------------------------------------------------------------


def test_the_index_mentions_are_detected(bp):
    assert blueprints.index_mentions(bp) == {"architecture.md", "interfaces.md"}


def test_a_blueprint_absent_from_the_index_is_noticed(bp):
    index = bp.blueprint_path("index.html")
    index.write_text(INDEX_HTML.replace('<a href="interfaces.md">interfaces.md</a>', ""), encoding="utf-8")
    assert blueprints.index_mentions(bp) == {"architecture.md"}


# --- opting in: what `init` ships, and what `blueprint init` adds ----------
#
# The owner's decision: a project configures the main thing first and *then*
# chooses whether to keep blueprints. So the defaults carry neither the config
# nor the discipline, and both arrive together when the project asks.


def test_a_blank_project_declares_no_blueprints_and_no_template(project, tmp_path):
    from seatkit import initialise

    rendered = initialise.render_config(
        name="demo", store_path=tmp_path / "store", preset="research"
    )
    assert "\n[blueprints]" not in rendered
    # Not even a commented-out template any more: the enabling step writes it.
    # The old template was a standing hazard — it had to be kept parseable and
    # in step with the checks, and once was not.
    assert "# [blueprints]" not in rendered
    assert "seatkit blueprint init" in rendered


def test_default_presets_carry_no_blueprint_text(project):
    """The whole point of opting in: nothing about blueprints until asked."""
    from seatkit import presets

    for preset in presets.AVAILABLE:
        for filename in ("charter.md", "instructions.md"):
            text = presets.read(preset, filename)
            assert "blueprint" not in text.lower(), (preset, filename)


def test_the_discipline_is_readable_before_adopting_it(project):
    """Judging the discipline must not require installing it."""
    from seatkit import presets

    for preset in presets.AVAILABLE:
        instructions = presets.read(preset, "blueprint-instructions.md")
        assert "current-state face" in instructions
        assert "blueprint touch" in instructions
        assert "--blueprint" in instructions
        charter = presets.read(preset, "blueprint-charter.md")
        assert "## Blueprints" in charter


def test_blueprint_init_writes_a_config_that_passes_our_own_checks(project):
    """The template must survive the real parser and validator, not a lookalike.

    The earlier commented template failed exactly this: it paired a Markdown
    index with a selector that could never match it.
    """
    from seatkit import blueprints as bp

    config = load(project.path)
    result = bp.enable(config)
    assert result.section_written and result.changed

    reloaded = load(project.path)
    assert reloaded.blueprints.declared is True
    assert reloaded.blueprints.dir == "docs/blueprints"
    assert reloaded.blueprints.index == "index.md"
    assert reloaded.blueprints.files == ()
    assert reloaded.blueprints.states.selector_pending is None
    # The three scalars sit above the sub-tables, so they must survive parsing
    # as keys of [blueprints] itself. Written below they would be swallowed.
    assert reloaded.blueprints.triggers == (
        "verdict_changes_default",
        "release_freeze",
        "owner_ruling",
    )
    assert reloaded.blueprints.require_evidence is False
    assert reloaded.blueprints.require_diagram is False
    assert validate(reloaded) == [], validate(reloaded)
    assert validate_blueprints(reloaded) == [], validate_blueprints(reloaded)


def test_blueprint_init_leaves_doctor_green(project):
    """Enabling a feature must not hand the project a red check for doing so."""
    from seatkit import blueprints as bp

    bp.enable(load(project.path))
    config = load(project.path)
    report = doctor.run(config, skip_smoke=True)
    assert report.ok, [c.detail for c in report.checks if c.failed]
    # The directory has to exist, because a declared-but-missing dir is an error.
    assert config.blueprint_dir().is_dir()
    assert (config.blueprint_dir() / "index.md").is_file()


def test_blueprint_init_appends_the_discipline_once(project):
    from seatkit import blueprints as bp, presets

    config = load(project.path)
    result = bp.enable(config)
    assert sorted(path.name for path in result.appended) == ["charter.md", "instructions.md"]
    for name in ("charter.md", "instructions.md"):
        text = (project.path.parent / name).read_text(encoding="utf-8")
        assert text.count(presets.DISCIPLINE_MARKER) == 1
        assert "blueprint" in text.lower()


def test_running_it_twice_changes_nothing(project):
    """Idempotent per write, so a half-finished run can still be completed."""
    from seatkit import blueprints as bp

    bp.enable(load(project.path))
    before = {
        path: path.read_bytes()
        for path in (
            project.path,
            project.path.parent / "charter.md",
            project.path.parent / "instructions.md",
        )
    }
    second = bp.enable(load(project.path))
    assert second.changed is False
    assert second.section_written is False
    assert second.appended == []
    assert any("already declared" in note for note in second.skipped)
    for path, content in before.items():
        assert path.read_bytes() == content, f"{path.name} was rewritten"


def test_a_partial_run_can_be_finished(project):
    """The config exists but the prose does not — the second run must repair it.

    Refusing outright whenever `[blueprints]` is declared would strand this
    project: it would never be able to get the discipline it is missing.
    """
    from seatkit import blueprints as bp

    config = load(project.path)
    section = bp._render_section("docs/blueprints", "index.md", config.blueprints.triggers)
    project.path.write_text(
        project.path.read_text(encoding="utf-8").rstrip("\n") + "\n" + section,
        encoding="utf-8",
    )
    result = bp.enable(load(project.path))
    assert result.section_written is False
    assert sorted(path.name for path in result.appended) == ["charter.md", "instructions.md"]
    assert result.directory_created is True
    assert result.changed is True


def test_an_upgraded_project_does_not_get_the_prose_twice(project):
    """A project set up by an older seatkit already has the prose, unmarked.

    Detected by the heading it shipped under, not by our marker, which it
    cannot have.
    """
    from seatkit import blueprints as bp, presets

    charter = project.path.parent / "charter.md"
    charter.write_text(
        charter.read_text(encoding="utf-8") + "\n" + presets.LEGACY_HEADINGS["charter.md"][0]
        + "\n\nolder seatkit wrote this\n",
        encoding="utf-8",
    )
    result = bp.enable(load(project.path))
    assert [path.name for path in result.appended] == ["instructions.md"]
    assert any("charter.md already carries" in note for note in result.skipped)
    assert charter.read_text(encoding="utf-8").count("## Blueprints") == 1


def test_a_relative_dir_is_required(project):
    from seatkit import blueprints as bp

    with pytest.raises(BlueprintError, match="relative to the project root"):
        bp.enable(load(project.path), directory="/etc/blueprints")
    with pytest.raises(BlueprintError, match="not a path"):
        bp.enable(load(project.path), index="nested/index.md")
    # Nothing was written by either refusal.
    assert load(project.path).blueprints.declared is False


def test_a_custom_dir_and_index_are_honoured(project):
    from seatkit import blueprints as bp

    bp.enable(load(project.path), directory="docs/state", index="README.md")
    config = load(project.path)
    assert config.blueprints.dir == "docs/state"
    assert config.blueprints.index == "README.md"
    assert (config.root / "docs" / "state" / "README.md").is_file()
    assert doctor.run(config, skip_smoke=True).ok


# --- doctor -----------------------------------------------------------------


def _checks(config) -> dict[str, doctor.Check]:
    return {check.name: check for check in doctor.run(config, skip_smoke=True).checks}


def test_a_clean_project_passes_with_only_warnings(bp):
    """The fixture ships one deliberately broken citation; repair it and all is well."""
    (bp.root / "exp" / "EXP-missing").mkdir(parents=True)
    (bp.root / "exp" / "EXP-missing" / "report.md").write_text("now here", encoding="utf-8")
    report = doctor.run(bp, skip_smoke=True)
    failed = [check.name for check in report.checks if check.failed]
    assert failed == [], [c.detail for c in report.checks if c.failed]
    assert report.ok is True


def test_a_missing_declared_blueprint_is_an_error(bp):
    bp.blueprint_path("interfaces.md").unlink()
    check = _checks(bp)["blueprint:files"]
    assert check.failed and "interfaces.md" in check.detail


def test_a_shadow_copy_is_an_error(bp):
    (bp.blueprint_dir() / "architecture-v2.md").write_text("copy", encoding="utf-8")
    check = _checks(bp)["blueprint:shadows"]
    assert check.failed and "architecture-v2.md" in check.detail


def test_an_owner_that_is_not_a_seat_is_an_error(project):
    config = load(
        _write_project(
            project,
            files='  { path = "architecture.md", owners = ["nobody-here"] },\n',
        )
    )
    check = _checks(config)["blueprint:owners"]
    assert check.failed and "nobody-here" in check.detail


def test_a_broken_citation_is_an_error(bp):
    check = _checks(bp)["blueprint:evidence"]
    assert check.failed and "EXP-missing" in check.detail


def test_an_unmarked_blueprint_is_a_warning_not_a_failure(bp):
    bp.blueprint_path("interfaces.md").write_text("no marks at all", encoding="utf-8")
    check = _checks(bp)["blueprint:states"]
    assert check.warned and not check.failed
    assert "interfaces.md" in check.detail


def test_an_untriggered_edit_is_a_warning(bp):
    blueprints.touch(bp, "architecture.md", trigger="release_freeze")
    bp.blueprint_path("architecture.md").write_text(ARCHITECTURE + "\nchanged\n", encoding="utf-8")
    check = _checks(bp)["blueprint:stale"]
    assert check.warned and not check.failed
    assert "no trigger recorded" in check.detail


def test_a_fresh_project_is_not_told_its_blueprints_are_stale(bp):
    check = _checks(bp)["blueprint:stale"]
    assert check.ok is True
    assert "no baseline yet" in check.detail


def test_warnings_do_not_change_the_report_verdict(bp):
    bp.blueprint_path("interfaces.md").write_text("no marks", encoding="utf-8")
    report = doctor.run(bp, skip_smoke=True)
    assert report.warnings
    assert report.ok is True


def test_a_missing_index_is_a_warning(bp):
    bp.blueprint_path("index.html").unlink()
    check = _checks(bp)["blueprint:index"]
    assert check.warned and not check.failed


def test_a_missing_blueprint_dir_is_one_error_not_a_pile(project):
    config_path = _write_project(project)
    import shutil

    shutil.rmtree(load(config_path).blueprint_dir())
    checks = _checks(load(config_path))
    blueprint_checks = [name for name in checks if name.startswith("blueprint:")]
    assert blueprint_checks == ["blueprint:files"]
    assert checks["blueprint:files"].failed


def test_a_bad_selector_fails_one_check_instead_of_aborting_the_report(project):
    """doctor exists to list every problem at once; one bad key must not end it."""
    config_path = _write_project(project)
    config_path.write_text(
        config_path.read_text(encoding="utf-8").replace(
            '"#pending-table tbody tr"', '"#pending-table > tbody > tr"'
        ),
        encoding="utf-8",
    )
    report = doctor.run(load(config_path), skip_smoke=True)
    names = [check.name for check in report.checks]
    # The later checks still ran, and the blueprint reads did not raise.
    assert "blueprint:config" in names
    assert "assignments" in names and "decisions" in names
    assert "blueprint:files" not in names
    bad = next(c for c in report.checks if c.name == "blueprint:config")
    assert bad.failed and "child combinator" in bad.detail


def test_require_diagram_warns_only_when_asked(bp):
    assert "blueprint:diagram" not in _checks(bp)
    path = bp.path
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "require_evidence = false", "require_evidence = false\nrequire_diagram = true"
        ),
        encoding="utf-8",
    )
    check = _checks(load(path))["blueprint:diagram"]
    # architecture.md has a mermaid block, interfaces.md does not.
    assert check.warned and "interfaces.md" in check.detail and "architecture.md" not in check.detail


def test_require_evidence_flags_a_blueprint_that_cites_nothing(project):
    config_path = _write_project(project)
    config_path.write_text(
        config_path.read_text(encoding="utf-8").replace(
            "require_evidence = false", "require_evidence = true"
        ),
        encoding="utf-8",
    )
    config = load(config_path)
    config.blueprint_path("interfaces.md").write_text("[pending] no evidence here", encoding="utf-8")
    check = _checks(config)["blueprint:evidence"]
    assert check.failed and "cites nothing" in check.detail


# --- what `blueprint init` refuses, and who it blames ----------------------


@pytest.mark.parametrize("value", ['has"quote', "back\\slash", "bell\x07"])
def test_a_name_that_would_break_the_toml_is_refused_by_name(project, value):
    """The value lands in a TOML string. Refuse it here, as this input's fault,
    rather than letting the parse fail downstream and report itself as a bug in
    seatkit."""
    from seatkit import blueprints as bp

    with pytest.raises(BlueprintError, match="--dir cannot"):
        bp.enable(load(project.path), directory=value)
    with pytest.raises(BlueprintError, match="--index cannot"):
        bp.enable(load(project.path), index=value)
    assert load(project.path).blueprints.declared is False


def test_a_dir_that_climbs_out_of_the_project_is_refused(project):
    """`../elsewhere` is relative and still leaves the project."""
    from seatkit import blueprints as bp

    with pytest.raises(BlueprintError, match="must stay inside the project"):
        bp.enable(load(project.path), directory="../outside")
    assert load(project.path).blueprints.declared is False
    assert not (project.root.parent / "outside").exists()


def test_an_empty_name_is_refused(project):
    from seatkit import blueprints as bp

    with pytest.raises(BlueprintError, match="cannot be empty"):
        bp.enable(load(project.path), directory="   ")


def test_dir_and_index_are_reported_as_ignored_once_declared(project):
    """Silence here would read as "your new directory was applied"."""
    from seatkit import blueprints as bp

    bp.enable(load(project.path))
    again = bp.enable(load(project.path), directory="docs/elsewhere", index="other.md")
    assert any("were ignored" in note for note in again.skipped)
    assert load(project.path).blueprints.dir == "docs/blueprints"
    assert not (project.root / "docs" / "elsewhere").exists()


def test_an_existing_index_is_never_overwritten(project):
    from seatkit import blueprints as bp

    (project.root / "docs" / "blueprints").mkdir(parents=True)
    index = project.root / "docs" / "blueprints" / "index.md"
    index.write_text("# mine\n", encoding="utf-8")
    result = bp.enable(load(project.path))
    assert result.index_created is False
    assert index.read_text(encoding="utf-8") == "# mine\n"
    assert any("already exists" in note for note in result.skipped)


def test_an_index_that_is_a_directory_is_refused_before_any_write(project):
    """A directory can never become the page, so it is refused, not noted.

    The earlier behaviour wrote the section and then reported the directory in
    `skipped`, which left the project declaring an index that is not a page —
    green in doctor, and silently costing the roll-up its anchor.
    """
    from seatkit import blueprints as bp

    (project.root / "docs" / "blueprints" / "index.md").mkdir(parents=True)
    before = project.path.read_text(encoding="utf-8")
    charter = (project.path.parent / "charter.md").read_text(encoding="utf-8")
    with pytest.raises(BlueprintError, match="is a directory"):
        bp.enable(load(project.path))
    # Nothing was written: not the section, not the prose.
    assert project.path.read_text(encoding="utf-8") == before
    assert (project.path.parent / "charter.md").read_text(encoding="utf-8") == charter
    assert load(project.path).blueprints.declared is False


@pytest.mark.parametrize(
    "index",
    [".", "..", "sub"],
    ids=["the-directory-itself", "above-the-directory", "an-existing-subdirectory"],
)
def test_an_index_that_is_not_a_page_inside_the_directory_is_refused(project, index):
    """`.` and `..` carry no slash, so the name check alone let them through.

    `.` declared the directory as the page; `..` declared something outside it.
    Both exited 0 and left doctor green.
    """
    from seatkit import blueprints as bp

    (project.root / "docs" / "blueprints" / "sub").mkdir(parents=True)
    before = project.path.read_text(encoding="utf-8")
    with pytest.raises(BlueprintError, match="directly inside|is a directory"):
        bp.enable(load(project.path), index=index)
    assert project.path.read_text(encoding="utf-8") == before
    assert load(project.path).blueprints.declared is False


def test_the_stub_index_is_not_mistaken_for_a_pending_item(project):
    """The stub names the state marks, including `[pending]`, as a legend.

    A legend that counts as a pending item would mean every freshly enabled
    project starts out owing its owner a decision it never made.
    """
    from seatkit import blueprints as bp

    bp.enable(load(project.path))
    config = load(project.path)
    # The index is not a declared blueprint, so it is not counted at all.
    assert bp.roll_up(config, bp.status(config)).count == 0


def test_a_declared_directory_index_still_reports_rather_than_crashes(project):
    """The write-phase note stays as the net for a config written by hand.

    `enable` refuses a bad --index now, but a project can declare one directly.
    Re-running the command must then say what it found instead of trying to
    overwrite a directory.
    """
    from seatkit import blueprints as bp

    bp.enable(load(project.path))
    (project.root / "docs" / "blueprints" / "index.md").unlink()
    (project.root / "docs" / "blueprints" / "index.md").mkdir()
    result = bp.enable(load(project.path))
    assert result.index_created is False
    assert any("is a directory" in note for note in result.skipped)


@pytest.mark.parametrize("index", [".", "..", "../outside.md", "a/../..", "/etc/passwd"])
def test_validate_rejects_an_index_that_is_not_below_the_directory(project, index):
    """The same rule, for a config nobody ran `blueprint init` on.

    This is lexical on purpose: it has to hold whether or not the files exist.
    """
    config_path = _write_project(project)
    text = config_path.read_text(encoding="utf-8").replace(
        'index = "index.html"', f'index = "{index}"'
    )
    config_path.write_text(text, encoding="utf-8")
    problems = validate_blueprints(load(config_path))
    assert any("must name a page below" in problem for problem in problems), problems


def test_validate_still_allows_a_page_in_a_subdirectory(project):
    """Narrow fix: only an escape is refused, not every path with a slash."""
    config_path = _write_project(project)
    text = config_path.read_text(encoding="utf-8").replace(
        'index = "index.html"', 'index = "sub/index.html"'
    )
    config_path.write_text(text, encoding="utf-8")
    problems = validate_blueprints(load(config_path))
    assert not any("must name a page below" in problem for problem in problems), problems
