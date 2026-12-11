"""The tiny CSS subset. The counts here are the whole point of the module."""

from __future__ import annotations

import pytest

from seatkit.selector import SelectorError, count, parse

# Shaped like a real index page: a header row in <thead>, body rows in <tbody>,
# and a second table that must not be counted. Rows are not closed explicitly,
# because real pages do that and it is what breaks a naive depth counter.
PAGE = """
<!doctype html>
<html><body>
  <table id="other-table">
    <thead><tr><th>h</th></tr></thead>
    <tbody>
      <tr><td>not mine</td>
      <tr><td>not mine either</td>
    </tbody>
  </table>
  <div class="filter-pills" id="pending-filters"><span>all (3)</span></div>
  <table id="pending-table">
    <thead><tr><th>domain</th><th>question</th></tr></thead>
    <tbody>
      <tr data-domain="a"><td>one</td><td>x</td>
      <tr data-domain="b"><td>two</td><td>y</td>
      <tr data-domain="c"><td>three</td><td>z</td>
    </tbody>
  </table>
</body></html>
"""


def test_counts_only_the_rows_of_the_named_table():
    assert count(PAGE, "#pending-table tbody tr") == 3


def test_forgetting_tbody_counts_the_header_row_too():
    """Documents the trap: the header row is a <tr> as well, so this is 4, not 3."""
    assert count(PAGE, "#pending-table tr") == 4


def test_id_alone_matches_one_element():
    assert count(PAGE, "#pending-filters") == 1


def test_descendant_chain_skips_intermediate_elements():
    assert count(PAGE, "#pending-table td") == 6


def test_class_selector():
    assert count(PAGE, ".filter-pills span") == 1
    assert count(PAGE, "div.filter-pills") == 1


def test_a_selector_that_matches_nothing_is_zero_not_an_error():
    assert count(PAGE, "#nope tr") == 0


def test_implicit_row_closing_does_not_nest_rows():
    """Unclosed <tr> are siblings, so `tr tr` must be 0, not 2."""
    assert count(PAGE, "#pending-table tbody tr tr") == 0


def test_void_elements_do_not_hold_the_stack_open():
    html = "<div id='d'><img src='x'><br><input><p>after</p></div>"
    assert count(html, "#d p") == 1
    assert count(html, "#d img") == 1
    assert count(html, "#d img p") == 0


def test_self_closing_tag_is_counted_once():
    assert count("<div id='d'><img src='x'/></div>", "#d img") == 1


def test_stray_end_tag_does_not_unwind_the_document():
    html = "<div id='d'></span><p>still inside</p></div>"
    assert count(html, "#d p") == 1


def test_list_items_do_not_nest():
    html = "<ul id='l'><li>a<li>b<li>c</ul>"
    assert count(html, "#l li") == 3
    assert count(html, "#l li li") == 0


def test_block_tag_closes_an_open_paragraph():
    html = "<div id='d'><p>one<div><p>two</div></div>"
    assert count(html, "#d p") == 2
    assert count(html, "#d p p") == 0


@pytest.mark.parametrize(
    "selector",
    [
        "#a > b",
        "#a + b",
        "#a ~ b",
        "a, b",
        "#a:first-child",
        "tr[data-domain]",
        "*",
        "#a::before",
    ],
)
def test_unsupported_syntax_raises_rather_than_matching_nothing(selector):
    """A typo must not read as "0 pending"."""
    with pytest.raises(SelectorError):
        parse(selector)


def test_empty_selector_raises():
    with pytest.raises(SelectorError):
        parse("   ")


def test_two_ids_in_one_simple_selector_raises():
    with pytest.raises(SelectorError):
        parse("#a#b")


def test_error_message_names_what_is_supported():
    with pytest.raises(SelectorError) as caught:
        parse("#a > b")
    assert "child combinator" in str(caught.value)
    assert "#pending-table tbody tr" in str(caught.value)


def test_parse_lowercases_tag_names():
    chain = parse("#T TBODY TR")
    assert [simple.tag for simple in chain] == [None, "tbody", "tr"]
    assert chain[0].ident == "T"
