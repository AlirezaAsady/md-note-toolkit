#!/usr/bin/env python3
"""Tests for the space symbol in md_reverse_gui.py: &nbsp; -> ␣ (U+2423).

Forward turns ␣ into &nbsp; inside the color step, so reverse must turn the
entity back, and only after every wrapper and span is gone.

Run from the my-md folder:
    python -m unittest tests.test_reverse_space_symbol
"""

import unittest

import md_color_gui
import md_reverse_gui

SYMBOL = md_reverse_gui.SPACE_SYMBOL
ENTITY = md_reverse_gui.SPACE_HTML
RULES = md_reverse_gui.parse_rules(md_reverse_gui.RULES)


def rev(lines, color=True, rtl=True, bdi=True, link=True, space=True):
    # Reverse pipeline: returns the output lines
    out, _warnings = md_reverse_gui.process(
        list(lines), RULES, color, rtl, set(), bdi, link, space
    )
    return out


def rev_text(text, **kwargs):
    return "\n".join(rev(text.split("\n"), **kwargs))


def forward(text):
    # Color stage only; drop the stylesheet link and the blank line after it
    out, _warnings = md_color_gui.process(text.splitlines(keepends=True))
    return "".join(out[2:]).rstrip("\n")


class TestEntityToSymbol(unittest.TestCase):
    def test_plain_prose(self):
        self.assertEqual(rev_text(f"متن{ENTITY}+ You"), f"متن{SYMBOL}+ You")

    def test_entity_only(self):
        self.assertEqual(rev_text(ENTITY), SYMBOL)

    def test_two_entities_on_one_line(self):
        self.assertEqual(
            rev_text(f"A{ENTITY}B and C{ENTITY}D"),
            f"A{SYMBOL}B and C{SYMBOL}D",
        )

    def test_symbol_is_untouched(self):
        self.assertEqual(rev_text(f"متن{SYMBOL}+ You"), f"متن{SYMBOL}+ You")

    def test_checkbox_off_keeps_the_entity(self):
        self.assertEqual(rev_text(ENTITY, space=False), ENTITY)


class TestOrder(unittest.TestCase):
    def test_bdi_wrapper_is_removed_before_the_entity_converts(self):
        # The <bdi> pair must be gone first, so no ␣ ends up inside a tag
        self.assertEqual(rev_text(f"<bdi>من{ENTITY}+ You</bdi>"), f"من{SYMBOL}+ You")

    def test_entity_inside_a_colored_span_round_trips(self):
        # Forward writes the entity before it builds the span, so reverse must
        # unwrap the span first and convert the entity afterwards
        self.assertEqual(rev_text(f'<span class="r">من{ENTITY}</span>'), f"^^من{SYMBOL}^^")

    def test_highlight_span_round_trips(self):
        self.assertEqual(rev_text(f'<span class="hy">A{ENTITY}B</span>'), f"!!A{SYMBOL}B!!")

    def test_symbol_in_a_details_title_round_trips(self):
        out = rev(
            [
                '<details dir="rtl">',
                "",
                f"<summary>من{ENTITY}+ x</summary>",
                "",
                '<div dir="ltr">',
                "",
                "</div>",
                "</details>",
                "",
            ]
        )
        self.assertIn(f"^! من{SYMBOL}+ x", out)


class TestProtectedPlaces(unittest.TestCase):
    def test_inline_code_is_kept(self):
        self.assertEqual(rev_text(f"`{ENTITY}` code"), f"`{ENTITY}` code")

    def test_double_backtick_code_is_kept(self):
        self.assertEqual(rev_text(f"``{ENTITY}`` code"), f"``{ENTITY}`` code")

    def test_fenced_code_is_kept(self):
        out = rev(["```", ENTITY, "```"])
        self.assertEqual(out, ["```", ENTITY, "```"])

    def test_heading_is_skipped(self):
        # Forward never converts inside a heading, so reverse must not either
        self.assertEqual(rev_text(f"## head {ENTITY}"), f"## head {ENTITY}")

    def test_escape_entity_is_untouched(self):
        self.assertEqual(rev_text("&#x2423; escape"), "&#x2423; escape")

    def test_attribute_is_untouched(self):
        self.assertEqual(rev_text(f'<img alt="{ENTITY}"> tag'), f'<img alt="{ENTITY}"> tag')


class TestRoundTrip(unittest.TestCase):
    def test_plain_line(self):
        line = f"من{SYMBOL}+ You"
        self.assertEqual(rev_text(forward(line)), line)

    def test_colored_line(self):
        line = f"^^من{SYMBOL}^^ متن"
        self.assertEqual(rev_text(forward(line)), line)

    def test_highlighted_line(self):
        line = f"!!A{SYMBOL}B!!"
        self.assertEqual(rev_text(forward(line)), line)

    def test_long_space_run(self):
        line = f"A{SYMBOL}{SYMBOL}{SYMBOL}B"
        self.assertEqual(rev_text(forward(line)), line)

    def test_line_without_the_symbol_is_unchanged(self):
        line = "^^قرمز^^ و !!زرد!!"
        self.assertEqual(rev_text(forward(line)), line)


if __name__ == "__main__":
    unittest.main()
