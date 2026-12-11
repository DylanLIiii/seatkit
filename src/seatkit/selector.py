"""A deliberately tiny CSS subset, enough to count elements on a page.

seatkit has no runtime dependencies, so this is stdlib `html.parser` plus an
element stack rather than a real selector engine. It supports exactly what
counting a table's rows needs:

    #pending-table tbody tr
    table.pending tbody tr
    #index li

That is a tag name, `#id`, `.class`, and the descendant combinator (a space).
Anything else — `>`, `+`, `~`, `:nth-child`, `[attr=x]`, a `,` list — raises
`SelectorError` instead of matching nothing, because a selector that silently
counts zero would make a number look authoritative while being wrong. The
caller is expected to treat that as a config error.

Why a stack and not a regex: `#pending-table tbody tr` has to distinguish rows
inside one table from rows inside another, and the header row in `<thead>` from
the body rows. That needs ancestry, so it needs the open-element stack —
including the implicit closes (`<tr>` ends the previous `<tr>`) that real HTML
relies on and that would otherwise make the stack drift deeper and deeper.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser

# Elements that never have content, so they never stay on the stack.
VOID = frozenset(
    "area base br col embed hr img input link meta param source track wbr".split()
)

# A new tag of the key implicitly closes any open element in the value set.
# Without this, `<tr>…<tr>…` would nest instead of being siblings and a
# descendant count would still be right while the depth was nonsense.
_IMPLICIT_CLOSE = {
    "li": {"li"},
    "dt": {"dt", "dd"},
    "dd": {"dt", "dd"},
    "option": {"option"},
    "optgroup": {"option", "optgroup"},
    "tr": {"td", "th", "tr"},
    "td": {"td", "th"},
    "th": {"td", "th"},
    "thead": {"td", "th", "tr", "thead", "tbody", "tfoot"},
    "tbody": {"td", "th", "tr", "thead", "tbody", "tfoot"},
    "tfoot": {"td", "th", "tr", "thead", "tbody", "tfoot"},
    "p": {"p"},
}

# A block-level start tag also closes an open `<p>`.
_CLOSES_P = frozenset(
    """address article aside blockquote details div dl fieldset figcaption figure
    footer form h1 h2 h3 h4 h5 h6 header hr main nav ol p pre section table ul""".split()
)

_SIMPLE = re.compile(r"^(?P<tag>[A-Za-z][A-Za-z0-9-]*)?(?P<rest>(?:[#.][A-Za-z0-9_-]+)*)$")
_UNSUPPORTED = {
    ">": "child combinator",
    "+": "adjacent sibling combinator",
    "~": "general sibling combinator",
    ",": "selector list",
    ":": "pseudo-class or pseudo-element",
    "[": "attribute selector",
    "*": "universal selector",
}


class SelectorError(Exception):
    """The selector uses syntax this subset does not implement."""


@dataclass(frozen=True)
class Simple:
    tag: str | None = None
    ident: str | None = None
    classes: frozenset[str] = frozenset()

    def matches(self, element: Element) -> bool:
        if self.tag is not None and self.tag != element.tag:
            return False
        if self.ident is not None and self.ident != element.ident:
            return False
        return self.classes <= element.classes


@dataclass(frozen=True)
class Element:
    tag: str
    ident: str | None
    classes: frozenset[str]


def parse(selector: str) -> tuple[Simple, ...]:
    """Parse a descendant-only selector chain, or raise SelectorError."""
    text = selector.strip()
    if not text:
        raise SelectorError("the selector is empty")
    for char, what in _UNSUPPORTED.items():
        if char in text:
            raise SelectorError(
                f"{selector!r} uses a {what} ({char!r}), which this subset does not support. "
                "Supported: a tag name, #id, .class, and spaces for descendants, "
                "for example '#pending-table tbody tr'."
            )
    chain: list[Simple] = []
    for part in text.split():
        match = _SIMPLE.match(part)
        if not match:
            raise SelectorError(
                f"{selector!r}: cannot read {part!r} as a tag name, #id or .class"
            )
        tag = match.group("tag")
        ident: str | None = None
        classes: set[str] = set()
        for token in re.findall(r"[#.][A-Za-z0-9_-]+", match.group("rest")):
            if token[0] == "#":
                if ident is not None:
                    raise SelectorError(f"{selector!r}: {part!r} names two ids")
                ident = token[1:]
            else:
                classes.add(token[1:])
        if tag is None and ident is None and not classes:
            raise SelectorError(f"{selector!r}: {part!r} selects nothing")
        chain.append(Simple(tag=tag.lower() if tag else None, ident=ident, classes=frozenset(classes)))
    return tuple(chain)


class _Counter(HTMLParser):
    def __init__(self, chain: tuple[Simple, ...]) -> None:
        super().__init__(convert_charrefs=True)
        self.chain = chain
        self.stack: list[Element] = []
        self.count = 0

    # --- stack maintenance ---

    def _open(self, tag: str, attrs: list[tuple[str, str | None]]) -> Element:
        if tag in _CLOSES_P and self.stack and self.stack[-1].tag == "p":
            self.stack.pop()
        closes = _IMPLICIT_CLOSE.get(tag, frozenset())
        while self.stack and self.stack[-1].tag in closes:
            self.stack.pop()
        ident = None
        classes: set[str] = set()
        for name, value in attrs:
            if value is None:
                continue
            if name == "id":
                ident = value.strip()
            elif name == "class":
                classes.update(value.split())
        return Element(tag=tag, ident=ident, classes=frozenset(classes))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        element = self._open(tag, attrs)
        self.stack.append(element)
        if self._matches():
            self.count += 1
        if tag in VOID:
            self.stack.pop()

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        element = self._open(tag, attrs)
        self.stack.append(element)
        if self._matches():
            self.count += 1
        self.stack.pop()

    def handle_endtag(self, tag: str) -> None:
        if tag in VOID:
            return
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return
        # A stray close tag with nothing open: ignore it rather than unwind the
        # whole document, which is what a browser does too.

    # --- matching ---

    def _matches(self) -> bool:
        if not self.stack or not self.chain[-1].matches(self.stack[-1]):
            return False
        # Descendant combinators only, so matching the remaining selectors
        # greedily from the nearest ancestor outwards is exact.
        remaining = list(reversed(self.chain[:-1]))
        index = 0
        for element in reversed(self.stack[:-1]):
            if index >= len(remaining):
                break
            if remaining[index].matches(element):
                index += 1
        return index == len(remaining)


def count(html_text: str, selector: str) -> int:
    """How many elements in `html_text` the selector matches."""
    counter = _Counter(parse(selector))
    counter.feed(html_text)
    counter.close()
    return counter.count
