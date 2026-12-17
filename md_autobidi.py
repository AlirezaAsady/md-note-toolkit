# === WEIGHT_MODEL_V1:START ===
# BDI edge weights: three weights are used - 0, 0.5 and 1.
# NO WEIGHT (treated as space, dropped before scoring, never counted):
#     " ", a single "." , quote marks "'" / '"' when paired. On a fragment
#     containing Persian, the chars in SEAM_TRANSPARENT_CHARS (":" , "→",
#     "←") join this group: they are replaced by a space before scoring and
#     never break a run.
# WEIGHT 0 (counted as an edge, adds no strength): "()", "[]", "{}" and the
#     symbols in EDGE_NEUTRALS:
#     _ , ; : + - * / \ = < > ! ? % ~ ^ & # @ $ … → ←
#     Outside a Persian fragment, ":" and the arrows keep this weight-0 edge
#     behavior (for example "ali:" in a table cell).
#     A run of the same symbol counts as ONE mark: "::" -> ":", "--" and
#     "---" (any length) -> "-", "__" -> "_". A bare run has no ASCII anchor
#     and is rejected ("--", "-----------"); "--a" is processed because the
#     whole run is a single weight-0 edge before the anchor.
# SEAM-TRANSPARENT (":", "→", "←"; only on fragments containing Persian):
#     these chars live only in SEAM_TRANSPARENT_CHARS. On a Persian fragment
#     they are replaced by a space before scoring, except inside an inline
#     code token, where they keep the ordinary weight-0 edge behavior (a
#     code span is scored like its own table cell). They never split a run.
#     On a Latin-only fragment they are ordinary weight-0 edges ("ali:" in a
#     table cell wraps, "ali: say" does not). The decision is per character
#     by token kind, not per candidate. A dot follows the same split: it is
#     scored as a weight-0 edge inside inline code or on a Latin-only fragment
#     ("if playlist." / "self." wrap like "if playlist:" / "self:"), and is
#     no weight on a fragment containing Persian outside code.
# WEIGHT 1 (strong anchor): ASCII letters [A-Za-z] and digits [0-9].
# WEIGHT 0.5 (half): a pair containing an empty inner pair, e.g. "(A ())",
#     resolved by _leading_half_pair / _trailing_weightless_structure.
# Processed weights: 1 passes alone; 1 at start + 0.5 at end passes; 0.5 at
#     start passes; two halves do not add up to 1; weight 0 marks a boundary
#     only. Markdown markers are edges only at the first position of a line:
#     "- v" is a list, "# Title" is a heading, and "> [!NOTE]" is a callout;
#     the same text in "| - v |" or mid-line is ordinary content. Quote
#     callouts are filtered up to the closing "]".
# The item lists live in WEIGHT_TABLE below; decision helpers read those
# values. Weight 0 is checked symmetrically at both edges. Markdown-meaningful
# prefixes are filtered out before the weight decision. RUN_COLLAPSIBLE_CHARS
# lists the marks whose repeated runs count as one; brackets stay out of it
# because they can nest and are resolved by the pair helpers instead.
# === WEIGHT_MODEL_V1:END ===

# === PAIRED_MARKUP_V1:START ===
# Paired / markup-significant symbols are NO WEIGHT: the markers themselves
# are never scored, and a BDI wrap must never split an opening/closing pair.
# MARKERS (excluded from weight scoring, kept intact): "**", "__", "~~",
#     backtick pairs, "[...](...)" links, "@@...@@", "!!...!!" (custom
#     highlight), "^^...^^" (custom highlight), "**...**" (bold), and HTML
#     open/close tags.
# Wrapping rule: keep both markers outside the wrap, or keep both inside it;
#     never place a wrap between a marker and its mate.
# Current status: @@, links, code, BDI, HTML and table pipes are hard
#     boundary tokens (never wrapped at all). Custom !!, ^^ and ** are paired
#     tokens: only their inner text is scored, and the raw wrap spans the
#     whole pair, so both markers stay inside the BDI and are never split.
# === PAIRED_MARKUP_V1:END ===

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import argparse
import difflib
import logging
import os
import re
import shutil
import sys
import tempfile
from typing import Iterable

BDI_OPEN = "<bdi>"
BDI_CLOSE = "</bdi>"

LOGGER = logging.getLogger(__name__)

# === WEIGHT_TABLE:START ===
# Edit these values to add or remove members. Decision helpers read from here.
NO_WEIGHT_CHARS = frozenset(" \t.'\"")
WEIGHT_ZERO_CHARS = frozenset("_,;:+-*/\\=<>!?%~^&#@$\u2026→←")
# A repeated run of any of these counts as one mark. Brackets are excluded on
# purpose: they can nest and are resolved by the pair helpers instead.
RUN_COLLAPSIBLE_CHARS = WEIGHT_ZERO_CHARS
# Persian ownership: anything glued to a Persian word without a normal space
# (U+0020) belongs to that word. The word ends at the first normal space.
# These tokens are glue when they sit between Persian and the rest of a run.
SPACE_SYMBOL_CHAR = "\u2423"
SPACE_SYMBOL_REPLACEMENT = "&nbsp;"
SPACE_SYMBOL_ESCAPE_RE = re.compile(r"&#[xX]2423;")
GLUED_TO_PERSIAN_TOKENS = (
    SPACE_SYMBOL_CHAR,
    "&nbsp;",
    "&#160;",
    "<span>&nbsp;</span>",
)
# Internal placeholder used while wrapping; it has the same length as the
# symbol, so all raw offsets stay valid. Replaced after wrapping.
_SPACE_SYMBOL_SENTINEL = "\ue000"
# Punctuation that follows a Persian-owned closing bracket and belongs to the
# same Persian phrase.
PERSIAN_TRAILING_PUNCT = ",.;:!?\u060c\u061b"
# Seam-transparent neutrals: no weight, no run break, no ownership span.
# They are replaced by a space before scoring; see the header block.
SEAM_TRANSPARENT_CHARS = frozenset(":→←")
# Equal-count runs of these characters at both edges are transparent for the
# weight decision (like paired quotes). A one-sided run stays a weight-0 edge.
PAIRED_EDGE_CHARS = ("_", '"', "'")
EMPTY_PAIR_TOKENS = ("()", "[]", "{}")
HALF_WEIGHT_INNER_TOKENS = ("()", "[]", "{}")
PAIRED_MARKUP_MARKERS = ("@@", "**", "~~", "!!", "^^")
CUSTOM_PAIRED_MARKERS = ("!!", "^^", "**")
TOKEN_BREAK_MARKERS = ("@@", "**", "![", "!!", "^^")
MALFORMED_MARKUP_PREFIXES = ("</", "![")
# Markdown-meaningful start-of-line markers. Edit these tuples to add/remove
# members; the regexes below are built from them.
MARKDOWN_HEADING_PREFIXES = ("######", "#####", "####", "###", "##", "#")
MARKDOWN_LIST_PREFIXES = ("-", "*", "+")
MARKDOWN_QUOTE_PREFIXES = (">",)
MARKDOWN_CALLOUT_OPENERS = ("[!", "[")
_HEADING_ALT = "|".join(re.escape(mark) for mark in MARKDOWN_HEADING_PREFIXES)
_LIST_ALT = "|".join(re.escape(mark) for mark in MARKDOWN_LIST_PREFIXES)
_QUOTE_ALT = "|".join(re.escape(mark) for mark in MARKDOWN_QUOTE_PREFIXES)
_CALLOUT_ALT = "|".join(re.escape(mark) for mark in MARKDOWN_CALLOUT_OPENERS)
MARKDOWN_PREFIX_RE = re.compile(
    rf"^[ \t]*(?:(?:{_QUOTE_ALT}[ \t]*)+"
    rf"|(?:{_HEADING_ALT})[ \t]+"
    rf"|(?:{_LIST_ALT})[ \t]+"
    rf"|[0-9]+\.[ \t]+)"
)
# A quote may be followed by a callout label such as "> [!NOTE]"; the whole
# "[...]" is filtered, not just the opening mark.
MARKDOWN_QUOTE_CALLOUT_RE = re.compile(
    rf"^[ \t]*(?:{_QUOTE_ALT}[ \t]*)+(?:(?:{_CALLOUT_ALT})[^\]]*\])?"
)
# Dots and seam-neutral chars at the left edge stay outside the wrapper.
WRAP_LEFT_TRIM_CHARS = " \t.:→←"
# On a Persian fragment the same chars are also trimmed from the right edge.
# On a Latin-only fragment the old whitespace-only trim keeps "upsert:"
# wrapped with its weight-zero colon inside.
WRAP_RIGHT_TRIM_PERSIAN_CHARS = " \t" + "".join(sorted(SEAM_TRANSPARENT_CHARS))
DECISION_PASS_RULES = (
    "weight 1 passes alone",
    "weight 1 at start plus half at end passes",
    "half at start passes",
    "two halves never add up to 1",
    "weight 0 only marks a boundary",
)
# === WEIGHT_TABLE:END ===

ASCII_ALNUM_RE = re.compile(r"[A-Za-z0-9]")
ARABIC_RE = re.compile(
    "["
    "\u0600-\u06ff"
    "\u0750-\u077f"
    "\u08a0-\u08ff"
    "\ufb50-\ufdff"
    "\ufe70-\ufeff"
    "]"
)

HTML_TAG_RE = re.compile(
    r"<!--.*?-->|</?[A-Za-z][^<>]*?>",
    re.IGNORECASE | re.DOTALL,
)

TAG_INFO_RE = re.compile(
    r"<\s*(/?)\s*([A-Za-z][A-Za-z0-9:-]*)\b([^<>]*?)(/?)\s*>",
    re.IGNORECASE | re.DOTALL,
)

DIR_RE = re.compile(
    r"\bdir\s*=\s*(?:\"(rtl|ltr)\"|'(rtl|ltr)'|(rtl|ltr))",
    re.IGNORECASE,
)

FENCE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
INDENTED_CODE_RE = re.compile(r"^(?: {4}|\t)")
INLINE_CODE_OPEN_RE = re.compile(r"`+")

BDI_WRAP_RE = re.compile(
    r"<bdi\b[^>]*>(?P<inner>.*?)</bdi\s*>",
    re.IGNORECASE | re.DOTALL,
)
ATAT_WRAP_RE = re.compile(r"@@(?P<inner>.*?)@@", re.DOTALL)

VOID_HTML_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}

BLOCK_PROTECTED_HTML_TAGS = {
    "script",
    "style",
    "pre",
    "code",
    "textarea",
}

INLINE_ISLAND_HTML_TAGS = {
    "bdi",
    "bdo",
    "span",
    "a",
    "abbr",
    "b",
    "strong",
    "i",
    "em",
    "mark",
    "small",
    "sub",
    "sup",
    "kbd",
    "samp",
    "var",
    "u",
    "del",
    "ins",
    "time",
    "q",
    "cite",
    "dfn",
    "s",
}

PROTECTED_HTML_TAGS = BLOCK_PROTECTED_HTML_TAGS | INLINE_ISLAND_HTML_TAGS

OPEN_TO_CLOSE = {"(": ")", "[": "]", "{": "}"}
CLOSE_TO_OPEN = {")": "(", "]": "[", "}": "{"}
BRACKETS = set(OPEN_TO_CLOSE) | set(CLOSE_TO_OPEN)

QUOTE_CHARS = frozenset("'\"")
EDGE_NEUTRALS = WEIGHT_ZERO_CHARS | QUOTE_CHARS | frozenset(".")


# ---------------------------------------------------------------------------
# Data classes (public API preserved)
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class BracketAnalysis:
    is_unbalanced: bool = False
    has_weightless_pair: bool = False


@dataclass(slots=True)
class AutoBidiWarning:
    line_no: int | None
    message: str

    def __str__(self) -> str:
        if self.line_no is None:
            return self.message
        return f"Line {self.line_no}: {self.message}"


@dataclass(slots=True)
class AutoBidiStats:
    wrapped_count: int = 0
    skipped_existing_bdi_count: int = 0
    skipped_raw_atat_count: int = 0
    skipped_ltr_region_count: int = 0
    skipped_fenced_line_count: int = 0
    skipped_indented_code_count: int = 0
    warning_count: int = 0


@dataclass(slots=True)
class AutoBidiResult:
    text: str
    changed: bool
    warnings: list[AutoBidiWarning] = field(default_factory=list)
    stats: AutoBidiStats = field(default_factory=AutoBidiStats)


@dataclass(slots=True)
class AutoBidiFileResult:
    source_path: Path
    output_path: Path | None
    original_text: str
    result: AutoBidiResult
    diff: str
    written: bool
    backup_path: Path | None = None


@dataclass(slots=True)
class _HtmlContext:
    tag_name: str
    direction: str | None = None
    protected: bool = False


@dataclass(slots=True)
class _DocumentState:
    html_stack: list[_HtmlContext] = field(default_factory=list)
    in_html_comment: bool = False
    fence_char: str | None = None
    fence_length: int = 0

    def effective_direction(self) -> str | None:
        for context in reversed(self.html_stack):
            if context.direction is not None:
                return context.direction
        return None

    def is_protected(self) -> bool:
        return any(context.protected for context in self.html_stack)

    def is_inside_rtl(self) -> bool:
        return (
            self.effective_direction() == "rtl"
            and not self.is_protected()
            and not self.in_html_comment
        )


@dataclass(slots=True)
class _Token:
    kind: str
    raw: str
    start: int
    end: int
    analysis: str = ""
    marker_len: int = 0
    boundary: bool = False


@dataclass(slots=True)
class _AChar:
    char: str
    raw_start: int
    raw_end: int
    token_index: int


# ---------------------------------------------------------------------------
# Character helpers
# ---------------------------------------------------------------------------


def is_ascii_letter_or_digit(char: str) -> bool:
    return len(char) == 1 and (
        "A" <= char <= "Z" or "a" <= char <= "z" or "0" <= char <= "9"
    )


def _is_persian(char: str) -> bool:
    return ARABIC_RE.match(char) is not None


def _is_persian_present(text: str) -> bool:
    return ARABIC_RE.search(text) is not None


def _has_ascii_alnum(text: str) -> bool:
    return ASCII_ALNUM_RE.search(text) is not None


def _first_last_ascii_alnum_positions(text: str) -> tuple[int | None, int | None]:
    first: int | None = None
    last: int | None = None
    for index, char in enumerate(text):
        if is_ascii_letter_or_digit(char):
            if first is None:
                first = index
            last = index
    return first, last


# ---------------------------------------------------------------------------
# Bracket and run decision
# ---------------------------------------------------------------------------


def analyze_brackets(text: str) -> BracketAnalysis:
    stack: list[tuple[str, int]] = []
    result = BracketAnalysis()

    for index, char in enumerate(text):
        if char in OPEN_TO_CLOSE:
            stack.append((char, index))
            continue

        if char not in CLOSE_TO_OPEN:
            continue

        expected_open = CLOSE_TO_OPEN[char]

        if not stack or stack[-1][0] != expected_open:
            result.is_unbalanced = True
            continue

        _, open_index = stack.pop()
        inside = text[open_index + 1 : index]
        if ASCII_ALNUM_RE.search(inside) is None:
            result.has_weightless_pair = True

    if stack:
        result.is_unbalanced = True

    return result


def _has_trailing_unmatched_close(value: str) -> bool:
    stack: list[str] = []
    for char in value:
        if char in OPEN_TO_CLOSE:
            stack.append(char)
        elif char in CLOSE_TO_OPEN:
            if stack and stack[-1] == CLOSE_TO_OPEN[char]:
                stack.pop()
            else:
                return True
    return False


def _trailing_weightless_structure(value: str) -> bool:
    stripped = value.rstrip()

    if not stripped or stripped[-1] not in CLOSE_TO_OPEN:
        return False

    if re.search(r"(?:\(\)|\[\]|\{\})[\)\]\}]*$", stripped):
        return True

    close_char = stripped[-1]
    open_char = CLOSE_TO_OPEN[close_char]
    depth = 0
    open_index = -1

    for index in range(len(stripped) - 1, -1, -1):
        char = stripped[index]
        if char == close_char:
            depth += 1
        elif char == open_char:
            depth -= 1
            if depth == 0:
                open_index = index
                break

    if open_index == -1:
        return False

    inside = stripped[open_index + 1 : len(stripped) - 1]
    return ASCII_ALNUM_RE.search(inside) is None


def _quotes_are_balanced(value: str, quote: str) -> bool:
    return value.count(quote) % 2 == 0


def _leading_is_safe_quote(value: str, leading: str) -> bool:
    return (
        leading != ""
        and all(ch in QUOTE_CHARS for ch in leading)
        and all(_quotes_are_balanced(value, ch) for ch in set(leading))
    )


def _trailing_is_safe_quote(value: str, trailing: str) -> bool:
    return (
        trailing != ""
        and all(ch in QUOTE_CHARS for ch in trailing)
        and all(_quotes_are_balanced(value, ch) for ch in set(trailing))
    )


def _looks_like_sql_like_pattern(value: str) -> bool:
    return (
        re.fullmatch(
            r"(?is)\s*I?LIKE\s+['\"][^'\"]*%[A-Za-z0-9][^'\"]*%[^'\"]*['\"]\s*",
            value,
        )
        is not None
    )


def _looks_like_select_top_ellipsis(value: str) -> bool:
    return (
        re.fullmatch(r"(?is)\s*SELECT\s+TOP\s*\(\s*\d+\s*\)\s*\.{3}\s*", value)
        is not None
    )


def _normalize_no_weight_chars(value: str) -> str:
    """Replace seam-transparent neutrals with spaces before scoring."""
    if not SEAM_TRANSPARENT_CHARS:
        return value

    output: list[str] = []
    index = 0
    while index < len(value):
        if value[index] in SEAM_TRANSPARENT_CHARS:
            end = index + 1
            while end < len(value) and value[end] in SEAM_TRANSPARENT_CHARS:
                end += 1
            output.append(" ")
            index = end
        else:
            output.append(value[index])
            index += 1
    return "".join(output)


def _normalize_dot_weights(value: str) -> str:
    output: list[str] = []
    index = 0
    while index < len(value):
        if value[index] == ".":
            end = index
            while end < len(value) and value[end] == ".":
                end += 1
            output.append("()" if end - index >= 3 else " ")
            index = end
        else:
            output.append(value[index])
            index += 1
    return "".join(output)


def _collapse_weighted_pairs(value: str) -> str:
    chars = list(value)
    stack: list[int] = []
    pairs: list[tuple[int, int]] = []

    for index, char in enumerate(value):
        if char in OPEN_TO_CLOSE:
            stack.append(index)
        elif char in CLOSE_TO_OPEN and stack:
            open_index = stack.pop()
            if CLOSE_TO_OPEN[char] == value[open_index]:
                pairs.append((open_index, index))

    for open_index, close_index in sorted(pairs, reverse=True):
        inside = "".join(chars[open_index + 1 : close_index])
        before = "".join(chars[:open_index])
        if ASCII_ALNUM_RE.search(inside) and ASCII_ALNUM_RE.search(before):
            chars[open_index : close_index + 1] = [" "]

    return "".join(chars)


def _leading_half_pair(value: str) -> bool:
    if not value.startswith("("):
        return False

    depth = 0
    close_index = -1
    for index, char in enumerate(value):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                close_index = index
                break

    if close_index == -1:
        return False

    inside = value[1:close_index]
    if re.search(r"\(\)|\[\]|\{\}", inside) is None:
        return False

    return ASCII_ALNUM_RE.search(value[close_index + 1 :]) is not None


def _weight_zero_at_edge(edge: str) -> bool:
    """A run of one repeated symbol counts as a single weight-0 mark."""
    index = 0
    while index < len(edge):
        char = edge[index]
        end = index + 1
        while end < len(edge) and edge[end] == char:
            end += 1
        if char in RUN_COLLAPSIBLE_CHARS:
            return True
        index = end
    return False


def _strip_inline_code_span(value: str) -> str:
    """Return the inner text when the whole value is one inline code span."""
    open_match = INLINE_CODE_OPEN_RE.match(value)
    if open_match is None:
        return value

    marker = open_match.group(0)
    if not value.endswith(marker) or len(value) < 2 * len(marker):
        return value

    inner = value[len(marker) : -len(marker)]
    if marker in inner:
        return value

    return inner


def _strip_paired_edge_runs(value: str) -> str:
    """Drop equal-count runs of ``PAIRED_EDGE_CHARS`` from both edges.

    ``__init__`` becomes ``init`` and ``"__in it__"`` becomes ``in it``.
    A one-sided run (``__init`` or ``init__``) is left alone, so it still
    counts as a weight-0 edge and gets isolated.
    """
    changed = True

    while changed:
        changed = False

        for char in PAIRED_EDGE_CHARS:
            leading = 0
            while leading < len(value) and value[leading] == char:
                leading += 1

            trailing = 0
            while trailing < len(value) and value[-1 - trailing] == char:
                trailing += 1

            if leading and leading == trailing and leading + trailing < len(value):
                value = value[leading : len(value) - trailing]
                changed = True

    return value


def _run_needs_isolation(
    run: str, *, strip_paired: bool = True, seam_neutral: bool = False
) -> bool:
    value = run.strip()

    if not value:
        return False

    value = _strip_inline_code_span(value)
    if not value:
        return False

    if ASCII_ALNUM_RE.search(value) is None:
        return False

    if _looks_like_sql_like_pattern(value):
        return True

    if _looks_like_select_top_ellipsis(value):
        return True

    if value.startswith(MALFORMED_MARKUP_PREFIXES):
        return False

    if seam_neutral:
        value = _normalize_no_weight_chars(value)
    value = _collapse_weighted_pairs(_normalize_dot_weights(value)).strip()
    if strip_paired:
        value = _strip_paired_edge_runs(value).strip()
    if not value:
        return False

    if _has_trailing_unmatched_close(value):
        return True

    if _leading_half_pair(value):
        return True

    first_alnum, last_alnum = _first_last_ascii_alnum_positions(value)
    if first_alnum is None or last_alnum is None:
        return False

    leading = value[:first_alnum]
    trailing = value[last_alnum + 1 :]

    if (
        leading
        and not _leading_is_safe_quote(value, leading)
        and _weight_zero_at_edge(leading)
    ):
        return True

    if not trailing:
        return False

    if _trailing_is_safe_quote(value, trailing):
        return False

    if _weight_zero_at_edge(trailing):
        return True

    if value.rstrip()[-1] in CLOSE_TO_OPEN:
        return _trailing_weightless_structure(value)

    return False


def needs_bdi(text: str) -> bool:
    value = text.strip()

    match = INLINE_CODE_OPEN_RE.fullmatch(value)
    if match is not None:
        return False

    open_match = INLINE_CODE_OPEN_RE.match(value)
    if open_match is not None:
        marker = open_match.group(0)
        if value.endswith(marker) and len(value) >= 2 * len(marker):
            inner = value[len(marker) : -len(marker)]
            if marker not in inner:
                value = inner

    return _run_needs_isolation(value, seam_neutral=_is_persian_present(value))


def wrap_bdi(content: str) -> str:
    return f"{BDI_OPEN} {content} {BDI_CLOSE}"


# ---------------------------------------------------------------------------
# HTML helpers
# ---------------------------------------------------------------------------


def _parse_tag(tag: str) -> tuple[bool, str, str | None, bool] | None:
    if tag.startswith("<!--"):
        return None

    match = TAG_INFO_RE.fullmatch(tag)
    if match is None:
        return None

    is_closing = bool(match.group(1))
    tag_name = match.group(2).lower()
    attributes = match.group(3) or ""
    explicit_self_closing = bool(match.group(4))

    direction = None
    dir_match = DIR_RE.search(attributes)
    if dir_match is not None:
        direction = next(
            group for group in dir_match.groups() if group is not None
        ).lower()

    is_self_closing = explicit_self_closing or tag_name in VOID_HTML_TAGS
    return is_closing, tag_name, direction, is_self_closing


_LITERAL_FILLER = "\x00"
_LITERAL_PLACEHOLDER_OPEN = "\ue000"
_LITERAL_PLACEHOLDER_CLOSE = "\ue001"


def _literal_island_spans(text: str) -> list[tuple[int, int]]:
    """Return the spans whose content is literal text, not markup.

    Two kinds of island qualify: an inline-code span and an HTML comment. A
    tag written inside one is characters the reader sees, so it is never
    markup.
    """
    spans: list[tuple[int, int]] = []
    index = 0
    length = len(text)

    while index < length:
        if text[index] == "`":
            found = _find_matching_backticks(text, index)
            if found is not None:
                spans.append((index, found[1]))
                index = found[1]
                continue
        elif text.startswith("<!--", index):
            close = text.find("-->", index + 4)
            if close == -1:
                # An unterminated comment still hides the rest of the line.
                spans.append((index, length))
                break
            spans.append((index, close + 3))
            index = close + 3
            continue
        index += 1

    return spans


def _mask_literal_regions(text: str) -> str:
    """Blank out the literal islands so a tag inside one cannot be matched.

    Every masked character is replaced one for one, which keeps all raw
    offsets valid for the caller.
    """
    spans = _literal_island_spans(text)

    if not spans:
        return text

    masked = list(text)

    for start, end in spans:
        for position in range(start, end):
            masked[position] = _LITERAL_FILLER

    return "".join(masked)


def _protect_literal_islands(text: str) -> tuple[str, list[str]]:
    """Replace each literal island with a placeholder and keep the original."""
    spans = _literal_island_spans(text)

    if not spans:
        return text, []

    parts: list[str] = []
    originals: list[str] = []
    position = 0

    for index, (start, end) in enumerate(spans):
        parts.append(text[position:start])
        originals.append(text[start:end])
        parts.append(f"{_LITERAL_PLACEHOLDER_OPEN}{index}{_LITERAL_PLACEHOLDER_CLOSE}")
        position = end

    parts.append(text[position:])
    return "".join(parts), originals


def _restore_literal_islands(text: str, originals: list[str]) -> str:
    """Put the literal islands back after the wrappers are handled."""
    for index, original in enumerate(originals):
        placeholder = f"{_LITERAL_PLACEHOLDER_OPEN}{index}{_LITERAL_PLACEHOLDER_CLOSE}"
        text = text.replace(placeholder, original)

    return text


def _find_html_element_end(text: str, start: int, tag_name: str) -> int | None:
    text = _mask_literal_regions(text)
    tag_name = tag_name.lower()
    first_match = HTML_TAG_RE.match(text, start)
    if first_match is None:
        return None

    first_parsed = _parse_tag(first_match.group(0))
    if first_parsed is None:
        return None

    first_is_closing, first_tag_name, _direction, first_self_closing = first_parsed
    if first_is_closing or first_tag_name != tag_name:
        return None

    if first_self_closing:
        return first_match.end()

    depth = 1
    index = first_match.end()

    while True:
        match = HTML_TAG_RE.search(text, index)
        if match is None:
            return None

        parsed = _parse_tag(match.group(0))
        if parsed is None:
            index = match.end()
            continue

        is_closing, found_tag, _direction, is_self_closing = parsed

        if found_tag == tag_name:
            if is_closing:
                depth -= 1
                if depth == 0:
                    return match.end()
            elif not is_self_closing:
                depth += 1

        index = match.end()


def _find_bdi_close(line: str, start: int) -> int | None:
    return _find_html_element_end(line, start, "bdi")


def _is_scope_changing_tag(raw_tag: str) -> bool:
    parsed = _parse_tag(raw_tag)
    if parsed is None:
        return False

    is_closing, tag_name, direction, _is_self_closing = parsed

    if direction is not None:
        return True

    if tag_name in BLOCK_PROTECTED_HTML_TAGS:
        return True

    if is_closing:
        return tag_name not in INLINE_ISLAND_HTML_TAGS

    return False


def _apply_tag_to_state(raw_tag: str, state: _DocumentState) -> None:
    parsed = _parse_tag(raw_tag)
    if parsed is None:
        return

    is_closing, tag_name, direction, is_self_closing = parsed

    if is_self_closing:
        return

    if is_closing:
        for index in range(len(state.html_stack) - 1, -1, -1):
            if state.html_stack[index].tag_name == tag_name:
                del state.html_stack[index:]
                break
        return

    if direction is not None or tag_name in BLOCK_PROTECTED_HTML_TAGS:
        state.html_stack.append(
            _HtmlContext(
                tag_name=tag_name,
                direction=direction,
                protected=tag_name in BLOCK_PROTECTED_HTML_TAGS,
            )
        )


def _update_html_state_from_line(line: str, state: _DocumentState) -> None:
    for match in HTML_TAG_RE.finditer(line):
        raw_tag = match.group(0)
        if raw_tag.startswith("<!--"):
            continue
        if _is_scope_changing_tag(raw_tag):
            _apply_tag_to_state(raw_tag, state)


# ---------------------------------------------------------------------------
# Markdown/token helpers
# ---------------------------------------------------------------------------


def _find_markdown_link_end(text: str, start: int) -> int | None:
    if text.startswith("![", start):
        pos = start + 2
    elif text.startswith("[", start):
        pos = start + 1
    else:
        return None

    depth = 1
    while pos < len(text):
        char = text[pos]
        if char == "\\":
            pos += 2
            continue
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                pos += 1
                break
        pos += 1
    else:
        return None

    if pos < len(text) and text[pos] == "[":
        return _find_markdown_link_end(text, pos)

    if pos >= len(text) or text[pos] != "(":
        return None

    depth = 1
    pos += 1
    while pos < len(text):
        char = text[pos]
        if char == "\\":
            pos += 2
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return pos + 1
        pos += 1
    return None


def _find_bold_end(text: str, start: int) -> int | None:
    if not text.startswith("**", start):
        return None
    close = text.find("**", start + 2)
    if close == -1:
        return None
    return close + 2


def _find_matching_backticks(line: str, start: int) -> tuple[int, int] | None:
    match = INLINE_CODE_OPEN_RE.match(line, start)
    if match is None:
        return None

    marker = match.group(0)
    search_from = match.end()

    while True:
        close_start = line.find(marker, search_from)
        if close_start == -1:
            return None

        close_end = close_start + len(marker)

        if close_end < len(line) and line[close_end] == "`":
            search_from = close_end + 1
            continue

        return close_start, close_end


def _tokenize_rtl_fragment(
    fragment: str,
    *,
    stats: AutoBidiStats,
    warnings: list[AutoBidiWarning],
    line_no: int | None,
) -> list[_Token]:
    tokens: list[_Token] = []
    index = 0
    length = len(fragment)
    max_iterations = 4 * length + 16
    iterations = 0
    warned_unmatched = False

    if fragment.count("@@") % 2 != 0:
        if line_no is not None:
            warnings.append(
                AutoBidiWarning(
                    line_no,
                    "Odd number of @@ wrappers; line left unchanged.",
                )
            )
            stats.warning_count += 1
        return [_Token("text", fragment, 0, len(fragment), fragment, 0, True)]

    while index < length:
        iterations += 1
        if iterations > max_iterations:
            if line_no is not None:
                warnings.append(
                    AutoBidiWarning(
                        line_no,
                        "Tokenizer limit reached; remainder left unchanged.",
                    )
                )
                stats.warning_count += 1
            tokens.append(_Token("text", fragment[index:], index, length, "", 0, True))
            break

        if fragment[index : index + 2] == "@@":
            close = fragment.find("@@", index + 2)
            if close != -1:
                raw = fragment[index : close + 2]
                tokens.append(_Token("atat", raw, index, close + 2, "", 0, True))
                stats.skipped_raw_atat_count += 1
                index = close + 2
                continue

        link_end = _find_markdown_link_end(fragment, index)
        if link_end is not None:
            tokens.append(
                _Token("link", fragment[index:link_end], index, link_end, "", 0, True)
            )
            index = link_end
            continue

        paired_marker = fragment[index : index + 2]
        if paired_marker in CUSTOM_PAIRED_MARKERS:
            close = fragment.find(paired_marker, index + 2)
            if close > index + 2:
                raw = fragment[index : close + 2]
                tokens.append(
                    _Token(
                        "paired",
                        raw,
                        index,
                        close + 2,
                        raw[2:-2],
                        2,
                        False,
                    )
                )
                index = close + 2
                continue

        char = fragment[index]

        if char in "[!^" and link_end is None:
            tokens.append(_Token("text", char, index, index + 1, char, 0, False))
            index += 1
            continue

        if char == "*":
            tokens.append(_Token("text", char, index, index + 1, char, 0, False))
            index += 1
            continue

        if char == "`":
            open_match = INLINE_CODE_OPEN_RE.match(fragment, index)
            found = _find_matching_backticks(fragment, index)
            if open_match is not None and found is not None:
                _close_start, close_end = found
                raw = fragment[index:close_end]
                marker_len = len(open_match.group(0))
                inner = raw[marker_len:-marker_len]
                tokens.append(
                    _Token(
                        "code",
                        raw,
                        index,
                        close_end,
                        inner,
                        marker_len,
                        False,
                    )
                )
                index = close_end
                continue

        if char == "<":
            bdi_end = _find_bdi_close(fragment, index)
            if bdi_end is not None:
                raw = fragment[index:bdi_end]
                tokens.append(_Token("bdi", raw, index, bdi_end, "", 0, True))
                stats.skipped_existing_bdi_count += 1
                index = bdi_end
                continue

            tag_match = HTML_TAG_RE.match(fragment, index)
            if tag_match is not None:
                raw_tag = tag_match.group(0)
                parsed = _parse_tag(raw_tag)

                if parsed is not None:
                    is_closing, tag_name, _direction, is_self_closing = parsed

                    if (
                        not is_closing
                        and tag_name in INLINE_ISLAND_HTML_TAGS
                        and not is_self_closing
                    ):
                        element_end = _find_html_element_end(fragment, index, tag_name)
                        if element_end is not None:
                            raw = fragment[index:element_end]
                            if tag_name == "bdi":
                                stats.skipped_existing_bdi_count += 1
                            tokens.append(
                                _Token("html", raw, index, element_end, "", 0, True)
                            )
                            index = element_end
                            continue

                    if not is_closing and tag_name in BLOCK_PROTECTED_HTML_TAGS:
                        element_end = _find_html_element_end(fragment, index, tag_name)
                        if element_end is not None:
                            raw = fragment[index:element_end]
                            tokens.append(
                                _Token("html", raw, index, element_end, "", 0, True)
                            )
                            index = element_end
                            continue

                tokens.append(
                    _Token("html", raw_tag, index, tag_match.end(), "", 0, True)
                )
                index = tag_match.end()
                continue

        if char == "|":
            tokens.append(_Token("pipe", char, index, index + 1, "", 0, True))
            index += 1
            continue

        start = index
        while index < length:
            if fragment[index : index + 2] in TOKEN_BREAK_MARKERS:
                break
            if fragment[index] in "`<|[":
                break
            index += 1

        if index == start:
            # An unmatched opener (`` ` `` or `` < ``) must still consume one
            # character, otherwise this loop spins forever.
            char = fragment[start]
            if not warned_unmatched:
                warned_unmatched = True
                if line_no is not None:
                    warnings.append(
                        AutoBidiWarning(
                            line_no,
                            "Unmatched inline marker; left as plain text.",
                        )
                    )
                    stats.warning_count += 1
            if char == "<":
                scan = start + 1
                while scan < length:
                    if fragment[scan : scan + 2] in TOKEN_BREAK_MARKERS:
                        break
                    if fragment[scan] in "`<|[":
                        break
                    scan += 1
                tokens.append(
                    _Token("text", fragment[start:scan], start, scan, "", 0, True)
                )
                index = scan
                continue
            tokens.append(_Token("text", char, start, start + 1, "", 0, True))
            index = start + 1
            continue

        raw = fragment[start:index]
        tokens.append(_Token("text", raw, start, index, raw, 0, False))

    return tokens


def _tokens_to_analysis(tokens: list[_Token]) -> list[_AChar]:
    chars: list[_AChar] = []

    for token_index, token in enumerate(tokens):
        if token.boundary:
            continue

        if token.kind in ("code", "paired"):
            inner_start = token.start + token.marker_len
            for offset, char in enumerate(token.analysis):
                chars.append(
                    _AChar(
                        char=char,
                        raw_start=inner_start + offset,
                        raw_end=inner_start + offset + 1,
                        token_index=token_index,
                    )
                )
            continue

        for offset, char in enumerate(token.analysis):
            chars.append(
                _AChar(
                    char=char,
                    raw_start=token.start + offset,
                    raw_end=token.start + offset + 1,
                    token_index=token_index,
                )
            )

    return chars


def _build_bracket_pairs(chars: list[_AChar]) -> dict[int, int]:
    stack: list[tuple[str, int]] = []
    pairs: dict[int, int] = {}

    for index, achar in enumerate(chars):
        char = achar.char

        if char in OPEN_TO_CLOSE:
            stack.append((char, index))
            continue

        if char not in CLOSE_TO_OPEN:
            continue

        expected_open = CLOSE_TO_OPEN[char]

        if stack and stack[-1][0] == expected_open:
            _open_char, open_index = stack.pop()
            pairs[open_index] = index
            pairs[index] = open_index

    return pairs


def _trim_candidate_edges(
    chars: list[_AChar],
    start: int,
    end: int,
    bracket_pairs: dict[int, int],
) -> tuple[int, int]:
    while start < end and chars[start].char.isspace():
        start += 1

    while start < end and chars[end - 1].char.isspace():
        end -= 1

    if (
        start < end
        and chars[end - 1].char == "."
        and end - 1 > start
        and chars[end - 2].char in CLOSE_TO_OPEN
    ):
        end -= 1

    changed = True
    while changed and start < end:
        changed = False

        while start < end and chars[start].char.isspace():
            start += 1
            changed = True

        while start < end and chars[end - 1].char.isspace():
            end -= 1
            changed = True

        if start < end and chars[start].char in OPEN_TO_CLOSE:
            mate = bracket_pairs.get(start)
            if mate is not None and mate >= end:
                start += 1
                changed = True

        if start < end and chars[end - 1].char in CLOSE_TO_OPEN:
            mate = bracket_pairs.get(end - 1)
            if mate is not None and mate < start:
                end -= 1
                changed = True

    return start, end


def _raw_bracket_pairs(text: str) -> dict[int, int]:
    """Match brackets in raw text; both directions are stored."""
    stack: list[tuple[str, int]] = []
    pairs: dict[int, int] = {}

    for index, char in enumerate(text):
        if char in OPEN_TO_CLOSE:
            stack.append((char, index))
            continue

        if char not in CLOSE_TO_OPEN:
            continue

        expected_open = CLOSE_TO_OPEN[char]
        if stack and stack[-1][0] == expected_open:
            _open_char, open_index = stack.pop()
            pairs[open_index] = index
            pairs[index] = open_index

    return pairs


def _protected_space_positions(
    text: str,
    pairs: dict[int, int],
) -> set[int]:
    """Spaces inside a non-Persian bracket pair stay in one run.

    ``func(a, b)`` is one LTR unit, so its inner space must not split the run.
    A pair that contains Persian is transparent: its inner spaces do split,
    which lets a code token inside a Persian parenthesis be processed alone.
    """
    protected: set[int] = set()

    for open_index, close_index in pairs.items():
        if open_index > close_index:
            continue

        inside = text[open_index + 1 : close_index]
        if _is_persian_present(inside):
            continue

        for index in range(open_index + 1, close_index):
            if text[index] == " ":
                protected.add(index)

    return protected


def _ownership_runs(text: str) -> tuple[list[tuple[int, int]], dict[int, int]]:
    """Split at normal spaces that are not protected by an LTR bracket pair."""
    pairs = _raw_bracket_pairs(text)
    protected = _protected_space_positions(text, pairs)
    runs: list[tuple[int, int]] = []
    start = 0

    for index, char in enumerate(text):
        if char == " " and index not in protected:
            if start < index:
                runs.append((start, index))
            start = index + 1

    if start < len(text):
        runs.append((start, len(text)))

    return runs, pairs


def _position_in_ranges(position: int, ranges: list[tuple[int, int]]) -> bool:
    return any(start <= position < end for start, end in ranges)


def _owned_raw_spans(text: str) -> list[tuple[int, int]]:
    """Raw runs that belong to a Persian word or to the escape entity."""
    runs, pairs = _ownership_runs(text)
    spans: list[tuple[int, int]] = []

    for start, end in runs:
        segment = text[start:end]
        if _is_persian_present(segment) or SPACE_SYMBOL_ESCAPE_RE.search(segment):
            spans.append((start, end))

    for open_index, close_index in pairs.items():
        if open_index > close_index:
            continue

        if not _is_persian_present(text[open_index + 1 : close_index]):
            continue

        spans.append((open_index, open_index + 1))
        spans.append((close_index, close_index + 1))

        end = close_index + 1
        while end < len(text) and text[end] in PERSIAN_TRAILING_PUNCT:
            end += 1
        if end > close_index + 1:
            spans.append((close_index + 1, end))

    return spans


def _split_candidate_by_ownership(
    chars: list[_AChar],
    start: int,
    end: int,
    owned_spans: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    """Return only the unowned subranges of a candidate."""
    if not owned_spans:
        return [(start, end)]

    ranges: list[tuple[int, int]] = []
    segment_start = start
    segment_owned = _position_in_ranges(chars[start].raw_start, owned_spans)

    for index in range(start + 1, end):
        current_owned = _position_in_ranges(chars[index].raw_start, owned_spans)
        if current_owned == segment_owned:
            continue

        if not segment_owned and segment_start < index:
            ranges.append((segment_start, index))

        segment_start = index
        segment_owned = current_owned

    if not segment_owned and segment_start < end:
        ranges.append((segment_start, end))

    return ranges


def _candidate_ranges(chars: list[_AChar]) -> list[tuple[int, int]]:
    if not chars:
        return []

    bracket_pairs = _build_bracket_pairs(chars)
    ranges: list[tuple[int, int]] = []

    start = 0
    index = 0

    while index <= len(chars):
        if index == len(chars) or _is_persian(chars[index].char):
            candidate_start, candidate_end = _trim_candidate_edges(
                chars,
                start,
                index,
                bracket_pairs,
            )
            if candidate_start < candidate_end:
                ranges.append((candidate_start, candidate_end))
            start = index + 1
        index += 1

    return ranges


def _expand_raw_span_for_code(
    tokens: list[_Token],
    chars: list[_AChar],
    start: int,
    end: int,
) -> tuple[int, int, bool]:
    raw_start = chars[start].raw_start
    raw_end = chars[end - 1].raw_end
    paired = False

    for index in range(start, end):
        token = tokens[chars[index].token_index]
        if token.kind in ("code", "paired"):
            raw_start = min(raw_start, token.start)
            raw_end = max(raw_end, token.end)
            if token.kind == "paired":
                paired = True

    return raw_start, raw_end, paired


def _merge_spans(
    spans: list[tuple[int, int, bool]],
) -> list[tuple[int, int, bool]]:
    if not spans:
        return []

    spans = sorted(spans)
    merged: list[tuple[int, int, bool]] = [spans[0]]

    for start, end, paired in spans[1:]:
        prev_start, prev_end, prev_paired = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end), prev_paired or paired)
        else:
            merged.append((start, end, paired))

    return merged


def _apply_wraps(
    fragment: str,
    spans: list[tuple[int, int, bool]],
    stats: AutoBidiStats,
    *,
    right_trim_chars: str = " \t",
) -> str:
    if not spans:
        return fragment

    spans = _merge_spans(spans)
    output: list[str] = []
    position = 0

    for start, end, paired in spans:
        if start < position:
            continue

        raw = fragment[start:end]
        left_len = 0 if paired else len(raw) - len(raw.lstrip(WRAP_LEFT_TRIM_CHARS))
        right_len = len(raw) - len(raw.rstrip(right_trim_chars))

        left = raw[:left_len]
        core_end = len(raw) - right_len if right_len else len(raw)
        core = raw[left_len:core_end]
        right = raw[core_end:]

        if not core:
            output.append(fragment[position:end])
            position = end
            continue

        output.append(fragment[position:start])
        output.append(left)
        output.append(wrap_bdi(core))
        output.append(right)
        stats.wrapped_count += 1
        position = end

    output.append(fragment[position:])
    return "".join(output)


def _mask_space_symbols(fragment: str, tokens: list[_Token]) -> str:
    """Replace unprotected ``␣`` with a same-length sentinel.

    The sentinel keeps every raw offset valid during wrapping. It is expanded
    to ``&nbsp;`` after the wrappers are in place.
    """
    if SPACE_SYMBOL_CHAR not in fragment:
        return fragment

    protected: list[tuple[int, int]] = []

    for token in tokens:
        if token.boundary or token.kind in (
            "code",
            "paired",
            "html",
            "bdi",
            "link",
            "atat",
            "bold",
        ):
            protected.append((token.start, token.end))

    protected.extend(
        match.span() for match in SPACE_SYMBOL_ESCAPE_RE.finditer(fragment)
    )

    chars = list(fragment)
    for index, char in enumerate(chars):
        if char == SPACE_SYMBOL_CHAR and not _position_in_ranges(index, protected):
            chars[index] = _SPACE_SYMBOL_SENTINEL

    return "".join(chars)


def _process_tokens(tokens: list[_Token], fragment: str, stats: AutoBidiStats) -> str:
    owned_spans = _owned_raw_spans(fragment)
    working_fragment = _mask_space_symbols(fragment, tokens)
    spans: list[tuple[int, int, bool]] = []
    group: list[_Token] = []

    def flush_group() -> None:
        nonlocal group
        if not group:
            return

        chars = _tokens_to_analysis(group)
        if not chars:
            group = []
            return

        for start, end in _candidate_ranges(chars):
            for sub_start, sub_end in _split_candidate_by_ownership(
                chars,
                start,
                end,
                owned_spans,
            ):
                persian = _is_persian_present(fragment)
                score_parts: list[str] = []
                for index in range(sub_start, sub_end):
                    achar = chars[index]
                    char = achar.char
                    if char == "." and (
                        group[achar.token_index].kind == "code" or not persian
                    ):
                        char = ":"
                    if persian and char in SEAM_TRANSPARENT_CHARS:
                        if group[achar.token_index].kind != "code":
                            char = " "
                    score_parts.append(char)
                value = "".join(score_parts)

                if not _has_ascii_alnum(value):
                    continue

                if _is_persian_present(value):
                    continue

                wrapper_tokens = {
                    chars[index].token_index
                    for index in range(sub_start, sub_end)
                    if group[chars[index].token_index].kind in ("code", "paired")
                }
                if _run_needs_isolation(
                    value,
                    strip_paired=len(wrapper_tokens) <= 1,
                    seam_neutral=False,
                ):
                    raw_start, raw_end, paired = _expand_raw_span_for_code(
                        group, chars, sub_start, sub_end
                    )
                    spans.append((raw_start, raw_end, paired))

        group = []

    for token in tokens:
        if token.boundary:
            flush_group()
            continue
        group.append(token)

    flush_group()
    right_trim = (
        WRAP_RIGHT_TRIM_PERSIAN_CHARS
        if _is_persian_present(fragment)
        else " \t"
    )
    wrapped = _apply_wraps(working_fragment, spans, stats, right_trim_chars=right_trim)
    return wrapped.replace(_SPACE_SYMBOL_SENTINEL, SPACE_SYMBOL_REPLACEMENT)


def _process_rtl_fragment(
    fragment: str,
    *,
    stats: AutoBidiStats,
    warnings: list[AutoBidiWarning],
    line_no: int | None,
) -> str:
    if not fragment:
        return fragment

    tokens = _tokenize_rtl_fragment(
        fragment,
        stats=stats,
        warnings=warnings,
        line_no=line_no,
    )

    if len(tokens) == 1 and tokens[0].boundary and tokens[0].raw == fragment:
        return fragment

    return _process_tokens(tokens, fragment, stats)


def _split_table_cells(line: str) -> list[str] | None:
    if "|" not in line:
        return None

    parts: list[str] = []
    buffer: list[str] = []
    index = 0
    length = len(line)

    while index < length:
        char = line[index]

        if char == "\\" and index + 1 < length:
            buffer.append(line[index : index + 2])
            index += 2
            continue

        if char == "`":
            found = _find_matching_backticks(line, index)
            if found is not None:
                _close_start, close_end = found
                buffer.append(line[index:close_end])
                index = close_end
                continue

        if char == "<":
            tag_match = HTML_TAG_RE.match(line, index)
            if tag_match is not None:
                buffer.append(tag_match.group(0))
                index = tag_match.end()
                continue

        if char == "|":
            parts.append("".join(buffer))
            buffer = []
            index += 1
            continue

        buffer.append(char)
        index += 1

    parts.append("".join(buffer))
    return parts


def _is_table_separator(line: str) -> bool:
    return (
        re.fullmatch(
            r"\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*",
            line,
        )
        is not None
    )


# ---------------------------------------------------------------------------
# Line/document processing
# ---------------------------------------------------------------------------


def _update_fence_state(line: str, state: _DocumentState) -> bool:
    match = FENCE_RE.match(line)
    if match is None:
        return False

    marker = match.group(1)
    fence_char = marker[0]
    fence_length = len(marker)

    if state.fence_char is None:
        state.fence_char = fence_char
        state.fence_length = fence_length
        return True

    if fence_char == state.fence_char and fence_length >= state.fence_length:
        rest = line[match.end() :].strip()
        if rest == "":
            state.fence_char = None
            state.fence_length = 0
            return True

    return False


def _process_rtl_content_line(
    line: str,
    *,
    stats: AutoBidiStats,
    warnings: list[AutoBidiWarning],
    line_no: int | None,
) -> str:
    if not line.strip():
        return line

    callout_match = MARKDOWN_QUOTE_CALLOUT_RE.match(line)
    prefix_match = (
        callout_match if callout_match is not None else MARKDOWN_PREFIX_RE.match(line)
    )
    if prefix_match and prefix_match.end() >= len(line):
        return line

    if prefix_match and prefix_match.end() < len(line):
        return line[: prefix_match.end()] + _process_rtl_content_line(
            line[prefix_match.end() :],
            stats=stats,
            warnings=warnings,
            line_no=line_no,
        )

    if _is_table_separator(line):
        return line

    cells = _split_table_cells(line)
    if cells is not None and len(cells) > 1:
        return "|".join(
            _process_rtl_fragment(
                cell,
                stats=stats,
                warnings=warnings,
                line_no=line_no,
            )
            for cell in cells
        )

    return _process_rtl_fragment(
        line,
        stats=stats,
        warnings=warnings,
        line_no=line_no,
    )


def process_line_content(
    line: str,
    state: _DocumentState | None = None,
    *,
    stats: AutoBidiStats | None = None,
    warnings: list[AutoBidiWarning] | None = None,
    line_no: int | None = None,
) -> str:
    if state is None:
        state = _DocumentState()
    if stats is None:
        stats = AutoBidiStats()
    if warnings is None:
        warnings = []

    if state.fence_char is not None:
        if _update_fence_state(line, state):
            return line
        stats.skipped_fenced_line_count += 1
        return line

    if _update_fence_state(line, state):
        return line

    if state.in_html_comment:
        close = line.find("-->")
        if close == -1:
            return line
        state.in_html_comment = False
        head = line[: close + 3]
        tail = process_line_content(
            line[close + 3 :],
            state,
            stats=stats,
            warnings=warnings,
            line_no=line_no,
        )
        return head + tail

    if INDENTED_CODE_RE.match(line):
        stats.skipped_indented_code_count += 1
        return line

    if line.count("@@") % 2 != 0:
        if line_no is not None:
            warnings.append(
                AutoBidiWarning(
                    line_no,
                    "Odd number of @@ wrappers; line left unchanged.",
                )
            )
            stats.warning_count += 1
        _update_html_state_from_line(line, state)
        return line

    output: list[str] = []
    position = 0
    segment_start = 0

    def emit_segment(start: int, end: int) -> None:
        segment = line[start:end]
        if not segment:
            return

        if state.is_inside_rtl():
            output.append(
                _process_rtl_content_line(
                    segment,
                    stats=stats,
                    warnings=warnings,
                    line_no=line_no,
                )
            )
        else:
            if state.effective_direction() == "ltr" and segment.strip():
                stats.skipped_ltr_region_count += 1
            output.append(segment)

    while position < len(line):
        comment_start = line.find("<!--", position)
        tag_match = HTML_TAG_RE.search(line, position)

        next_is_comment = comment_start != -1 and (
            tag_match is None or comment_start <= tag_match.start()
        )

        if next_is_comment:
            emit_segment(segment_start, comment_start)
            close = line.find("-->", comment_start + 4)
            if close == -1:
                output.append(line[comment_start:])
                state.in_html_comment = True
                return "".join(output)
            output.append(line[comment_start : close + 3])
            position = close + 3
            segment_start = position
            continue

        if tag_match is None:
            break

        raw_tag = tag_match.group(0)

        if not _is_scope_changing_tag(raw_tag):
            position = tag_match.end()
            continue

        emit_segment(segment_start, tag_match.start())
        output.append(raw_tag)
        _apply_tag_to_state(raw_tag, state)
        position = tag_match.end()
        segment_start = position

    emit_segment(segment_start, len(line))
    return "".join(output)


def process_lines(lines: Iterable[str]) -> list[str]:
    state = _DocumentState()
    stats = AutoBidiStats()
    warnings: list[AutoBidiWarning] = []

    return [
        process_line_content(
            line,
            state,
            stats=stats,
            warnings=warnings,
            line_no=index + 1,
        )
        for index, line in enumerate(lines)
    ]


def _convert_forward(text: str) -> AutoBidiResult:
    warnings: list[AutoBidiWarning] = []
    stats = AutoBidiStats()
    state = _DocumentState()

    lines = text.splitlines(keepends=True)
    output: list[str] = []

    for line_no, raw_line in enumerate(lines, start=1):
        newline = ""
        content = raw_line

        for ending in ("\r\n", "\n", "\r"):
            if raw_line.endswith(ending):
                newline = ending
                content = raw_line[: -len(ending)]
                break

        try:
            processed = process_line_content(
                content,
                state,
                stats=stats,
                warnings=warnings,
                line_no=line_no,
            )
        except Exception as exc:
            warnings.append(
                AutoBidiWarning(
                    line_no,
                    f"Line skipped after error: {type(exc).__name__}: {exc}",
                )
            )
            stats.warning_count += 1
            processed = content
        output.append(processed + newline)

    new_text = "".join(output)
    return AutoBidiResult(
        text=new_text,
        changed=new_text != text,
        warnings=warnings,
        stats=stats,
    )


# ---------------------------------------------------------------------------
# Reverse mode
# ---------------------------------------------------------------------------


def _strip_added_padding(inner: str) -> str:
    if inner.startswith(" ") and inner.endswith(" ") and len(inner) >= 2:
        return inner[1:-1]
    return inner


def _reverse_line(line: str, state: _DocumentState) -> str:
    if state.fence_char is not None:
        _update_fence_state(line, state)
        return line

    if _update_fence_state(line, state):
        return line

    line, literal_islands = _protect_literal_islands(line)

    previous = None
    current = line

    while previous != current:
        previous = current
        current = BDI_WRAP_RE.sub(
            lambda match: _strip_added_padding(match.group("inner")),
            current,
        )

    previous = None

    while previous != current:
        previous = current
        current = ATAT_WRAP_RE.sub(
            lambda match: _strip_added_padding(match.group("inner")),
            current,
        )

    return _restore_literal_islands(current, literal_islands)


def _convert_reverse(text: str) -> AutoBidiResult:
    warnings: list[AutoBidiWarning] = []
    stats = AutoBidiStats()
    state = _DocumentState()

    lines = text.splitlines(keepends=True)
    output: list[str] = []

    for raw_line in lines:
        newline = ""
        content = raw_line

        for ending in ("\r\n", "\n", "\r"):
            if raw_line.endswith(ending):
                newline = ending
                content = raw_line[: -len(ending)]
                break

        output.append(_reverse_line(content, state) + newline)

    new_text = "".join(output)
    return AutoBidiResult(
        text=new_text,
        changed=new_text != text,
        warnings=warnings,
        stats=stats,
    )


# ---------------------------------------------------------------------------
# Public conversion entry points
# ---------------------------------------------------------------------------


def convert_text(text: str, *, reverse: bool = False) -> AutoBidiResult:
    if reverse:
        return _convert_reverse(text)
    return _convert_forward(text)


def forward(text: str) -> str:
    return _convert_forward(text).text


def reverse(text: str) -> str:
    return _convert_reverse(text).text


def process_text(text: str, *, reverse: bool = False) -> AutoBidiResult:
    return convert_text(text, reverse=reverse)


def process_text_only(text: str, *, reverse: bool = False) -> str:
    return convert_text(text, reverse=reverse).text


def make_unified_diff(
    original: str,
    updated: str,
    fromfile: str = "",
    tofile: str = "",
) -> str:
    return _build_diff(original, updated, fromfile, tofile)


def process_file(
    source: str | os.PathLike[str],
    *,
    output_path: str | os.PathLike[str] | None = None,
    in_place: bool = False,
    make_backup: bool = True,
    reverse: bool = False,
    logger: logging.Logger | None = None,
) -> AutoBidiFileResult:
    if output_path is not None and in_place:
        raise ValueError("output_path and in_place are mutually exclusive")
    return run_auto_bidi_on_file(
        source,
        output_path=output_path,
        in_place=in_place,
        make_backup=make_backup,
        reverse=reverse,
        logger=logger,
    )


# ---------------------------------------------------------------------------
# File IO
# ---------------------------------------------------------------------------


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _write_text_atomic(path: Path, text: str) -> None:
    directory = path.parent
    fd, tmp_name = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=str(directory))

    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.remove(tmp_name)


def _next_backup_path(source: Path) -> Path:
    candidate = source.with_suffix(source.suffix + ".bak")
    counter = 1

    while candidate.exists():
        candidate = source.with_suffix(source.suffix + f".bak{counter}")
        counter += 1

    return candidate


def _build_diff(original: str, new_text: str, from_label: str, to_label: str) -> str:
    diff_lines = difflib.unified_diff(
        original.splitlines(keepends=True),
        new_text.splitlines(keepends=True),
        fromfile=from_label,
        tofile=to_label,
    )
    return "".join(diff_lines)


def run_auto_bidi_on_file(
    source: str | os.PathLike[str],
    *,
    output_path: str | os.PathLike[str] | None = None,
    in_place: bool = False,
    make_backup: bool = True,
    reverse: bool = False,
    logger: logging.Logger | None = None,
) -> AutoBidiFileResult:
    active_logger = logger or LOGGER
    source = Path(source)
    original = _read_text(source)

    result = convert_text(original, reverse=reverse)
    diff = _build_diff(
        original,
        result.text,
        str(source),
        str(output_path) if output_path is not None else f"{source} (auto-bdi)",
    )

    written = False
    actual_output: Path | None = None
    backup_path: Path | None = None

    if output_path is not None:
        actual_output = Path(output_path)
        _write_text_atomic(actual_output, result.text)
        written = True
        active_logger.info("Auto-BDI wrote output file: %s", actual_output)
    elif in_place and result.changed:
        actual_output = source

        if make_backup:
            backup_path = _next_backup_path(source)
            shutil.copy2(source, backup_path)
            active_logger.info("Auto-BDI backup created: %s", backup_path)

        _write_text_atomic(source, result.text)
        written = True
        active_logger.info("Auto-BDI replaced original file: %s", source)
    elif in_place and not result.changed:
        actual_output = source
        active_logger.info("Auto-BDI found no changes: %s", source)

    active_logger.info(
        "Auto-BDI finished: changed=%s written=%s wrapped=%s warnings=%s",
        result.changed,
        written,
        result.stats.wrapped_count,
        result.stats.warning_count,
    )

    for warning in result.warnings:
        active_logger.warning("Auto-BDI warning: %s", warning)

    return AutoBidiFileResult(
        source_path=source,
        output_path=actual_output,
        original_text=original,
        result=result,
        diff=diff,
        written=written,
        backup_path=backup_path,
    )


def _default_output_path(source: Path) -> Path:
    if source.suffix:
        return source.with_name(f"{source.stem}.autobdi{source.suffix}")
    return source.with_name(f"{source.name}.autobdi.md")


def _print_file_result(file_result: AutoBidiFileResult) -> None:
    print()
    print("Auto-BDI result")
    print("----------------")
    print(f"source:   {file_result.source_path}")
    print(f"changed:  {file_result.result.changed}")
    print(f"written:  {file_result.written}")
    print(f"wrapped:  {file_result.result.stats.wrapped_count}")
    print(f"warnings: {file_result.result.stats.warning_count}")

    if file_result.output_path is not None:
        print(f"output:   {file_result.output_path}")

    if file_result.backup_path is not None:
        print(f"backup:   {file_result.backup_path}")

    if file_result.result.warnings:
        print()
        print("Warnings:")
        for warning in file_result.result.warnings:
            print(f"- {warning}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Auto-BDI for Markdown notes (forward/reverse).",
    )
    parser.add_argument("path", nargs="?", help="Markdown file path.")
    parser.add_argument("-o", "--output", help="Output file path.")
    parser.add_argument(
        "--in-place",
        action="store_true",
        help="Rewrite the source file.",
    )
    parser.add_argument(
        "--no-backup",
        action="store_true",
        help="Skip .bak backup on in-place.",
    )
    parser.add_argument(
        "--reverse",
        action="store_true",
        help="Strip wrappers instead of adding.",
    )
    parser.add_argument(
        "--diff",
        action="store_true",
        help="Print the unified diff.",
    )
    return parser


def _ask_source_path(argv: list[str]) -> Path | None:
    if len(argv) > 1:
        raw_path = argv[1].strip()
    else:
        raw_path = input("Markdown file path: ").strip().strip('"')

    if not raw_path:
        print("No file path entered.")
        return None

    source = Path(raw_path).expanduser()

    if not source.exists():
        print(f"File does not exist: {source}")
        return None

    if not source.is_file():
        print(f"Path is not a file: {source}")
        return None

    return source


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    if args.path:
        source = Path(args.path).expanduser()
    else:
        source = _ask_source_path(sys.argv if argv is None else argv)
        if source is None:
            return 2

    if not source.exists():
        print(f"File does not exist: {source}")
        return 2

    if not source.is_file():
        print(f"Path is not a file: {source}")
        return 2

    try:
        output_path: Path | None = None
        if args.output:
            output_path = Path(args.output).expanduser()
        elif not args.in_place:
            output_path = _default_output_path(source)

        file_result = run_auto_bidi_on_file(
            source,
            output_path=output_path,
            in_place=args.in_place,
            make_backup=not args.no_backup,
            reverse=args.reverse,
            logger=LOGGER,
        )

        _print_file_result(file_result)

        if args.diff:
            print()
            print(file_result.diff)

        return 0

    except OSError as exc:
        print(f"File error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
