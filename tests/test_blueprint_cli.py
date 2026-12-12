"""The blueprint command, doctor's warn line, and the accept/decide coupling.

These go through `main()` on purpose: the coupling's whole point is that it is
a flag and never a prompt, and that is a property of the command surface.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from seatkit import assignments, blueprints, decisions, load
from seatkit.cli import main

# pytest puts the tests directory on sys.path (there is no __init__.py), so the
# shared project layout is importable by module name.
from test_blueprints import _write_project


@pytest.fixture()
def bp_config(project):
    return load(_write_project(project))


@pytest.fixture()
def cfg(bp_config):
    """The --config argument the CLI needs, as a string."""
    return str(bp_config.path)


def test_blueprint_list_names_every_declared_file(cfg, capsys):
    assert main(["--config", cfg, "blueprint", "list"]) == 0
    out = capsys.readouterr().out
    assert "architecture.md" in out and "interfaces.md" in out
    assert "alpha" in out  # the owning seat
    assert "pending" in out


def test_blueprint_list_json_is_machine_readable(cfg, capsys):
    import json

    assert main(["--config", cfg, "blueprint", "list", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [item["path"] for item in data["blueprints"]] == ["architecture.md", "interfaces.md"]
    assert data["index"] == "index.html"
    assert data["blueprints"][0]["owners"] == ["alpha"]


def test_blueprint_list_reports_the_index_roll_up(cfg, capsys):
    assert main(["--config", cfg, "blueprint", "list"]) == 0
    out = capsys.readouterr().out
    # 2 from the index's own table, not 3 from summing the two documents.
    assert "2 pending in total" in out
    assert "counted on the index" in out


def test_blueprint_list_says_indicative_without_an_anchor(project, capsys):
    config_path = _write_project(project)
    config_path.write_text(
        config_path.read_text(encoding="utf-8")
        .replace('index = "index.html"', "")
        .replace('selector_pending = "#pending-table tbody tr"', ""),
        encoding="utf-8",
    )
    assert main(["--config", str(config_path), "blueprint", "list"]) == 0
    assert "indicative" in capsys.readouterr().out


def test_blueprint_touch_records_the_trigger_and_logs_it(cfg, bp_config, capsys):
    assert main(
        ["--config", cfg, "blueprint", "touch", "architecture.md", "--trigger", "release_freeze",
         "--by", "alpha"]
    ) == 0
    assert "release_freeze" in capsys.readouterr().out
    assert blueprints.read_state(bp_config)["architecture.md"]["last_trigger"] == "release_freeze"


def test_blueprint_touch_rejects_an_unknown_trigger(cfg, capsys):
    assert main(
        ["--config", cfg, "blueprint", "touch", "architecture.md", "--trigger", "whatever"]
    ) == 1
    assert "unknown trigger" in capsys.readouterr().err


def test_blueprint_touch_rejects_an_undeclared_file(cfg, capsys):
    assert main(
        ["--config", cfg, "blueprint", "touch", "nope.md", "--trigger", "owner_ruling"]
    ) == 1
    assert "not a declared blueprint" in capsys.readouterr().err


def test_blueprint_on_a_project_without_the_section_says_so(project, capsys):
    """Exit 2: nothing is wrong, there is simply nothing to show."""
    assert main(["--config", str(project.path), "blueprint", "list"]) == 2
    assert "no [blueprints] section" in capsys.readouterr().out


# --- doctor output ----------------------------------------------------------


def test_doctor_prints_warn_and_still_exits_zero(cfg, bp_config, capsys):
    (bp_config.root / "exp" / "EXP-missing").mkdir(parents=True)
    (bp_config.root / "exp" / "EXP-missing" / "report.md").write_text("ok", encoding="utf-8")
    bp_config.blueprint_path("interfaces.md").write_text("no state mark", encoding="utf-8")

    assert main(["--config", cfg, "doctor", "--skip-smoke"]) == 0
    out = capsys.readouterr().out
    assert "warn blueprint:states" in out
    assert "warning" in out.splitlines()[-1]


def test_doctor_json_carries_severity_and_a_warning_count(cfg, capsys):
    import json

    main(["--config", cfg, "doctor", "--skip-smoke", "--json"])
    data = json.loads(capsys.readouterr().out)
    severities = {check["name"]: check["severity"] for check in data["checks"]}
    assert severities["blueprint:states"] == "warn"
    assert severities["blueprint:files"] == "error"
    assert severities["config"] == "error"
    assert isinstance(data["warnings"], int)


def test_a_broken_citation_fails_doctor(cfg, capsys):
    assert main(["--config", cfg, "doctor", "--skip-smoke"]) == 1
    assert "FAIL blueprint:evidence" in capsys.readouterr().out


# --- the coupling: accept and decide resolve --------------------------------


def _brief_and_report(cfg: str, capsys) -> str:
    """Hand out a brief and deliver it, so `accept` has something to accept.

    The id comes from the store rather than from parsed output: a brief id is
    an opaque hex string, and a test that scrapes it from stdout breaks the
    moment the wording changes.
    """
    config = load(Path(cfg))
    main(["--config", cfg, "brief", "new", "A thing", "--seat", "alpha", "--body", "do it"])
    brief_id = assignments.listing(config)[-1]["id"]
    fields = [f"--field={name}=x" for name in config.report.required]
    main(["--config", cfg, "report", brief_id, *fields])
    capsys.readouterr()
    return brief_id


def test_accept_reminds_about_blueprints_without_prompting(cfg, capsys):
    brief_id = _brief_and_report(cfg, capsys)
    assert main(["--config", cfg, "accept", brief_id]) == 0
    out = capsys.readouterr().out
    assert "--blueprint" in out  # a reminder, not a question


def test_accept_with_blueprint_flags_it_for_refresh(cfg, bp_config, capsys):
    brief_id = _brief_and_report(cfg, capsys)
    assert main(["--config", cfg, "accept", brief_id, "--blueprint", "architecture.md"]) == 0
    assert "flagged for update" in capsys.readouterr().out
    statuses = {item.path: item for item in blueprints.status(bp_config)}
    assert statuses["architecture.md"].needs_refresh


def test_accept_with_no_blueprint_stays_quiet(cfg, capsys):
    brief_id = _brief_and_report(cfg, capsys)
    assert main(["--config", cfg, "accept", brief_id, "--no-blueprint"]) == 0
    assert "--blueprint" not in capsys.readouterr().out


def test_decide_resolve_flags_the_named_blueprint(cfg, bp_config, capsys):
    main(["--config", cfg, "decide", "ask", "which route?", "--owner", "alpha",
          "--option", "a", "--option", "b", "--default", "a"])
    capsys.readouterr()
    decision_id = decisions.open_items(bp_config)[0]["id"]
    assert main(
        ["--config", cfg, "decide", "resolve", decision_id, "--answer", "b", "--by", "alpha",
         "--blueprint", "interfaces.md"]
    ) == 0
    assert "flagged for update" in capsys.readouterr().out
    statuses = {item.path: item for item in blueprints.status(bp_config)}
    assert statuses["interfaces.md"].needs_refresh


def test_the_coupling_is_silent_on_a_project_without_blueprints(project, capsys):
    cfg = str(project.path)
    brief_id = _brief_and_report(cfg, capsys)
    assert main(["--config", cfg, "accept", brief_id]) == 0
    assert "blueprint" not in capsys.readouterr().out.lower()


def test_a_flagged_blueprint_shows_in_the_seats_digest(cfg, bp_config, capsys):
    blueprints.mark_refresh(bp_config, ["architecture.md"], "decision d-1 resolved")
    assert main(["--config", cfg, "digest", "--seat", "alpha"]) == 0
    out = capsys.readouterr().out
    assert "blueprints:" in out and "flagged for update" in out
    assert "architecture.md" in out and "needs refresh" in out
    assert "← yours" in out  # alpha owns it


def test_the_digest_is_unchanged_without_blueprints(project, capsys):
    assert main(["--config", str(project.path), "digest", "--seat", "alpha"]) == 0
    assert "blueprints waiting" not in capsys.readouterr().out


def test_a_bad_blueprint_path_is_refused_before_the_brief_is_accepted(cfg, capsys):
    """The irreversible half must not happen when the flag is wrong.

    Without the pre-flight the verdict was written first, so a typo left the
    brief accepted *and* the command failed — and the retry was refused
    because the brief was already accepted.
    """
    brief_id = _brief_and_report(cfg, capsys)
    assert main(["--config", cfg, "accept", brief_id, "--blueprint", "typo.md"]) == 1
    assert "not declared blueprints" in capsys.readouterr().err

    config = load(Path(cfg))
    brief = next(b for b in assignments.listing(config) if b["id"] == brief_id)
    assert brief["status"] == "reported"  # still acceptable

    # and the correct call still works
    assert main(["--config", cfg, "accept", brief_id, "--blueprint", "architecture.md"]) == 0
    assert "flagged for update" in capsys.readouterr().out


def test_a_bad_blueprint_path_is_refused_before_a_decision_is_resolved(cfg, bp_config, capsys):
    main(["--config", cfg, "decide", "ask", "which?", "--owner", "alpha", "--default", "a"])
    capsys.readouterr()
    decision_id = decisions.open_items(bp_config)[0]["id"]
    assert main(
        ["--config", cfg, "decide", "resolve", decision_id, "--answer", "b", "--by", "alpha",
         "--blueprint", "typo.md"]
    ) == 1
    assert "not declared blueprints" in capsys.readouterr().err
    # the decision is still open, so it can be resolved properly
    assert [item["id"] for item in decisions.open_items(bp_config)] == [decision_id]


def test_the_flag_without_a_blueprints_section_is_refused(project, capsys):
    cfg_plain = str(project.path)
    brief_id = _brief_and_report(cfg_plain, capsys)
    assert main(["--config", cfg_plain, "accept", brief_id, "--blueprint", "x.md"]) == 1
    assert "declares no [blueprints]" in capsys.readouterr().err


def test_a_broken_blueprints_config_does_not_cost_the_seat_its_digest(project, capsys):
    """A scheduler runs digest; one bad key must not hide the inbox."""
    config_path = _write_project(project)
    config_path.write_text(
        config_path.read_text(encoding="utf-8").replace(
            '"#pending-table tbody tr"', '"#pending-table > tbody > tr"'
        ),
        encoding="utf-8",
    )
    assert main(["--config", str(config_path), "digest", "--seat", "alpha"]) == 0
    out = capsys.readouterr().out
    assert "cannot be read" in out
    assert "inbox" in out and "open decisions you own" in out


# --- `blueprint init`: the opt-in step -------------------------------------


def test_init_through_the_cli_sets_the_project_up(project, capsys):
    """One command takes a project from no blueprints to a green doctor."""
    config_arg = str(project.path)
    assert main(["--config", config_arg, "blueprint", "init"]) == 0
    out = capsys.readouterr().out
    assert "[blueprints] added to" in out
    assert "blueprint discipline appended to" in out

    config = load(project.path)
    assert config.blueprints.declared is True
    assert main(["--config", config_arg, "doctor", "--skip-smoke"]) == 0
    # And the feature it just enabled is usable, where before it refused.
    assert main(["--config", config_arg, "blueprint", "list"]) == 0


def test_list_points_at_init_when_nothing_is_declared(project, capsys):
    """The refusal has to name the way out, not just the config path."""
    assert main(["--config", str(project.path), "blueprint", "list"]) == 2
    out = capsys.readouterr().out
    assert "seatkit blueprint init" in out


def test_init_twice_reports_nothing_to_do(project, capsys):
    config_arg = str(project.path)
    assert main(["--config", config_arg, "blueprint", "init"]) == 0
    capsys.readouterr()
    assert main(["--config", config_arg, "blueprint", "init"]) == 0
    out = capsys.readouterr().out
    assert "nothing to do" in out


def test_init_reports_the_real_paths_not_the_defaults(project, capsys):
    """The Config was loaded before the section existed, so the command must
    report the paths the run settled on rather than the parser's defaults."""
    assert main(
        ["--config", str(project.path), "blueprint", "init", "--dir", "docs/state",
         "--index", "home.md"]
    ) == 0
    out = capsys.readouterr().out
    assert "docs/state" in out
    assert "home.md" in out
    assert "docs/blueprints" not in out


def test_a_preset_this_version_does_not_ship_is_refused(project, capsys):
    """No fragment to install, so say that instead of writing half the change."""
    text = project.path.read_text(encoding="utf-8").replace(
        'preset = "research"', 'preset = "archaeology"'
    )
    project.path.write_text(text, encoding="utf-8")
    assert main(["--config", str(project.path), "blueprint", "init"]) == 1
    assert load(project.path).blueprints.declared is False


def test_the_discipline_is_readable_through_the_cli(project, capsys):
    """Judging the discipline before adopting it must work at the command
    surface, not only in the library.

    This was a real bug: `presets.read` accepted the fragment while argparse
    still restricted `--file` to the installed three, so the unit test passed
    and the command a user types failed.
    """
    for preset in ("research", "engineering"):
        assert main(
            ["--config", str(project.path), "preset", preset,
             "--file", "blueprint-instructions.md"]
        ) == 0
        assert "current-state face" in capsys.readouterr().out

    # The default output stays free of it: that is the promise of opting in.
    assert main(["--config", str(project.path), "preset", "research"]) == 0
    assert "blueprint" not in capsys.readouterr().out.lower()


@pytest.mark.parametrize("bad", [".", "..", "sub"])
def test_blueprint_init_refuses_an_index_that_is_not_a_page(project, capsys, bad):
    """Through `main()` with real argv.

    `--index .` and `--index ..` used to exit 0: they carry no slash, so the
    name check passed, and the directory check only ran after the config had
    been written. `blueprint list` then offered a directory as "the one page to
    read" and doctor stayed green.
    """
    (project.root / "docs" / "blueprints" / "sub").mkdir(parents=True)
    before = project.path.read_text(encoding="utf-8")
    assert main(["--config", str(project.path), "blueprint", "init", "--index", bad]) == 1
    out = capsys.readouterr()
    assert "--index" in (out.out + out.err)
    assert project.path.read_text(encoding="utf-8") == before
    assert load(project.path).blueprints.declared is False


def test_doctor_checks_the_index_before_any_file_is_declared(project, capsys):
    """The state `blueprint init` leaves: a declared index, no files yet.

    doctor used to stop at "none declared" and never look at the index, so the
    one state the command itself produces was the one it did not check.
    """
    from test_blueprints import _write_project

    config_path = _write_project(project, files="")
    (project.root / "docs" / "blueprints" / "index.html").unlink()
    assert main(["--config", str(config_path), "doctor", "--skip-smoke"]) == 0
    out = capsys.readouterr().out
    assert "blueprint:index" in out
    assert "does not exist" in out
    assert "1 warning" in out


def test_doctor_fails_when_the_declared_index_is_a_directory(project, capsys):
    """A missing page is a warning; a directory can never become one."""
    from test_blueprints import _write_project

    config_path = _write_project(project, files="")
    index = project.root / "docs" / "blueprints" / "index.html"
    index.unlink()
    index.mkdir()
    assert main(["--config", str(config_path), "doctor", "--skip-smoke"]) == 1
    out = capsys.readouterr().out
    assert "FAIL blueprint:index" in out
    assert "is a directory" in out


def test_list_does_not_offer_a_directory_as_the_page(project, capsys):
    """The symptom that started this: a hand-edited index, printed bare.

    `blueprint init` refuses such a value now, but a config written by hand can
    still carry one, and `blueprint list` was happy to present it as the page.
    """
    from test_blueprints import _write_project

    config_path = _write_project(project)
    text = config_path.read_text(encoding="utf-8").replace(
        'index = "index.html"', 'index = "sub"'
    )
    config_path.write_text(text, encoding="utf-8")
    (project.root / "docs" / "blueprints" / "sub").mkdir()
    assert main(["--config", str(config_path), "blueprint", "list"]) == 0
    out = capsys.readouterr().out
    assert "not a page" in out and "seatkit doctor" in out


# --- a re-run gets the same preflight, and setup that cannot finish says so --
#
# Each of these was found by running the command against a layout a hand-edited
# config or a moved file can produce. They go through `main()` with real argv,
# because the exit code and the words are what a person or a script acts on.


def _init(project, *extra: str) -> int:
    return main(["--config", str(project.path), "blueprint", "init", *extra])


def _set_key(project, key: str, value: str) -> None:
    lines = project.path.read_text(encoding="utf-8").splitlines()
    out = [f'{key} = "{value}"' if line.split("=")[0].strip() == key else line for line in lines]
    project.path.write_text("\n".join(out) + "\n", encoding="utf-8")


def test_the_discipline_goes_into_the_charter_the_config_names(project, capsys):
    """A project that moved its charter must get the prose in the moved file.

    The fragment used to go to the file beside the config whatever
    [project].charter said, so a moved charter was skipped and the run still
    exited 0 with "Next: ...".
    """
    moved = project.root / "CHARTER.md"
    (project.root / ".seatkit" / "charter.md").rename(moved)
    _set_key(project, "charter", "CHARTER.md")
    assert _init(project) == 0
    assert presets_marker() in moved.read_text(encoding="utf-8")
    assert not (project.root / ".seatkit" / "charter.md").exists()


def presets_marker() -> str:
    from seatkit import presets

    return presets.DISCIPLINE_MARKER


def test_a_missing_charter_is_not_done_and_exits_one(project, capsys):
    """Not "already done": the discipline is missing and this run could not add it."""
    (project.root / ".seatkit" / "charter.md").unlink()
    assert _init(project) == 1
    out = capsys.readouterr().out
    assert "not done:" in out and "charter.md does not exist" in out
    assert "nothing to append to" not in out
    # Everything else was still done, and restoring the file finishes the job.
    (project.root / ".seatkit" / "charter.md").write_text("# Charter\n", encoding="utf-8")
    assert _init(project) == 0
    assert presets_marker() in (project.root / ".seatkit" / "charter.md").read_text(
        encoding="utf-8"
    )


def test_a_declared_nested_index_gets_its_folder(project, capsys):
    """`sub/index.md` is a legal declared index; its folder must be created."""
    assert _init(project) == 0
    (project.root / "docs" / "blueprints" / "index.md").unlink()
    _set_key(project, "index", "sub/index.md")
    capsys.readouterr()
    assert _init(project) == 0
    assert (project.root / "docs" / "blueprints" / "sub" / "index.md").is_file()


def test_a_rerun_will_not_create_a_declared_dir_outside_the_project(project, capsys, tmp_path):
    assert _init(project) == 0
    _set_key(project, "dir", "../outside-bp")
    capsys.readouterr()
    assert _init(project) == 1
    assert "must stay inside the project" in capsys.readouterr().err
    assert not (project.root.parent / "outside-bp").exists()


def test_doctor_warns_when_the_declared_dir_is_outside_the_project(project, capsys):
    """Reading a shared location may be deliberate, so doctor warns, not fails."""
    assert _init(project) == 0
    (project.root.parent / "outside-bp").mkdir()
    (project.root.parent / "outside-bp" / "index.md").write_text("# i\n", encoding="utf-8")
    _set_key(project, "dir", "../outside-bp")
    capsys.readouterr()
    main(["--config", str(project.path), "doctor", "--skip-smoke"])
    out = capsys.readouterr().out
    assert "blueprint:dir" in out and "outside the project" in out


def test_a_dangling_link_as_the_index_is_not_written_through(project, capsys):
    assert _init(project) == 0
    index = project.root / "docs" / "blueprints" / "index.md"
    index.unlink()
    # Out of the project: refused for leaving the directory, nothing created.
    elsewhere = project.root.parent / "elsewhere.md"
    index.symlink_to(elsewhere)
    capsys.readouterr()
    assert _init(project) == 1
    assert "must name a page inside" in capsys.readouterr().err
    assert not elsewhere.exists()
    # Inside it, but dangling: `exists()` is False for the link, which is how
    # the stub used to be written through it.
    index.unlink()
    gone = project.root / "docs" / "blueprints" / "gone.md"
    index.symlink_to(gone)
    assert _init(project) == 1
    assert "does not exist" in capsys.readouterr().err
    assert not gone.exists()


def test_an_index_linked_out_of_the_directory_is_flagged(project, capsys):
    """Validation reads the spelling, which is fine; the link takes it elsewhere."""
    assert _init(project) == 0
    index = project.root / "docs" / "blueprints" / "index.md"
    index.unlink()
    outside = project.root / "OUTSIDE.md"
    outside.write_text("# outside\n", encoding="utf-8")
    index.symlink_to(outside)
    capsys.readouterr()
    assert main(["--config", str(project.path), "blueprint", "list"]) == 0
    assert "so not the declared page" in capsys.readouterr().out
    main(["--config", str(project.path), "doctor", "--skip-smoke"])
    assert "resolves outside" in capsys.readouterr().out
    # And `init` will not adopt it either.
    assert _init(project) == 1


def test_a_file_where_the_dir_goes_is_refused_before_anything_is_written(project, capsys):
    """This used to write [blueprints], then crash in mkdir with a traceback.

    The section, once written, made the re-run ignore a corrected --dir, so the
    project was stuck with a layout it never got.
    """
    (project.root / "README.md").write_text("hi\n", encoding="utf-8")
    before = project.path.read_text(encoding="utf-8")
    assert _init(project, "--dir", "README.md") == 1
    assert "is a file" in capsys.readouterr().err
    assert project.path.read_text(encoding="utf-8") == before
    assert _init(project, "--dir", "docs/bp") == 0
    assert load(project.path).blueprints.dir == "docs/bp"


def test_a_file_in_the_middle_of_the_dir_path_is_refused(project, capsys):
    (project.root / "docs").mkdir(exist_ok=True)
    (project.root / "docs" / "blocker").write_text("x\n", encoding="utf-8")
    assert _init(project, "--dir", "docs/blocker/bp") == 1
    assert "is a file" in capsys.readouterr().err
    assert load(project.path).blueprints.declared is False


def test_a_dir_name_that_looks_like_a_placeholder_is_kept(project, capsys):
    """Chained replacements rewrote `__INDEX__` inside the directory name."""
    assert _init(project, "--dir", "x__INDEX__y") == 0
    assert load(project.path).blueprints.dir == "x__INDEX__y"
    assert (project.root / "x__INDEX__y" / "index.md").is_file()


def test_a_rerun_with_a_broken_index_does_not_report_success(project, capsys):
    """It said "nothing to do — already set up" and exited 0 while doctor failed."""
    assert _init(project) == 0
    index = project.root / "docs" / "blueprints" / "index.md"
    index.unlink()
    index.mkdir()
    capsys.readouterr()
    assert _init(project) == 1
    captured = capsys.readouterr()
    assert "nothing to do" not in captured.out
    assert "is a directory" in captured.err


@pytest.mark.parametrize("index", ["index.md", "index.html"])
def test_a_new_index_gets_the_mode_any_new_file_there_gets(project, index):
    """Writes by rename create a temp file readable by its owner only.

    That is right for replacing a file (its old mode is copied over), wrong
    for a page that is new: a teammate or a web server could not read it.
    """
    import stat

    assert _init(project, "--index", index) == 0
    directory = project.root / "docs" / "blueprints"
    probe = directory / "probe.txt"
    probe.write_text("x\n", encoding="utf-8")
    expected = stat.S_IMODE(probe.stat().st_mode)
    assert stat.S_IMODE((directory / index).stat().st_mode) == expected


def test_an_html_index_gets_an_html_page(project, capsys):
    assert _init(project, "--index", "index.html") == 0
    page = (project.root / "docs" / "blueprints" / "index.html").read_text(encoding="utf-8")
    assert page.startswith("<!doctype html>")
    assert "# Blueprints" not in page
    # The legend names the marks; it must not be counted as a pending item.
    config = load(project.path)
    assert blueprints.roll_up(config, blueprints.status(config)).count == 0
    capsys.readouterr()
    assert main(["--config", str(project.path), "doctor", "--skip-smoke"]) == 0


def test_digest_says_when_a_freshly_enabled_index_is_broken(project, capsys):
    """With no files declared the digest section is silent — except for this."""
    assert _init(project) == 0
    capsys.readouterr()
    assert main(["--config", str(project.path), "digest", "--seat", "alpha"]) == 0
    healthy = capsys.readouterr().out
    assert "one page to read" not in healthy
    index = project.root / "docs" / "blueprints" / "index.md"
    index.unlink()
    index.mkdir()
    assert main(["--config", str(project.path), "digest", "--seat", "alpha"]) == 0
    assert "not a page" in capsys.readouterr().out


def test_the_evidence_promise_is_conditional_on_declaring_evidence():
    """The prose said doctor checks cited paths; by default nothing declares them."""
    from seatkit import presets

    for preset in presets.AVAILABLE:
        text = presets.read(preset, "blueprint-instructions.md")
        assert "[blueprints.evidence]" in text, preset


def test_a_linked_charter_is_appended_at_its_target_and_stays_a_link(project, capsys):
    """Writes go by rename now, and a rename onto a link replaces the link.

    So the target is resolved first: a deliberately shared charter gets the
    prose, the link survives, the file keeps its mode, and the run says where
    the text went.
    """
    import os
    import stat

    real = project.root.parent / "shared-charter.md"
    charter = project.root / ".seatkit" / "charter.md"
    real.write_text(charter.read_text(encoding="utf-8"), encoding="utf-8")
    os.chmod(real, 0o640)
    charter.unlink()
    charter.symlink_to(real)
    config_mode = stat.S_IMODE(project.path.stat().st_mode)

    assert _init(project) == 0
    out = capsys.readouterr().out
    assert charter.is_symlink()
    assert presets_marker() in real.read_text(encoding="utf-8")
    assert stat.S_IMODE(real.stat().st_mode) == 0o640
    assert stat.S_IMODE(project.path.stat().st_mode) == config_mode
    assert f"blueprint discipline appended to {real}" in out
    # No temp files left beside anything that was written.
    leftovers = [p for p in project.root.rglob("*.tmp")] + list(real.parent.glob("*.tmp"))
    assert leftovers == []
