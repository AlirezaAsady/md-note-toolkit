from __future__ import annotations

import importlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from md_autobidi import (
    AutoBidiResult,
    _mask_literal_regions,
    analyze_brackets,
    convert_text,
    forward,
    make_unified_diff,
    needs_bdi,
    process_file,
    process_line_content,
    process_text,
    process_text_only,
    reverse,
    wrap_bdi,
)

BDI_RE = re.compile(r"<bdi>.*?</bdi>", re.IGNORECASE)
# Private sample notes are never shipped. Point MD_AUTOBIDI_SAMPLES at the
# folder that holds my_bdi.md and my_bdi_1.md, or copy both files into
# examples/. Without them the sample test is skipped, not failed.
SAMPLE_DIR = Path(
    os.environ.get("MD_AUTOBIDI_SAMPLES")
    or Path(__file__).resolve().parent.parent / "examples"
)
SOURCE_SAMPLE = SAMPLE_DIR / "my_bdi_1.md"
MANUAL_SAMPLE = SAMPLE_DIR / "my_bdi.md"


def rtl_doc(text: str) -> str:
    return '<div dir="rtl">\n' + text + "\n</div>\n"


def converted_line(text: str) -> str:
    return forward(rtl_doc(text)).splitlines()[1]


# ---------------------------------------------------------------------------
# Core decision table
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "::",
        "--",
        "+",
        ";",
        "()[]",
        "time (t)",
        "func(x)",
        "'a' + 'b'",
        "upsert: DO NOTHING",
        "a = true value",
        "SELECT DISTINCT ON (x) ... FROM t",
        "ROW_NUMBER() + CTE + WHERE rn = 1",
        "INSERT ... ON CONFLICT",
        "x::text",
        "AttributeError",
        "is_published",
        "COUNT(*) FILTER (WHERE ...)",
        "COUNT(*) FILTER (WHERE ())",
        "1.",
        "Enum.",
        "ISNULL(a, b",
        "ISNULL(a, b)",
        "COALESCE(a, b)",
        "CAST(x AS VARCHAR(20))",
        "ORDER BY x DESC",
        "LIMIT 5 OFFSET 5",
        "WHERE is_published = 1",
        "RETURNING id",
        "DO UPDATE SET x = EXCLUDED.x",
        "__dict__",
        "__init__",
        "___init___",
        "____init____",
        "_private_",
        "`__dict__`",
        "",
        "   ",
    ],
)
def test_no_wrapper(value: str) -> None:
    assert needs_bdi(value) is False


@pytest.mark.parametrize(
    "value",
    [
        "GETDATE()",
        "now()",
        "COUNT(*)",
        "func(_)",
        "CROSS APPLY (...)",
        "CROSS JOIN LATERAL (...)",
        "SELECT TOP (1) ...",
        "LIKE '%SQL%'",
        "ILIKE '%sql%'",
        "\\c pg_course",
        "__init",
        "init__",
        "__init___",
        "().__init__",
        "= true",
        "= true value",
        "SELECT TOP (1) ... .",
        "CROSS APPLY (())",
        "(WHERE ())",
        "upsert:",
        "SELECT DISTINCT ON (x) ...",
        "ISNULL a, b)",
        "func([value)",
    ],
)
def test_wrapper(value: str) -> None:
    assert needs_bdi(value) is True


def test_bracket_analysis() -> None:
    result = analyze_brackets("GETDATE()")
    assert result.has_weightless_pair is True
    assert result.is_unbalanced is False

    result = analyze_brackets("ISNULL a, b)")
    assert result.is_unbalanced is True


def test_wrap_bdi_keeps_padding_outside() -> None:
    assert wrap_bdi("GETDATE()") == "<bdi> GETDATE() </bdi>"


def test_custom_paired_markers_are_kept_intact() -> None:
    assert converted_line("!!upsert:!!") == "<bdi> !!upsert:!! </bdi>"
    assert converted_line("^^= true^^") == "<bdi> ^^= true^^ </bdi>"
    assert converted_line("متن !!upsert:!! متن") == "متن !!upsert:!! متن"
    assert converted_line("!!plain!!") == "!!plain!!"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("-v", "<bdi> -v </bdi>"),
        ("- v", "- v"),
        ("متن -v", "متن <bdi> -v </bdi>"),
        ("--v", "<bdi> --v </bdi>"),
        ("--", "--"),
        ("| - v |", "| <bdi> - v </bdi> |"),
    ],
)
def test_dash_prefixed_cases(source: str, expected: str) -> None:
    assert converted_line(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("# Python Classes, Part 2", "# Python Classes, Part 2"),
        ("## Python Classes, Part 2", "## Python Classes, Part 2"),
        ("#Python Classes, Part 2", "<bdi> #Python Classes, Part 2 </bdi>"),
        ("| # Python |", "| <bdi> # Python </bdi> |"),
        ("> [!NOTE] ", "> [!NOTE] "),
        ("> [!NOTE]", "> [!NOTE]"),
        (">> [!NOTE] ", ">> [!NOTE] "),
        ("> [!NOTE] someText", "> [!NOTE] someText"),
        ("> [!NOTE] Inheritance, Polymorphism", "> [!NOTE] Inheritance, Polymorphism"),
    ],
)
def test_markdown_line_start_markers(source: str, expected: str) -> None:
    assert converted_line(source) == expected


# ---------------------------------------------------------------------------
# Sentence level bracket ownership
# ---------------------------------------------------------------------------


def test_persian_owned_paren_is_not_wrapped() -> None:
    source = "خروجیش timestamptz است (با timezone)"
    assert converted_line(source) == source
    assert "<bdi>" not in converted_line(source)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("time (t)", "time (t)"),
        ("`::`", "`::`"),
        ("`'a' + 'b'`", "`'a' + 'b'`"),
        ("= true", "<bdi> = true </bdi>"),
        ("= true value", "<bdi> = true value </bdi>"),
        ("a = true value", "a = true value"),
        ("upsert:", "<bdi> upsert: </bdi>"),
        ("upsert: DO NOTHING", "upsert: DO NOTHING"),
        ("ISNULL(a, b", "ISNULL(a, b"),
        ("now()", "<bdi> now() </bdi>"),
        ("`now()`", "<bdi> `now()` </bdi>"),
        ("ISNULL a, b)", "<bdi> ISNULL a, b) </bdi>"),
        ("`Enum`.", "<bdi> `Enum`. </bdi>"),
        ("1. Inheritance", "1. Inheritance"),
        (
            "[1. Inheritance (ارث بری)](#1-inheritance-ارث-بری)",
            "[1. Inheritance (ارث بری)](#1-inheritance-ارث-بری)",
        ),
        ("**composition** یعنی رابطه", "**composition** یعنی رابطه"),
        ("**iterable**", "**iterable**"),
        ("**با Enum:**", "**با Enum:**"),
        ("**با Enum-**", "<bdi> **با Enum-** </bdi>"),
        ("خروجی -q :", "خروجی <bdi> -q </bdi> :"),
        ("متن `now()` ←", "متن <bdi> `now()` </bdi> ←"),
        ("متن `if playlist:` متن", "متن <bdi> `if playlist:` </bdi> متن"),
        ("متن `if playlist:` : است", "متن <bdi> `if playlist:` </bdi> : است"),
        ("متن `if playlist.` متن", "متن <bdi> `if playlist.` </bdi> متن"),
        ("متن `self.` متن", "متن <bdi> `self.` </bdi> متن"),
        ("**iterable** متن", "**iterable** متن"),
        ("**متن**", "**متن**"),
        ("**a** **b**", "**a** **b**"),
        ("**iterable** → `__iter__`", "<bdi> **iterable** → `__iter__` </bdi>"),
        ("> `super()` یعنی کلاس بعدی", "> <bdi> `super()` </bdi> یعنی کلاس بعدی"),
        ("1. فقط یک عملیات", "1. فقط یک عملیات"),
    ],
)
def test_line_level_examples(source: str, expected: str) -> None:
    assert converted_line(source) == expected


def test_bdi_stays_outside_backticks() -> None:
    result = converted_line("`GETDATE()`")
    assert result == "<bdi> `GETDATE()` </bdi>"
    assert "`<bdi>" not in result


def test_existing_bdi_is_preserved() -> None:
    source = "<bdi> `GETDATE()` </bdi>"
    assert process_line_content(source) == source
    assert forward(rtl_doc(source)) == rtl_doc(source)


# A tag written inside an inline code span, or inside an HTML comment, is text
# the reader sees; it is not markup. Pairing must skip it, otherwise the real
# <bdi> never matches its closing tag and every pass wraps the same span again.
NESTED_BDI_SOURCES = [
    "تگ `<bdi>` را دستی بگذار",
    "متن `a = (b)` و `<bdi>` اینجا",
    "متن `<span>` و `x` اینجا",
    "<!-- <bdi> --> مسیر /etc/hosts",
]


@pytest.mark.parametrize("source", NESTED_BDI_SOURCES)
def test_literal_tag_does_not_nest_existing_bdi(source: str) -> None:
    once = forward(rtl_doc(source))
    assert forward(once) == once
    assert "<bdi> <bdi>" not in once


@pytest.mark.parametrize("source", NESTED_BDI_SOURCES)
def test_literal_tag_round_trips(source: str) -> None:
    doc = rtl_doc(source)
    assert reverse(forward(doc)) == doc


def test_code_span_tag_still_gets_its_own_wrapper() -> None:
    once = forward(rtl_doc("تگ `<bdi>` را دستی بگذار"))
    assert once.splitlines()[1] == "تگ <bdi> `<bdi>` </bdi> را دستی بگذار"


def test_code_span_with_parens_keeps_its_decision() -> None:
    source = rtl_doc("متن `a = (b)` و `x` اینجا")
    once = forward(source)
    assert once.splitlines()[1] == "متن <bdi> `a = (b)` </bdi> و `x` اینجا"
    assert reverse(once) == source


def test_mask_literal_regions_keeps_every_offset() -> None:
    text = "fa `<bdi>` fa <!-- <bdi> -->"
    masked = _mask_literal_regions(text)
    assert len(masked) == len(text)
    assert "<" not in masked


# ---------------------------------------------------------------------------
# Document behaviour
# ---------------------------------------------------------------------------


def test_forward_is_idempotent() -> None:
    source = rtl_doc("متن `GETDATE()` و __init__")
    once = forward(source)
    assert forward(once) == once


def test_reverse_round_trip() -> None:
    source = rtl_doc("متن `GETDATE()` و __init__")
    assert reverse(forward(source)) == source


def test_outside_rtl_is_unchanged() -> None:
    source = "Outside RTL: `GETDATE()`\n"
    result: AutoBidiResult = convert_text(source)
    assert result.text == source
    assert result.changed is False


def test_html_and_code_regions_are_protected() -> None:
    source = (
        '<div dir="rtl">\n'
        "```python\n"
        "GETDATE()\n"
        "```\n"
        'LIMIT <span class="hy">آخر</span> و `now()`\n'
        "</div>\n"
    )
    result = forward(source)
    assert "```python\nGETDATE()\n```" in result
    assert '<span class="hy">آخر</span>' in result
    assert "<bdi> `now()` </bdi>" in result


def test_table_cells_do_not_cross_boundaries() -> None:
    source = '<div dir="rtl">\n| `GETDATE()` | `now()` | متن |\n</div>\n'
    expected = (
        '<div dir="rtl">\n'
        "| <bdi> `GETDATE()` </bdi> | <bdi> `now()` </bdi> | متن |\n"
        "</div>\n"
    )
    assert forward(source) == expected


def test_bold_pair_in_table_cell_wraps_whole_pair() -> None:
    source = '<div dir="rtl">\n| **iterable** → `__iter__` | متن |\n</div>\n'
    expected = (
        '<div dir="rtl">\n'
        "| <bdi> **iterable** → `__iter__` </bdi> | متن |\n"
        "</div>\n"
    )
    assert forward(source) == expected


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def test_public_api_aliases() -> None:
    assert process_text("GETDATE()").changed is False
    assert process_text_only(rtl_doc("GETDATE()")) == forward(rtl_doc("GETDATE()"))
    diff = make_unified_diff("a\n", "b\n", fromfile="old", tofile="new")
    assert "--- old" in diff and "+++ new" in diff
    assert callable(process_file)


def test_md_batch_imports() -> None:
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    module = importlib.import_module("md_batch")
    assert module.AUTO_BDI is True


def test_process_file_diff_only_does_not_write(tmp_path: Path) -> None:
    source_path = tmp_path / "note.md"
    original = rtl_doc("متن `GETDATE()`")
    source_path.write_text(original, encoding="utf-8", newline="")
    result = process_file(source_path)
    assert result.written is False
    assert source_path.read_text(encoding="utf-8") == original
    assert result.diff


def test_process_file_rejects_output_and_in_place(tmp_path: Path) -> None:
    source_path = tmp_path / "note.md"
    source_path.write_text("text", encoding="utf-8")
    with pytest.raises(ValueError):
        process_file(source_path, output_path=tmp_path / "out.md", in_place=True)


# ---------------------------------------------------------------------------
# Exact sample note
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    not (SOURCE_SAMPLE.exists() and MANUAL_SAMPLE.exists()),
    reason="sample notes are not available",
)
def test_sample_matches_manual_wrapper_placement() -> None:
    original = SOURCE_SAMPLE.read_text(encoding="utf-8")
    manual_lines = MANUAL_SAMPLE.read_text(encoding="utf-8").splitlines()
    result = convert_text(reverse(original))

    assert result.stats.wrapped_count == 13
    output_lines = result.text.splitlines()

    def core(wrapper: str) -> str:
        return re.sub(r"^<bdi>\s*|\s*</bdi>$", "", wrapper, flags=re.IGNORECASE)

    for index in range(4, 23):
        expected = [core(w) for w in BDI_RE.findall(manual_lines[index])]
        actual = [core(w) for w in BDI_RE.findall(output_lines[index])]
        for wrapper in expected:
            assert wrapper in actual

    paired_dunder_line = output_lines[23]
    assert "`__itin__`" in paired_dunder_line
    assert "<bdi> `__itin__` </bdi>" not in paired_dunder_line
    assert "<bdi> `__itin--` </bdi>" in paired_dunder_line
    assert "<bdi> `--itin__` </bdi>" in paired_dunder_line

    assert "<bdi> `= true` </bdi>" in result.text
    assert "<bdi> `SELECT DISTINCT ON (x) ...` </bdi>" in result.text
    assert reverse(result.text) == reverse(original)


# ---------------------------------------------------------------------------
# Malformed inline markers: no hang, no content loss
# ---------------------------------------------------------------------------


MALFORMED_CASES = [
    # unmatched backticks (the py_classes_09 hang)
    "`",
    "`متن",
    "متن `",
    "متن ` تک",
    "`a` و `b",
    "`a` `b` `c",
    "`" * 50,
    "a" * 200 + "`",
    "`@@",
    "@@`",
    "> `",
    "> ```python",
    "\\`",
    # fenced lines are skipped, not warned
    "```",
    "```python",
    # unmatched angle brackets
    "<",
    "a < b",
    "<span",
    "</span",
    "<bdi>متن",
    "</bdi>",
    '<span title="`">x</span>',
    # other inline markers
    "@@",
    "@@ x",
    "**",
    "**متن",
    "![alt",
    "![alt](",
    "[link](x",
    "|",
    "| `a | b",
    "| a | `b",
    "~~~",
    "---",
    # single and nested parentheses
    "(",
    ")",
    "((()))",
    "())(",
    "())(()",
]


@pytest.mark.parametrize("source", MALFORMED_CASES)
def test_malformed_inline_markers_are_preserved(source: str) -> None:
    document = rtl_doc(source)
    result = convert_text(document)
    assert result.text == document
    assert result.stats.warning_count == len(result.warnings)


def test_malformed_lines_do_not_poison_following_lines() -> None:
    source = (
        '<div dir="rtl">\n'
        "خط ` باز\n"
        "`a` بسته\n"
        "> ```python\n"
        "بعد از فنس\n"
        "</div>\n"
    )
    result = convert_text(source)
    assert result.text == source
    assert [str(warning) for warning in result.warnings] == [
        "Line 2: Unmatched inline marker; left as plain text.",
        "Line 4: Unmatched inline marker; left as plain text.",
    ]


_HANG_PROBE_CHILD = r"""
import json
import sys

sys.path.insert(0, sys.argv[1])
import md_autobidi as m

for case in json.load(sys.stdin):
    source = '<div dir="rtl">\n' + case + '\n</div>\n'
    result = m.convert_text(source)
    print(len(result.text.splitlines()))
"""


def test_malformed_inline_markers_never_hang() -> None:
    root = str(Path(__file__).resolve().parents[1])
    completed = subprocess.run(
        [sys.executable, "-c", _HANG_PROBE_CHILD, root],
        input=json.dumps(MALFORMED_CASES, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.split() == ["3"] * len(MALFORMED_CASES)


# ---------------------------------------------------------------------------
# Persian ownership: anything glued without a normal space belongs to Persian
# ---------------------------------------------------------------------------

SPACE_SYMBOL = "\u2423"

GLUED_PUNCTUATION_CASES = [
    ("متن+ A", "متن+ A"),
    ("متن! A", "متن! A"),
    ("متن# A", "متن# A"),
    ("متن$ A", "متن$ A"),
    ("متن% A", "متن% A"),
    ("متن^ A", "متن^ A"),
    ("متن& A", "متن& A"),
    ("متن* A", "متن* A"),
    ("متن- A", "متن- A"),
    ("متن/ A", "متن/ A"),
    ("متن\\ A", "متن\\ A"),
    ("متن: A", "متن: A"),
    ("متن; A", "متن; A"),
    ("متن, A", "متن, A"),
    ("متن. A", "متن. A"),
    ("متن? A", "متن? A"),
    ("متن= A", "متن= A"),
    ("متن@ A", "متن@ A"),
    ("متن~ A", "متن~ A"),
    ("متن) A", "متن) A"),
    ("متن( A", "متن( A"),
    ("متن[ A", "متن[ A"),
    ("متن{ A", "متن{ A"),
    ('متن" A', 'متن" A'),
    ("متن' A", "متن' A"),
]


@pytest.mark.parametrize(("source", "expected"), GLUED_PUNCTUATION_CASES)
def test_glued_punctuation_is_persian_owned(source: str, expected: str) -> None:
    assert converted_line(source) == expected


GLUED_ENGLISH_CASES = [
    ("متنA B", "متنA B"),
    ("متنA+B", "متنA+B"),
    ("متنA-B C", "متنA-B C"),
    ("متنA + B", "متنA <bdi> + B </bdi>"),
    ("متنA-B + C", "متنA-B <bdi> + C </bdi>"),
]


@pytest.mark.parametrize(("source", "expected"), GLUED_ENGLISH_CASES)
def test_glued_english_is_persian_owned(source: str, expected: str) -> None:
    assert converted_line(source) == expected


SPACE_SYMBOL_CASES = [
    (f"من{SPACE_SYMBOL}+ You", "من&nbsp;+ You"),
    (f"من+ {SPACE_SYMBOL}You", "من+ &nbsp;You"),
    (f"من{SPACE_SYMBOL}{SPACE_SYMBOL}+ You", "من&nbsp;&nbsp;+ You"),
    (f"متن{SPACE_SYMBOL}+ A", "متن&nbsp;+ A"),
    ("من&nbsp;+ You", "من&nbsp;+ You"),
    ("من&#160;+ You", "من&#160;+ You"),
    ("من<span>&nbsp;</span>+ You", "من<span>&nbsp;</span>+ You"),
    (
        "من <span>&nbsp;</span>+ You",
        "من <span>&nbsp;</span><bdi> + You </bdi>",
    ),
    (f"A{SPACE_SYMBOL}B", "A&nbsp;B"),
]


@pytest.mark.parametrize(("source", "expected"), SPACE_SYMBOL_CASES)
def test_space_symbol_and_space_entities(source: str, expected: str) -> None:
    assert converted_line(source) == expected


PERSIAN_WORD_END_CASES = [
    ("EX:محتوا", "EX:محتوا"),
    ("فارسی:متن", "فارسی:متن"),
    ("ما...+ ali", "ما...+ ali"),
    (f"ما{SPACE_SYMBOL}+ ali", "ما&nbsp;+ ali"),
    ("محتوا!@#$%^&* - A", "محتوا!@#$%^&* <bdi> - A </bdi>"),
    ("علی+ +a", "علی+ <bdi> +a </bdi>"),
]


@pytest.mark.parametrize(("source", "expected"), PERSIAN_WORD_END_CASES)
def test_persian_word_ends_at_first_normal_space(source: str, expected: str) -> None:
    assert converted_line(source) == expected


NORMAL_SPACE_CASES = [
    ("شمارنده + 1", "شمارنده <bdi> + 1 </bdi>"),
    ("شمارنده  + 1", "شمارنده  <bdi> + 1 </bdi>"),
    ("خروجی : 42 rows", "خروجی : 42 rows"),
    ("دستور -q", "دستور <bdi> -q </bdi>"),
    ("خروجی :  42 rows", "خروجی :  42 rows"),
]


@pytest.mark.parametrize(("source", "expected"), NORMAL_SPACE_CASES)
def test_normal_space_still_separates(source: str, expected: str) -> None:
    assert converted_line(source) == expected


# A neutral is Persian-owned when no U+0020 separates it from a Persian word;
# the space symbol and its entity do not separate. A colon that touches a space
# or a Persian character on such a line is transparent: outside the candidate,
# never the reason for a wrapper. A wrapper appears only when the Latin part
# needs isolation by its own rules - "UPSERT : DO NOTHING" has no edge neutral,
# so it is never wrapped, but "-q (quiet)" has a leading dash and is wrapped.
GLUED_TAIL_CASES = [
    # transparent colon with the space symbol: label, value, and a Python name
    ("تعداد ردیف :" + SPACE_SYMBOL + "42 rows", "تعداد ردیف :&nbsp;42 rows"),
    ("کلید :" + SPACE_SYMBOL + "__name__", "کلید :<bdi> &nbsp;__name__ </bdi>"),
    ("UPSERT:" + SPACE_SYMBOL + "DO NOTHING", "UPSERT:&nbsp;DO NOTHING"),
    # the dash, not the colon, is the reason for the wrapper
    (
        "دستور -q (quiet) :" + SPACE_SYMBOL + "فقط",
        "دستور <bdi> -q (quiet) </bdi> :&nbsp;فقط",
    ),
    ("دستور -q (quiet) : فقط", "دستور <bdi> -q (quiet) </bdi> : فقط"),
    # both spellings of a SQL keyword stay unwrapped inside a Persian sentence
    ("دستور UPSERT: را بزن", "دستور UPSERT: را بزن"),
    ("دستور UPSERT : را بزن", "دستور UPSERT : را بزن"),
    # unchanged neighbours: a path needs its own wrapper, a symbol before the
    # colon belongs to the Persian side
    ("مسیر /etc/hosts", "مسیر <bdi> /etc/hosts </bdi>"),
    ("خروجی" + SPACE_SYMBOL + ": 42 rows", "خروجی&nbsp;: 42 rows"),
]


@pytest.mark.parametrize(("source", "expected"), GLUED_TAIL_CASES)
def test_neutral_glued_to_persian_leaves_the_wrapper(
    source: str, expected: str
) -> None:
    assert converted_line(source) == expected


def test_table_cell_colon_still_wraps() -> None:
    # no Persian in either cell, so the colon keeps its weight-zero edge
    assert converted_line("| UPSERT : | UPSERT: |") == (
        "| <bdi> UPSERT : </bdi> | <bdi> UPSERT: </bdi> |"
    )
    assert converted_line("| self. | upsert. |") == (
        "| <bdi> self. </bdi> | <bdi> upsert. </bdi> |"
    )


def test_no_persian_still_uses_old_rules() -> None:
    assert converted_line("-v") == "<bdi> -v </bdi>"
    assert converted_line("A+B") == "A+B"
    assert converted_line(f"A{SPACE_SYMBOL}B") == "A&nbsp;B"


def test_space_symbol_is_protected_in_code_and_bdi() -> None:
    assert converted_line("متن `A+B`") == "متن `A+B`"
    assert converted_line("متن ``A+B``") == "متن ``A+B``"
    assert converted_line("<bdi> متن\u2423+ A </bdi>") == "<bdi> متن\u2423+ A </bdi>"
    assert converted_line("متن <span>\u2423</span>") == "متن <span>\u2423</span>"


def test_space_symbol_escape_entity_is_not_touched() -> None:
    source = "متن &#x2423;+ A"
    assert converted_line(source) == source


def test_fenced_code_does_not_convert_space_symbol() -> None:
    source = '<div dir="rtl">\n```\nمن\u2423+ A\n```\n</div>\n'
    assert forward(source) == source


def test_space_symbol_forward_is_idempotent() -> None:
    source = rtl_doc(f"من{SPACE_SYMBOL}+ You")
    once = forward(source)
    assert once == rtl_doc("من&nbsp;+ You")
    assert forward(once) == once


def test_space_symbol_reverse_keeps_entity() -> None:
    source = rtl_doc(f"من{SPACE_SYMBOL}+ You")
    assert reverse(forward(source)) == rtl_doc("من&nbsp;+ You")


def test_persian_parenthesis_does_not_own_inner_code() -> None:
    source = "اگر هر کلاس مستقیم والدش را صدا بزند (نه `super()`), یا"
    expected = "اگر هر کلاس مستقیم والدش را صدا بزند " "(نه <bdi> `super()` </bdi>), یا"
    assert converted_line(source) == expected


def test_persian_parenthesis_after_code_stays_outside() -> None:
    source = "عمدتا داده است → `@dataclass` (اگر نباید عوض شود، `frozen=True`)."
    expected = (
        "عمدتا داده است → <bdi> `@dataclass` </bdi> "
        "(اگر نباید عوض شود، `frozen=True`)."
    )
    assert converted_line(source) == expected


def test_arrow_stays_outside_wrapper() -> None:
    assert converted_line("متن → `now()`") == "متن → <bdi> `now()` </bdi>"


def test_seam_colon_stays_outside_wrapper() -> None:
    assert converted_line("نکته غیرمنتظره : `super()` داخل `Left`") == (
        "نکته غیرمنتظره : <bdi> `super()` </bdi> داخل `Left`"
    )


def test_dunder_before_left_arrow_and_persian_stays_unwrapped() -> None:
    assert converted_line("- `__repr__` ← برای") == "- `__repr__` ← برای"


def test_dunder_units_with_arrows_still_wrap() -> None:
    assert (
        converted_line("- **iterable** ← `__iter__` دارد و یک iterator برمیگرداند.")
        == "- <bdi> **iterable** ← `__iter__` </bdi> دارد و یک iterator برمیگرداند."
    )
    assert converted_line("`__call__` → object مثل تابع") == (
        "<bdi> `__call__` → object </bdi> مثل تابع"
    )
    assert converted_line("`__enter__`, `__exit__` → پشتیبانی") == (
        "<bdi> `__enter__`, `__exit__` </bdi> → پشتیبانی"
    )


def test_standalone_persian_parenthesis_keeps_code_isolated() -> None:
    assert converted_line("(نه `super()`), یا") == "(نه <bdi> `super()` </bdi>), یا"
    assert converted_line("متن(نه `super()`)") == "متن(نه <bdi> `super()` </bdi>)"


def test_space_symbol_before_colon_does_not_wrap_heading_tail() -> None:
    source = f"در این بخش{SPACE_SYMBOL}: Inheritance"
    result = converted_line(source)
    assert result == "در این بخش&nbsp;: Inheritance"
    assert "<bdi>" not in result


def test_paired_dunder_inside_quotes_is_transparent() -> None:
    assert converted_line('سلام من `"__in it__"` هستم') == 'سلام من `"__in it__"` هستم'
    assert (
        converted_line('سلام من `"__in + it__"` هستم') == 'سلام من `"__in + it__"` هستم'
    )


def test_incomplete_dunder_inside_quotes_is_wrapped() -> None:
    assert (
        converted_line('سلام من `"__in + it"` هستم')
        == 'سلام من <bdi> `"__in + it"` </bdi> هستم'
    )


def test_paired_dunder_does_not_split_a_quoted_expression() -> None:
    assert (
        converted_line('سلام من `"().__init__"` هستم')
        == 'سلام من <bdi> `"().__init__"` </bdi> هستم'
    )


def test_paired_dunder_count_must_match() -> None:
    assert converted_line("__dict__") == "__dict__"
    assert converted_line("___init___") == "___init___"
    assert converted_line("__init") == "<bdi> __init </bdi>"
    assert converted_line("init__") == "<bdi> init__ </bdi>"
    assert converted_line("__init___") == "<bdi> __init___ </bdi>"
    assert converted_line("().__dict__") == "<bdi> ().__dict__ </bdi>"
