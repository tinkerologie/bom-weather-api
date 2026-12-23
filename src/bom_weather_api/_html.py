"""Internal HTML-to-plain-text extraction helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from html.parser import HTMLParser
import re
from typing import Any

_SPACE_RE = re.compile(r"[ \t\r\f\v]+")
_RAW_HTML_TAG_RE = re.compile(r"<(?:[!?]|/?[A-Za-z])")
_MAX_LIST_DEPTH = 32
_SKIP_HTML_TAGS = frozenset({"script", "style", "svg", "template", "noscript"})
_LIST_HTML_TAGS = frozenset({"ul", "ol"})
_BLOCK_HTML_TAGS = frozenset(
    {
        "article",
        "blockquote",
        "div",
        "footer",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "p",
        "section",
        "tr",
    }
)
_LINE_HTML_TAGS = frozenset({"br", "td", "th"})


@dataclass(slots=True)
class _ListState:
    ordered: bool
    reversed: bool = False
    start: int | None = None
    has_items: bool = False
    items: list[tuple[int, str, int | None]] = field(default_factory=list)


def _parse_html_int(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value.strip())
    except ValueError:
        return None


class _HtmlTextExtractor(HTMLParser):
    """Extract plain text from HTML fragments while ignoring active elements."""

    def __init__(self, *, collect_links: bool = False) -> None:
        super().__init__(convert_charrefs=True)
        self._collect_links = collect_links
        self.links: list[str] = []
        self._lines: list[str] = []
        self._current: list[str] = []
        self._skip_stack: list[str] = []
        self._list_stack: list[_ListState] = []
        self._list_overflow = 0
        self._pending_item: tuple[_ListState, str, int | None] | None = None

    def _flush_line(self) -> bool:
        if not self._current:
            return False
        raw = _SPACE_RE.sub(" ", "".join(self._current).replace("\xa0", " ")).strip()
        self._current.clear()
        if not raw:
            return False
        if self._pending_item is not None:
            state, indent, explicit_value = self._pending_item
            self._pending_item = None
            state.has_items = True
            if state.ordered:
                state.items.append((len(self._lines), indent, explicit_value))
                self._lines.append(raw)
            else:
                self._lines.append(f"{indent}• {raw}")
        else:
            self._lines.append(raw)
        return True

    def _add_blank_line(self) -> None:
        if self._lines and self._lines[-1] != "":
            self._lines.append("")

    def _trim_trailing_blank(self) -> None:
        if self._lines and self._lines[-1] == "":
            self._lines.pop()

    def _break_paragraph(self) -> None:
        self._flush_line()
        if self._pending_item is None:
            self._add_blank_line()

    def _finalize_list(self, state: _ListState) -> None:
        if not state.ordered:
            return
        step = -1 if state.reversed else 1
        if state.start is not None:
            current = state.start
        elif state.reversed:
            current = len(state.items)
        else:
            current = 1
        for line_idx, indent, explicit_value in state.items:
            if explicit_value is not None:
                current = explicit_value
            self._lines[line_idx] = f"{indent}{current}. {self._lines[line_idx]}"
            current += step

    def _start_list(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if not self._list_stack:
            self._break_paragraph()
        else:
            self._flush_line()
            if self._list_stack[-1].has_items:
                self._trim_trailing_blank()
        if len(self._list_stack) >= _MAX_LIST_DEPTH:
            self._list_overflow += 1
            return
        if tag == "ol":
            attr_map = dict(attrs)
            state = _ListState(
                ordered=True,
                reversed="reversed" in attr_map,
                start=_parse_html_int(attr_map.get("start")),
            )
        else:
            state = _ListState(ordered=False)
        self._list_stack.append(state)

    def _start_list_item(self, attrs: list[tuple[str, str | None]]) -> None:
        if not self._list_stack:
            self._break_paragraph()
            return
        self._flush_line()
        state = self._list_stack[-1]
        if state.has_items:
            self._trim_trailing_blank()
        indent = "  " * (len(self._list_stack) - 1)
        explicit_value = (
            _parse_html_int(dict(attrs).get("value")) if state.ordered else None
        )
        self._pending_item = (state, indent, explicit_value)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_HTML_TAGS:
            self._skip_stack.append(tag)
            return
        if self._skip_stack:
            return
        if tag in _LIST_HTML_TAGS:
            self._start_list(tag, attrs)
        elif tag == "li":
            self._start_list_item(attrs)
        elif tag in _BLOCK_HTML_TAGS:
            self._break_paragraph()
        elif tag in _LINE_HTML_TAGS:
            self._flush_line()
        elif tag == "a" and self._collect_links:
            href = dict(attrs).get("href")
            if href is not None:
                self.links.append(href.strip())

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_HTML_TAGS:
            if self._skip_stack and self._skip_stack[-1] == tag:
                self._skip_stack.pop()
            return
        if self._skip_stack:
            return
        if tag in _LIST_HTML_TAGS:
            self._flush_line()
            self._pending_item = None
            if self._list_overflow:
                self._list_overflow -= 1
            elif self._list_stack:
                self._finalize_list(self._list_stack.pop())
                if not self._list_stack:
                    self._break_paragraph()
        elif tag == "li":
            if self._list_stack:
                self._flush_line()
                self._pending_item = None
            else:
                self._break_paragraph()
        elif tag in _BLOCK_HTML_TAGS:
            self._break_paragraph()

    def handle_data(self, data: str) -> None:
        if self._skip_stack:
            return
        chunks = data.split("\n")
        self._current.append(chunks[0])
        if len(chunks) == 1:
            return
        for chunk in chunks[1:]:
            if not self._flush_line() and not self._list_stack:
                self._add_blank_line()
            self._current.append(chunk)

    def text(self) -> str:
        self._flush_line()
        while self._list_stack:
            self._finalize_list(self._list_stack.pop())
        self._trim_trailing_blank()
        return "\n".join(self._lines)


def _extract_html(
    value: Any, *, single_line: bool = False, collect_links: bool = False
) -> tuple[str | None, list[str]]:
    if not isinstance(value, str):
        return None, []
    parser = _HtmlTextExtractor(collect_links=collect_links)
    try:
        parser.feed(value)
        parser.close()
    except AssertionError:
        return None, []
    text = parser.text()
    if not text or _RAW_HTML_TAG_RE.search(text):
        return None, []
    if single_line:
        text = " ".join(text.split())
    return text, parser.links


def strip_html(value: Any, *, single_line: bool = False) -> str | None:
    """Convert a BoM HTML fragment to plain text, keeping paragraph breaks."""
    text, _ = _extract_html(value, single_line=single_line)
    return text
