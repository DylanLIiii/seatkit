from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from seatkit import assignments, ledger
from seatkit.assignments import AssignmentError
from seatkit.config import Report
from seatkit.store import assignments_path

FIELDS = {"hypothesis": "h", "setup": "s", "baseline": "b", "result": "r", "decision": "d"}


def _full_report(brief: dict) -> str:
    return assignments.compose(brief["required"], {name: "filled in" for name in brief["required"]})


def _brief(config, **kwargs):
    kwargs.setdefault("seat", "alpha")
    kwargs.setdefault("title", "Tune the sampler")
    return assignments.create(config, **kwargs)


def test_a_brief_snapshots_the_bar_so_a_later_config_edit_cannot_move_it(project):
    brief = _brief(project, checks=[{"name": "t", "command": "true"}])
    assert brief["required"] == list(project.report.required)

    # The config changes after the work was handed out.
    moved = replace(project, report=Report(required=("something", "else")))
    assert assignments.missing_fields(_full_report(brief), brief["required"]) == ()
    # The brief still demands what it demanded, not what the config now says.
    assert assignments.show(moved, brief["id"])["required"] == brief["required"]


def test_report_is_refused_when_a_required_field_is_missing(project):
    brief = _brief(project)
    with pytest.raises(AssignmentError) as exc:
        assignments.deliver(project, brief["id"], "## hypothesis\n\nonly this one\n")
    assert "setup" in str(exc.value)
    # Nothing was written and nothing moved.
    assert not Path(brief["report_path"]).exists()
    assert assignments.show(project, brief["id"])["status"] == assignments.OPEN


def test_a_heading_with_nothing_under_it_counts_as_missing(project):
    brief = _brief(project)
    text = "\n".join(f"## {name}\n" for name in brief["required"])
    with pytest.raises(AssignmentError):
        assignments.deliver(project, brief["id"], text)


def test_a_heading_inside_a_fenced_block_is_not_a_section(project):
    text = "## hypothesis\n\n```\n## setup\nnot a heading\n```\n"
    assert assignments.missing_fields(text, ["hypothesis", "setup"]) == ("setup",)


def test_field_names_match_across_case_spaces_and_underscores(project):
    text = "## Accept Check\n\nrun the suite\n"
    assert assignments.missing_fields(text, ["accept_check"]) == ()


def test_cjk_required_fields_work(project):
    brief = _brief(project, required=["范围", "证据"])
    delivery = assignments.deliver(
        project, brief["id"], "## 范围\n\n只有采样器\n\n## 证据\n\n日志在 store 里\n"
    )
    assert delivery.brief["status"] == assignments.REPORTED


def test_report_lands_at_the_declared_path_and_marks_the_brief_reported(project):
    brief = _brief(project)
    delivery = assignments.deliver(project, brief["id"], _full_report(brief))
    assert delivery.path == Path(brief["report_path"])
    assert delivery.path.is_file()
    assert delivery.brief["status"] == assignments.REPORTED
    assert delivery.brief["attempts"] == 1


def test_a_second_delivery_keeps_the_first_as_evidence(project):
    brief = _brief(project)
    assignments.deliver(project, brief["id"], _full_report(brief))
    again = assignments.deliver(project, brief["id"], _full_report(brief) + "\nsecond go\n")
    assert again.rotated_to is not None and again.rotated_to.is_file()
    assert again.rotated_to.name.endswith(".v1.md")
    assert again.brief["attempts"] == 2


def test_report_refuses_when_the_seat_does_not_match(project):
    brief = _brief(project)
    with pytest.raises(AssignmentError) as exc:
        assignments.deliver(project, brief["id"], _full_report(brief), seat="beta")
    assert "alpha" in str(exc.value)


def test_accept_runs_the_declared_checks(project):
    brief = _brief(project, checks=[{"name": "ok", "command": "true"}])
    assignments.deliver(project, brief["id"], _full_report(brief))
    outcome = assignments.accept(project, brief["id"])
    assert outcome.ok and outcome.brief["status"] == assignments.ACCEPTED
    assert [c.name for c in outcome.checks] == ["ok"]


def test_a_failing_check_rejects_and_the_seat_can_deliver_again(project):
    brief = _brief(project, checks=[{"name": "no", "command": "exit 7"}])
    assignments.deliver(project, brief["id"], _full_report(brief))
    outcome = assignments.accept(project, brief["id"])
    assert not outcome.ok
    assert outcome.checks[0].exit_code == 7
    assert outcome.brief["status"] == assignments.REJECTED
    # Rejected is not terminal: the seat delivers again.
    assert assignments.deliver(project, brief["id"], _full_report(brief)).brief["status"] == (
        assignments.REPORTED
    )


def test_a_check_runs_in_the_project_root(project):
    brief = _brief(project, checks=[{"name": "cwd", "command": "test -f .seatkit/seatkit.toml"}])
    assignments.deliver(project, brief["id"], _full_report(brief))
    assert assignments.accept(project, brief["id"]).ok


def test_a_check_that_hangs_is_a_failure_not_a_hang(project):
    brief = _brief(project, checks=[{"name": "slow", "command": "sleep 5"}], check_timeout=1)
    assignments.deliver(project, brief["id"], _full_report(brief))
    outcome = assignments.accept(project, brief["id"])
    assert not outcome.ok and outcome.checks[0].timed_out


def test_accept_refuses_a_brief_with_no_report(project):
    brief = _brief(project)
    with pytest.raises(AssignmentError) as exc:
        assignments.accept(project, brief["id"])
    assert "no report" in str(exc.value)


def test_force_needs_a_reason_and_records_what_it_overrode(project):
    brief = _brief(project, checks=[{"name": "no", "command": "false"}])
    assignments.deliver(project, brief["id"], _full_report(brief))
    with pytest.raises(AssignmentError):
        assignments.accept(project, brief["id"], force=True)
    outcome = assignments.accept(project, brief["id"], force=True, reason="checked by hand")
    assert outcome.ok and outcome.forced
    record = assignments.acceptances(project, brief["id"])[-1]
    assert record["forced"] is True
    assert record["passed_on_its_own"] is False
    assert record["checks"][0]["ok"] is False
    assert record["reason"] == "checked by hand"


def test_an_accepted_brief_cannot_be_decided_twice(project):
    brief = _brief(project)
    assignments.deliver(project, brief["id"], _full_report(brief))
    assignments.accept(project, brief["id"])
    with pytest.raises(AssignmentError) as exc:
        assignments.accept(project, brief["id"])
    assert "already accepted" in str(exc.value)


def test_a_missing_report_file_cannot_be_accepted_quietly(project):
    brief = _brief(project)
    assignments.deliver(project, brief["id"], _full_report(brief))
    Path(brief["report_path"]).unlink()
    outcome = assignments.accept(project, brief["id"])
    assert not outcome.ok and outcome.missing


def test_a_hostile_title_cannot_escape_the_store(project):
    brief = _brief(project, title="../../../etc/passwd and more")
    path = Path(brief["report_path"])
    assert project.store.resolve() in path.resolve().parents
    assert ".." not in str(path)


def test_a_template_pointing_outside_the_store_is_refused(project):
    moved = replace(project, report=Report(path_template="/tmp/{slug}.md"))
    with pytest.raises(AssignmentError) as exc:
        assignments.report_path(moved, seat="alpha", slug="x", brief_id="abc123")
    assert "outside" in str(exc.value)


def test_an_unknown_placeholder_in_the_template_says_so(project):
    moved = replace(project, report=Report(path_template="{store}/{nope}.md"))
    with pytest.raises(AssignmentError) as exc:
        assignments.report_path(moved, seat="alpha", slug="x", brief_id="abc123")
    assert "nope" in str(exc.value)


def test_cancelling_needs_a_reason_and_closes_the_brief(project):
    brief = _brief(project)
    with pytest.raises(AssignmentError):
        assignments.cancel(project, brief["id"], "  ")
    record = assignments.cancel(project, brief["id"], "superseded")
    assert record["status"] == assignments.CANCELLED
    with pytest.raises(AssignmentError):
        assignments.deliver(project, brief["id"], _full_report(brief))


def test_an_unknown_brief_id_lists_what_is_known(project):
    brief = _brief(project)
    with pytest.raises(AssignmentError) as exc:
        assignments.show(project, "zzzzzz")
    assert brief["id"] in str(exc.value)


def test_an_unknown_seat_is_refused_before_a_brief_exists(project):
    with pytest.raises(Exception):
        _brief(project, seat="nobody")
    assert not assignments_path(project).exists()


def test_the_handout_tells_the_seat_the_bar_and_the_exact_command(project):
    brief = _brief(project, checks=[{"name": "tests", "command": "pytest -q"}], due="2026-12-12")
    text = assignments.handout(project, brief)
    assert brief["id"] in text and "pytest -q" in text
    assert brief["report_path"] in text
    for name in brief["required"]:
        assert name in text


def test_the_ledger_entry_is_a_pointer_not_the_whole_brief(project):
    body = "x" * 5000
    brief = _brief(project, body=body)
    entry = ledger.append(
        project,
        kind="brief",
        text=f"brief {brief['id']} → {brief['seat']}: {brief['title']}",
        seat=brief["seat"],
        refs=[brief["id"]],
    ).entry
    assert body not in json.dumps(entry)
    assert brief["id"] in entry["text"]


def test_two_briefs_with_one_title_do_not_share_a_report_path(project):
    """The default template is date + slug: the second must not rotate the first."""
    first = _brief(project)
    second = _brief(project)
    assert first["report_path"] != second["report_path"]
    assert second["id"] in second["report_path"]

    assignments.deliver(project, first["id"], _full_report(first))
    kept = Path(first["report_path"]).read_text(encoding="utf-8")
    delivery = assignments.deliver(project, second["id"], _full_report(second) + "\nsecond\n")
    assert delivery.rotated_to is None
    assert Path(first["report_path"]).read_text(encoding="utf-8") == kept


def test_reporting_against_an_accepted_brief_leaves_the_evidence_alone(project):
    brief = _brief(project)
    assignments.deliver(project, brief["id"], _full_report(brief))
    assignments.accept(project, brief["id"])
    accepted = Path(brief["report_path"]).read_text(encoding="utf-8")

    with pytest.raises(AssignmentError) as exc:
        assignments.deliver(project, brief["id"], _full_report(brief) + "\nsneaked in\n")
    assert "accepted" in str(exc.value)
    # Refused before anything was written: no displaced file, no rotation.
    assert Path(brief["report_path"]).read_text(encoding="utf-8") == accepted
    assert list(Path(brief["report_path"]).parent.glob("*.v1.md")) == []


def test_reporting_against_a_cancelled_brief_writes_nothing(project):
    brief = _brief(project)
    assignments.cancel(project, brief["id"], "superseded")
    with pytest.raises(AssignmentError):
        assignments.deliver(project, brief["id"], _full_report(brief))
    assert not Path(brief["report_path"]).exists()
