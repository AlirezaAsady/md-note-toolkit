#!/usr/bin/env python3
"""Tests for md_bdi_reverse.py: remove generated <bdi> and @@ wrappers.

Run from the my-md folder:  python -m unittest test_md_batch test_bidi_reverse
"""

import unittest

import md_bdi_reverse as bdi_reverse
import md_color_gui


def reverse(text):
    logs = []
    output, count = bdi_reverse.reverse_bdi_markdown(text, on_log=logs.append)
    return output, logs, count


class TestBidiReverseConverts(unittest.TestCase):
    def test_simple_cell(self):
        out, logs, count = reverse("| <bdi>GETDATE()</bdi> | col |")
        self.assertEqual(out, "| GETDATE() | col |")
        self.assertEqual(count, 0)
        self.assertEqual(logs, [])

    def test_generated_padding_is_removed(self):
        out, _, count = reverse("<bdi> `now()` </bdi>")
        self.assertEqual(out, "`now()`")
        self.assertEqual(count, 0)

    def test_two_wrappers_on_one_line(self):
        out, _, _ = reverse("<bdi>a</bdi> and <bdi>b</bdi>")
        self.assertEqual(out, "a and b")

    def test_span_inside_bdi_is_kept(self):
        out, _, _ = reverse('<bdi><span class="hy">x</span></bdi>')
        self.assertEqual(out, '<span class="hy">x</span>')

    def test_pipe_inside_inline_code_is_allowed(self):
        out, _, _ = reverse("<bdi>`a|b`</bdi>")
        self.assertEqual(out, "`a|b`")

    def test_at_marker_is_removed(self):
        out, _, _ = reverse("| @@ a @@ | b |")
        self.assertEqual(out, "| a | b |")

    def test_arbitrary_at_at_is_not_a_marker(self):
        out, _, _ = reverse("@@version")
        self.assertEqual(out, "@@version")

    def test_nested_bdi_is_fully_unwrapped(self):
        out, _, _ = reverse("<bdi>a<bdi>b</bdi>c</bdi>")
        self.assertEqual(out, "abc")

    def test_empty_bdi_is_removed(self):
        out, _, _ = reverse("<bdi></bdi>")
        self.assertEqual(out, "")

    def test_bdi_with_attribute_is_unwrapped(self):
        out, _, _ = reverse('<bdi dir="ltr">x</bdi>')
        self.assertEqual(out, "x")


class TestBidiReverseWarnings(unittest.TestCase):
    def assert_untouched(self, text, code):
        out, logs, count = reverse(text)
        self.assertEqual(out, text)
        self.assertEqual(count, 1)
        self.assertEqual([entry.code for entry in logs], [code])
        return logs[0]

    def test_open_without_close(self):
        entry = self.assert_untouched("<bdi>x", "UNCLOSED_BDI")
        self.assertEqual(entry.line, 1)
        self.assertEqual(entry.column, 1)

    def test_stray_close(self):
        self.assert_untouched("</bdi>", "ORPHAN_BDI_CLOSE")

    def test_unclosed_at_marker(self):
        self.assert_untouched("@@ x", "UNCLOSED_AT_MARKER")

    def test_log_is_display_formatted(self):
        entry = self.assert_untouched("<bdi>x", "UNCLOSED_BDI")
        formatted = bdi_reverse.format_log(entry)
        self.assertIn("[WARNING]", formatted)
        self.assertIn("no matching closing tag", formatted)

    def test_at_at_inside_bdi_is_plain_text(self):
        out, logs, count = reverse("<bdi>a@@b</bdi>")
        self.assertEqual(out, "a@@b")
        self.assertEqual(count, 0)
        self.assertEqual(logs, [])

    def test_pipe_outside_inline_code_is_plain_text(self):
        out, logs, count = reverse("<bdi>a|b</bdi>")
        self.assertEqual(out, "a|b")
        self.assertEqual(count, 0)
        self.assertEqual(logs, [])


class TestBidiReverseGuards(unittest.TestCase):
    def assert_untouched_quiet(self, text):
        out, logs, count = reverse(text)
        self.assertEqual(out, text)
        self.assertEqual(count, 0)
        self.assertEqual(logs, [])

    def test_inside_inline_code(self):
        self.assert_untouched_quiet("use `<bdi>x</bdi>` here")

    def test_inside_fenced_block(self):
        self.assert_untouched_quiet("```\n<bdi>x</bdi>\n```")

    def test_at_markers_inside_inline_code(self):
        self.assert_untouched_quiet("use `@@ x @@` here")

    def test_inside_html_comment(self):
        self.assert_untouched_quiet("<!-- <bdi>x</bdi> -->")

    def test_at_marker_inside_html_comment(self):
        self.assert_untouched_quiet("<!-- @@ x @@ -->")

    def test_unterminated_comment_is_left_alone(self):
        self.assert_untouched_quiet("<!-- <bdi>x")

    def test_heading_is_processed(self):
        out, logs, count = reverse("# <bdi>x</bdi>")
        self.assertEqual(out, "# x")
        self.assertEqual(count, 0)
        self.assertEqual(logs, [])


class TestBidiReverseLiteralIslands(unittest.TestCase):
    """A literal island is text, so the wrappers around it still work."""

    def test_wrapper_next_to_a_comment_is_removed(self):
        out, logs, count = reverse("<!-- <bdi> --> text <bdi> x </bdi>")
        self.assertEqual(out, "<!-- <bdi> --> text x")
        self.assertEqual(count, 0)
        self.assertEqual(logs, [])

    def test_bdi_inside_inline_code_is_kept(self):
        out, _, _ = reverse("text <bdi> `<bdi>` </bdi>")
        self.assertEqual(out, "text `<bdi>`")

    def test_comment_and_inline_code_on_one_line(self):
        out, _, _ = reverse("<!-- a --> <bdi> `b` </bdi>")
        self.assertEqual(out, "<!-- a --> `b`")

    def test_comment_inside_a_wrapper_survives(self):
        out, _, _ = reverse("<bdi> <!-- <bdi> --> </bdi>")
        self.assertEqual(out, "<!-- <bdi> -->")


class TestBidiRoundTrip(unittest.TestCase):
    def test_forward_wrappers_are_removed_by_reverse(self):
        raw = [
            "| ستون | مقدار |\n",
            "@@ GETDATE() @@\n",
            "@@  `now()`  @@\n",
            "@@ !!مهم!! @@\n",
        ]
        forwarded, warnings = md_color_gui.process(list(raw))
        self.assertEqual(warnings, [])
        joined = "".join(forwarded)
        self.assertIn("<bdi>", joined)

        restored, count = bdi_reverse.reverse_bdi_markdown(joined)
        self.assertEqual(count, 0)
        self.assertNotIn("<bdi>", restored)
        self.assertNotIn("@@", restored)
        self.assertIn("GETDATE()", restored)
        self.assertIn("`now()`", restored)

    def test_repeated_reverse_is_idempotent(self):
        source = "<bdi> `now()` </bdi> و x\n"
        once, _, first_count = reverse(source)
        twice, _, second_count = reverse(once)
        self.assertEqual(first_count, 0)
        self.assertEqual(twice, once)
        self.assertEqual(second_count, 0)


if __name__ == "__main__":
    unittest.main()
