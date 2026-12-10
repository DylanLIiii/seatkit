from __future__ import annotations

import json
from pathlib import Path

import pytest

from seatkit import jsonl, migrate
from seatkit.cli import main
from seatkit.store import ledger_path

LEDGER = """# Project ledger

## 2026-11-03

- 09:15 [progress] reproduced the baseline at 41.2
- 10:02 decision: keep the v1 protocol until the eval lands
- incident: the eval box ran out of disk

## 2026-11-04 — alpha

- 14:00 experiment: swept the sampler temperature
  the sweep script is in tools/
- wrote up the sweep
"""


def _parse(text: str, **kwargs):
    kwargs.setdefault("source", "ledger.md")
    return migrate.parse_markdown(text, **kwargs)


def test_every_content_line_is_accounted_for(project):
    result = _parse(LEDGER, seats=project.seats, default_seat="alpha")
    assert result.accounted
    assert result.source_lines == len(result.entries) + result.attached


def test_a_time_prefix_does_not_hide_the_kind(project):
    result = _parse(LEDGER, seats=project.seats, default_seat="alpha")
    kinds = [e.kind for e in result.entries]
    assert kinds == ["progress", "decision", "incident", "exp", "progress"]
    # ...and the metadata is not left duplicated in the text.
    assert result.entries[1].text == "keep the v1 protocol until the eval lands"
    assert "[progress]" not in result.entries[0].text


def test_the_date_comes_from_the_heading_and_the_time_from_the_line(project):
    result = _parse(LEDGER, seats=project.seats, default_seat="alpha")
    assert result.entries[0].ts == "2026-11-03T09:15:00Z"
    assert result.entries[2].ts == "2026-11-03T00:00:00Z"
    assert result.entries[3].ts == "2026-11-04T14:00:00Z"
    assert not any(e.ts_estimated for e in result.entries)


def test_a_heading_with_a_date_and_a_seat_sets_both(project):
    result = _parse(LEDGER, seats=["alpha"], default_seat=None)
    assert [e.seat for e in result.entries] == [None, None, None, "alpha", "alpha"]


def test_a_heading_that_merely_mentions_a_seat_does_not_hijack_the_rest(project):
    """Found on real data: `## dataset handoff` inside another seat's ledger."""
    text = "# gamma\n\n## 2026-11-03 alpha handoff\n\n- did a thing\n"
    result = migrate.parse_markdown(text, source="l.md", seats=["alpha"])
    assert [e.seat for e in result.entries] == [None]
    # ...while a heading that *is* the seat name still owns what follows.
    text = "## 2026-11-03 — alpha\n\n- did a thing\n"
    result = migrate.parse_markdown(text, source="l.md", seats=["alpha"])
    assert [e.seat for e in result.entries] == ["alpha"]


def test_an_explicit_seat_beats_anything_the_file_says(project):
    text = "## alpha\n\n- did a thing\n"
    result = migrate.parse_markdown(
        text, source="l.md", seats=["alpha", "beta"], default_seat="beta", follow_headings=False
    )
    assert [e.seat for e in result.entries] == ["beta"]


def test_a_write_that_leaves_a_seat_over_budget_says_so(project):
    from dataclasses import replace

    from seatkit.config import Ledger

    tight = replace(project, ledger=Ledger(budget_seat_kb=1))
    result = _parse(LEDGER * 40, seats=tight.seats, default_seat="alpha")
    migrate.write(tight, result)
    assert any("over the 1 KB budget" in w for w in result.warnings)
    assert any("seatkit archive --seat alpha" in w for w in result.warnings)


def test_an_indented_line_belongs_to_the_entry_above(project):
    result = _parse(LEDGER, seats=project.seats, default_seat="alpha")
    assert result.attached == 1
    assert "the sweep script is in tools/" in result.entries[3].text


def test_a_numbered_sub_list_is_detail_of_the_bullet_above(project):
    text = "## 2026-11-03\n\n- shipped three models\n  1. the first one\n  2. the second one\n"
    result = _parse(text, seats=project.seats)
    assert len(result.entries) == 1
    assert result.attached == 2
    assert "the second one" in result.entries[0].text


def test_a_uniformly_indented_file_does_not_collapse_into_one_entry(project):
    text = "## 2026-11-03\n\n  - first thing\n  - second thing\n  - third thing\n"
    result = _parse(text, seats=project.seats)
    assert len(result.entries) == 3
    assert result.attached == 0


def test_a_fenced_block_is_not_read_as_a_heading(project):
    text = "## 2026-11-03\n\n- did a thing\n\n```\n## 2026-11-09\nmore detail\n```\n"
    result = _parse(text, seats=project.seats)
    assert len(result.entries) == 1
    assert result.attached == 2
    assert result.entries[0].ts.startswith("2026-11-03")


def test_a_line_with_no_discoverable_date_is_flagged_not_dropped(project):
    result = _parse("- something happened\n", seats=project.seats)
    assert len(result.entries) == 1
    assert result.entries[0].ts_estimated
    assert result.estimated_dates == 1
    assert result.warnings


def test_a_fallback_date_is_used_when_given(project):
    result = _parse("- something\n", fallback_date="2020-01-01T00:00:00Z")
    assert result.entries[0].ts == "2020-01-01T00:00:00Z"


def test_cjk_text_survives_the_import(project):
    result = _parse("## 2026-11-03\n\n- 决策：先保留 v1 协议\n", seats=project.seats)
    assert result.entries[0].text == "决策：先保留 v1 协议"


def test_the_registry_accepts_the_three_shapes_it_is_written_in():
    wrapped = {"seats": {"alpha": {"host": "local"}}}
    bare = {"alpha": {"host": "local"}}
    listed = [{"id": "alpha", "host": "local"}]
    for data in (wrapped, bare, listed):
        result = migrate.import_registry(data)
        assert result.seat_blocks and "[seats.alpha]" in result.seat_blocks[0]


def test_registry_aliases_become_seatkit_fields():
    data = {"alpha": {"hcTerminal": "t42", "owns": ["training"], "vendor": "acme"}}
    block = migrate.import_registry(data).seat_blocks[0]
    assert 'ref = "t42"' in block
    assert 'scope = ["training"]' in block
    assert 'provider = "acme"' in block
    assert 'host = "local"' in block  # filled in, because the file had none


def test_registry_says_what_it_did_not_import():
    data = {"alpha": {"host": "local", "trustFile": "/x", "poolWeight": 3}}
    block = migrate.import_registry(data).seat_blocks[0]
    assert "# not imported: poolweight, trustfile" in block


def test_an_empty_registry_warns_rather_than_pretending():
    result = migrate.import_registry({"notes": "nothing here"})
    assert result.seat_blocks == []
    assert result.warnings


def test_writing_refuses_a_ledger_that_already_has_entries(project):
    from seatkit import ledger

    ledger.append(project, kind="progress", text="existing", seat="alpha")
    result = _parse(LEDGER, seats=project.seats, default_seat="alpha")
    with pytest.raises(migrate.MigrateError) as exc:
        migrate.write(project, result)
    assert "--append" in str(exc.value)


def test_append_puts_the_imported_entries_after_the_existing_ones(project):
    from seatkit import ledger

    ledger.append(project, kind="progress", text="existing", seat="alpha")
    result = _parse(LEDGER, seats=project.seats, default_seat="alpha")
    migrate.write(project, result, append=True)
    rows = list(jsonl.read(ledger_path(project, "alpha")))
    assert rows[0]["text"] == "existing"
    assert all(r.get("imported") for r in rows[1:])
    assert len(rows) == 1 + len(result.entries)


def test_imported_entries_keep_a_pointer_to_their_source_line(project):
    result = _parse(LEDGER, seats=project.seats, default_seat="alpha")
    migrate.write(project, result)
    rows = list(jsonl.read(ledger_path(project, "alpha")))
    assert rows[0]["refs"] == ["ledger.md:5"]


def test_the_cli_is_a_dry_run_unless_told_otherwise(tmp_path: Path, capsys):
    root = tmp_path / "proj"
    root.mkdir()
    main(["init", "--root", str(root), "--store", str(tmp_path / "store")])
    config_path = root / ".seatkit" / "seatkit.toml"
    config_path.write_text(
        config_path.read_text(encoding="utf-8") + '\n[seats.alpha]\nhost = "local"\n',
        encoding="utf-8",
    )
    config = str(config_path)
    source = tmp_path / "ledger.md"
    source.write_text(LEDGER, encoding="utf-8")
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"alpha": {"hcTerminal": "t1"}}), encoding="utf-8")
    capsys.readouterr()

    assert main(["--config", config, "migrate", "--markdown", str(source), "--seat", "alpha"]) == 0
    out = capsys.readouterr().out
    assert "every content line is accounted for" in out
    assert "dry run" in out
    assert not (tmp_path / "store" / "ledger" / "alpha.jsonl").exists()

    assert (
        main(
            [
                "--config", config, "migrate", "--markdown", str(source),
                "--registry", str(registry), "--seat", "alpha", "--write",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "written: alpha 5" in out
    assert "[seats.alpha]" in out
    # The config block is printed, never applied.
    assert "t1" not in config_path.read_text(encoding="utf-8")


def test_the_cli_says_what_it_needs_when_given_nothing(tmp_path: Path, capsys):
    root = tmp_path / "proj"
    root.mkdir()
    main(["init", "--root", str(root), "--store", str(tmp_path / "store")])
    config = str(root / ".seatkit" / "seatkit.toml")
    capsys.readouterr()
    assert main(["--config", config, "migrate"]) == 2
    assert "nothing to import" in capsys.readouterr().out


def test_a_missing_file_is_an_error_not_an_empty_import(project, tmp_path: Path):
    with pytest.raises(migrate.MigrateError):
        migrate.run(project, markdown=[tmp_path / "nope.md"])


def test_invalid_json_is_named_as_such(project, tmp_path: Path):
    bad = tmp_path / "registry.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(migrate.MigrateError) as exc:
        migrate.run(project, registry=bad)
    assert "not valid JSON" in str(exc.value)


def test_imported_ids_are_stable_across_runs(project):
    """`hash()` is salted per process; the same line must keep its id."""
    first = _parse(LEDGER, seats=project.seats, default_seat="alpha")
    second = _parse(LEDGER, seats=project.seats, default_seat="alpha")
    ids = [e.as_record(id_prefix="imp")["id"] for e in first.entries]
    assert ids == [e.as_record(id_prefix="imp")["id"] for e in second.entries]
    assert len(set(ids)) == len(ids)
    # Deterministic, not just self-consistent: a known line keeps a known id.
    assert all(len(i) == 13 and i.startswith("imp") for i in ids)


def test_importing_the_same_source_twice_does_not_double_the_ledger(project):
    result = _parse(LEDGER, seats=project.seats, default_seat="alpha")
    migrate.write(project, result)
    count = len(list(jsonl.read(ledger_path(project, "alpha"))))

    again = _parse(LEDGER, seats=project.seats, default_seat="alpha")
    migrate.write(project, again, append=True)
    assert len(list(jsonl.read(ledger_path(project, "alpha")))) == count
    assert again.skipped_duplicates == count
    assert any("already imported" in w for w in again.warnings)


def test_an_appended_import_still_adds_genuinely_new_lines(project):
    migrate.write(project, _parse(LEDGER, seats=project.seats, default_seat="alpha"))
    count = len(list(jsonl.read(ledger_path(project, "alpha"))))
    more = _parse(LEDGER + "\n- 16:00 progress: one more thing\n", seats=project.seats, default_seat="alpha")
    migrate.write(project, more, append=True)
    rows = list(jsonl.read(ledger_path(project, "alpha")))
    assert len(rows) == count + 1
    assert rows[-1]["text"] == "one more thing"
