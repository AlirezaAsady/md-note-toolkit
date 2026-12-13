#!/usr/bin/env python3
"""GUI tool: the reverse of md_rtl_advance_gui.py + md_color_gui.py (Windows, stdlib only).

Step A (option "Color"): <span class="..."> -> ^^x^^ / !!x!!   and   <details> block -> ^! ... !^
           and the bidi marker: <bdi>X</bdi> -> "@@ X @@"
Step B (option "RTL" or "headings only"): removes the <div dir="rtl"> wrappers
Step C (option "BDI wrappers"): removes <bdi>...</bdi> and "@@ ... @@" wrappers
Step D (option): removes a <link ...> on the first line

Every step works on its own. Step B only touches the exact wrapper pattern the RTL
script writes, so <div dir="ltr">, <details>, spans and code are never damaged by it.
Step C uses a placeholder approach so a wrapper containing inline code is handled
as a single unit, never split across segments.
"""

import os
import re
import time
import tkinter as tk
from html import unescape
from pathlib import Path
from tkinter import filedialog, ttk

from md_bdi_reverse import reverse_bdi_markdown
from md_autobidi import _literal_island_spans
from md_recycle import to_recycle_bin

# ---------------------------------------------------------------- settings
RULES = "h=!!, *=^^"
FOOT_CLASSES = ("p", "g")
FOOT_OPEN = "¹²³⁴⁵⁶⁷⁸⁹⁰"
DEFAULT_SUMMARY = "نمایش جواب"
REVERSE_COLOR = True  # "Color" checkbox
REMOVE_RTL = True  # "RTL (all)" checkbox
REMOVE_BDI = True  # "BDI wrappers" checkbox  <-- new
HEADINGS_ONLY = False  # "RTL around headings only" checkbox
HEADING_LEVELS = "1-6"
REMOVE_LINK = True  # "Remove first-line <link>" checkbox
# Space symbol: forward turns the visible character ␣ (U+2423) into &nbsp;,
# so reverse turns the entity back into the symbol. A hand-written &nbsp; is
# therefore read as the symbol - that is the price of a clean round trip.
# The escape &#x2423; is an entity, not the entity this step looks for, so it
# is never touched. Fenced code, inline code and headings are skipped, exactly
# like forward.
REVERSE_SPACE = True  # "Space symbol (&nbsp; -> ␣)" checkbox
SPACE_SYMBOL = "\u2423"  # ␣
SPACE_HTML = "&nbsp;"

# ---------------------------------------------------------------- core logic
FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
HEADING_RE = re.compile(r"^ {0,3}#")
CODE_RE = re.compile(r"(`+)(.+?)\1")
HOLD_RE = re.compile(r"\x00(\d+)\x00")
SPAN_RE = re.compile(r'<span\s+class\s*=\s*"([^"]*)"\s*>((?:(?!<span\b).)+?)</span>')
FOOT_RE = re.compile(rf"[{re.escape(FOOT_OPEN)}][^\s\x00]*" if FOOT_OPEN else r"(?!)")
SUMMARY_RE = re.compile(r"^<summary(?:\s[^>]*)?>(.*)</summary>$", re.I)
LINK_RE = re.compile(r"^\s*<link\b[^>]*>\s*$", re.I)
DIV_RTL = '<div dir="rtl">'
DETAILS_OPEN_RE = re.compile(r"^<details(?:\s[^>]*)?>$", re.I)
DIV_LTR_RE = re.compile(r'^<div\s+dir="ltr"\s*>$', re.I)

# Used by Step A (Color) – original bdi_to_markers contract
BDI_OPEN_RE = re.compile(r"<bdi(\s[^>]*)?>", re.I)
BDI_CLOSE_RE = re.compile(r"</bdi\s*>", re.I)
BDI_ANY_RE = re.compile(r"<bdi", re.I)

# Used by Step C (BDI wrappers) – placeholder-based, attribute-tolerant
_BDI_OPEN_C = re.compile(r"<bdi\b[^>]*>", re.I)
_BDI_CLOSE_C = re.compile(r"</bdi\s*>", re.I)
_AT_OPEN = re.compile(r"@@\s")  # "@@ " starts the marker
_INLINE_PH = "\ue000ICODE_{:08d}\ue001"  # private-use placeholder
# Split on HTML tags, keeping them, so the entity is never rewritten inside an
# attribute (e.g. <img alt="&nbsp;">) while prose inside a leftover tag still
# converts.
TAG_SPLIT_RE = re.compile(r"(<[^>]+>)")


def symbols_back(text):
    # &nbsp; -> ␣ only in the text between tags, never inside a tag itself
    parts = TAG_SPLIT_RE.split(text)
    for i in range(0, len(parts), 2):  # even indexes are the text parts
        if SPACE_HTML in parts[i]:
            parts[i] = parts[i].replace(SPACE_HTML, SPACE_SYMBOL)
    return "".join(parts)


# ============================================================ Step A helpers


def parse_rules(text):
    prefixes, default = [], None
    for part in text.split(","):
        if "=" not in part:
            continue
        key, marker = (x.strip() for x in part.split("=", 1))
        if not key or not marker:
            continue
        if key == "*":
            default = marker
        else:
            prefixes.append((key, marker))
    return prefixes, default


def pick_marker(classes, rules):
    prefixes, default = rules
    tokens = classes.split()
    first = tokens[0] if tokens else ""
    for prefix, marker in prefixes:
        if first.startswith(prefix):
            return marker
    return default


def is_footnote_span(m, text):
    classes = m.group(1).split()
    return (
        bool(classes)
        and classes[0] in FOOT_CLASSES
        and FOOT_RE.fullmatch(unescape(m.group(2))) is not None
        and (m.start() == 0 or text[m.start() - 1] == " ")
        and text[m.end() : m.end() + 1] == " "
    )


def _hide_literals(line):
    """Hide inline code and HTML comments behind placeholders.

    Both are text the reader sees, so a <bdi> or <span> written inside one is
    never markup and must not be mapped back to a marker.
    """
    spans = _literal_island_spans(line)

    if not spans:
        return line, []

    held = []
    out = []
    pos = 0

    for start, end in spans:
        out.append(line[pos:start])
        held.append(line[start:end])
        out.append(f"\x00{len(held) - 1}\x00")
        pos = end

    out.append(line[pos:])
    return "".join(out), held


def spans_to_markers(line, rules):
    def repl(m):
        if is_footnote_span(m, text):
            return unescape(m.group(2))
        marker = pick_marker(m.group(1), rules)
        if marker is None:
            return m.group(0)
        return f"{marker}{m.group(2)}{marker}"

    text, held = _hide_literals(line)
    while True:
        new = SPAN_RE.sub(repl, text)
        if new == text:
            break
        text = new
    return HOLD_RE.sub(lambda m: held[int(m.group(1))], text)


def bdi_to_markers(line, lineno):
    """Step A: <bdi>X</bdi> -> "@@ X @@"  (original logic, unchanged)."""
    warnings = []

    def warn(msg):
        warnings.append(f"Line {lineno}: {msg}, left unchanged")

    text, held = _hide_literals(line)
    out = []
    pos = 0
    while pos < len(text):
        om = BDI_OPEN_RE.search(text, pos)
        cm = BDI_CLOSE_RE.search(text, pos)
        if cm is not None and (om is None or cm.start() < om.start()):
            warn("stray </bdi> without opening <bdi>")
            out.append(text[pos : cm.end()])
            pos = cm.end()
            continue
        if om is None:
            break
        if om.group(1) is not None:
            warn("<bdi> with attributes is not mapped")
            pair = BDI_CLOSE_RE.search(text, om.end())
            stop = pair.end() if pair else om.end()
            out.append(text[pos:stop])
            pos = stop
            continue
        cm = BDI_CLOSE_RE.search(text, om.end())
        if cm is None:
            warn("<bdi> has no closing </bdi> on the same line")
            out.append(text[pos : om.end()])
            pos = om.end()
            continue
        inner = text[om.end() : cm.start()]
        nested = bool(BDI_ANY_RE.search(inner))
        bad = None
        if nested:
            bad = "<bdi> content contains <bdi (nesting)"
        elif not inner:
            bad = "<bdi> content is empty"
        elif "@@" in inner:
            bad = '<bdi> content contains "@@"'
        elif "|" in inner:
            bad = '<bdi> content contains "|" outside inline code'
        if bad:
            warn(bad)
            stop = cm.end()
            if nested:
                depth, scan = 1, om.end()
                while depth > 0:
                    o = BDI_OPEN_RE.search(text, scan)
                    c = BDI_CLOSE_RE.search(text, scan)
                    if c is None:
                        break
                    if o is not None and o.start() < c.start():
                        depth += 1
                        scan = o.end()
                    else:
                        depth -= 1
                        scan = c.end()
                if depth == 0:
                    stop = scan
            out.append(text[pos:stop])
            pos = stop
            continue
        out.append(text[pos : om.start()])
        out.append(f"@@ {inner} @@")
        pos = cm.end()
    out.append(text[pos:])
    return HOLD_RE.sub(lambda m: held[int(m.group(1))], "".join(out)), warnings


# ============================================================ Step C helpers


def _protect_inline_code(line):
    """Hide inline-code runs behind placeholders so BDI tags that span
    over backtick runs are still seen as a single unit."""
    protected = []
    out = []
    pos = 0
    n = len(line)
    while pos < n:
        tick = line.find("`", pos)
        if tick == -1:
            out.append(line[pos:])
            break
        end = tick + 1
        while end < n and line[end] == "`":
            end += 1
        delim = line[tick:end]
        close = line.find(delim, end)
        if close == -1:
            out.append(line[pos:])
            break
        close_end = close + len(delim)
        out.append(line[pos:tick])
        idx = len(protected)
        protected.append(line[tick:close_end])
        out.append(_INLINE_PH.format(idx))
        pos = close_end
    return "".join(out), protected


def _restore_inline_code(line, protected):
    for idx, original in enumerate(protected):
        line = line.replace(_INLINE_PH.format(idx), original)
    return line


def _find_bdi_close(text, start):
    """Return (close_start, close_end) of the matching </bdi>, or None."""
    depth = 1
    pos = start
    while pos < len(text):
        nxt_o = _BDI_OPEN_C.search(text, pos)
        nxt_c = _BDI_CLOSE_C.search(text, pos)
        if nxt_c is None:
            return None
        if nxt_o is not None and nxt_o.start() < nxt_c.start():
            depth += 1
            pos = nxt_o.end()
            continue
        depth -= 1
        if depth == 0:
            return nxt_c.start(), nxt_c.end()
        pos = nxt_c.end()
    return None


def _remove_bdi_tags(text, lineno, warnings):
    """Remove complete <bdi>…</bdi> pairs; report incomplete ones."""
    out = []
    pos = 0
    while pos < len(text):
        nxt_o = _BDI_OPEN_C.search(text, pos)
        nxt_c = _BDI_CLOSE_C.search(text, pos)

        # Orphan closing tag before any opening tag
        if nxt_c is not None and (nxt_o is None or nxt_c.start() < nxt_o.start()):
            warnings.append(
                f"Line {lineno}: stray </bdi> without opening <bdi>, left unchanged"
            )
            out.append(text[pos : nxt_c.end()])
            pos = nxt_c.end()
            continue

        if nxt_o is None:
            out.append(text[pos:])
            break

        result = _find_bdi_close(text, nxt_o.end())
        if result is None:
            warnings.append(
                f"Line {lineno}: <bdi> has no closing </bdi> on the same line, left unchanged"
            )
            out.append(text[pos:])
            break

        close_start, close_end = result
        out.append(text[pos : nxt_o.start()])
        # Recurse so nested <bdi> inside the content is also unwrapped
        inner = text[nxt_o.end() : close_start]
        inner, _ = _remove_bdi_tags(inner, lineno, warnings)
        # Strip exactly one generated padding space from each side
        if len(inner) >= 2 and inner[0] == " " and inner[-1] == " ":
            inner = inner[1:-1]
        out.append(inner)
        pos = close_end
    return "".join(out), warnings


def _remove_at_markers(text, lineno, warnings):
    """Remove complete "@@ … @@" pairs; report unclosed ones."""
    out = []
    pos = 0
    while pos < len(text):
        opening = text.find("@@ ", pos)
        if opening == -1:
            out.append(text[pos:])
            break
        closing = text.find(" @@", opening + 3)
        if closing == -1:
            warnings.append(
                f"Line {lineno}: opening @@ has no closing @@, left unchanged"
            )
            out.append(text[pos:])
            break
        out.append(text[pos:opening])
        out.append(text[opening + 3 : closing])
        pos = closing + 3
    return "".join(out), warnings


def remove_bdi_line(line, lineno, warnings):
    """Step C: process one non-fenced line.

    Inline code is hidden behind placeholders first so a <bdi> or @@
    wrapper that contains backtick runs is seen as one complete unit.
    """
    protected_line, inline_code = _protect_inline_code(line)
    protected_line, warnings = _remove_bdi_tags(protected_line, lineno, warnings)
    protected_line, warnings = _remove_at_markers(protected_line, lineno, warnings)
    return _restore_inline_code(protected_line, inline_code), warnings


def remove_bdi(lines, warnings):
    """Step C: remove generated BDI wrappers using the standalone reverse core.

    The standalone core preserves fenced code blocks, protects inline code,
    handles wrappers that span across inline code, reports incomplete wrappers,
    and is idempotent.
    """
    text = "\n".join(lines)
    local_warnings = []

    def collect_log(entry):
        if entry.level == "WARNING":
            location = []
            if entry.line is not None:
                location.append(f"Line {entry.line}")
            if entry.column is not None:
                location.append(f"column {entry.column}")
            where = ", ".join(location)
            message = entry.message
            if entry.preview:
                message = f"{message}: {entry.preview}"
            local_warnings.append(f"{where}: {message}" if where else message)

    updated, _warning_count = reverse_bdi_markdown(text, on_log=collect_log)
    warnings.extend(local_warnings)
    return updated.split("\n")


# ============================================================ shared helpers


def blank(lines, k):
    return 0 <= k < len(lines) and not lines[k].strip()


def is_at(lines, k, text):
    return 0 <= k < len(lines) and lines[k].strip() == text


def colors_back(lines, rules, warnings):
    out, fence, depth = [], None, 0
    i = 0
    while i < len(lines):
        line = lines[i]
        m = FENCE_RE.match(line)
        if fence is None:
            if m:
                fence = m.group(1)
                out.append(line)
                i += 1
                continue
        else:
            if (
                m
                and m.group(1)[0] == fence[0]
                and len(m.group(1)) >= len(fence)
                and line.strip() == m.group(1)
            ):
                fence = None
            out.append(line)
            i += 1
            continue
        s = line.strip()
        if DETAILS_OPEN_RE.match(s):
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            sm = SUMMARY_RE.match(lines[j].strip()) if j < len(lines) else None
            if sm:
                title = sm.group(1)
                title, title_warns = bdi_to_markers(title, j + 1)
                warnings.extend(title_warns)
                if not any(is_footnote_span(m, title) for m in SPAN_RE.finditer(title)):
                    title = title.strip()
                if not title or title == DEFAULT_SUMMARY:
                    out.append("^!")
                else:
                    out.append("^! " + spans_to_markers(title, rules))
                depth += 1
                i = j + 1
                while i < len(lines) and not lines[i].strip():
                    i += 1
                if i < len(lines) and DIV_LTR_RE.match(lines[i].strip()):
                    i += 1
                    while i < len(lines) and not lines[i].strip():
                        i += 1
                continue
            warnings.append(
                f"Line {i + 1}: <details> does not match the expected pattern, left unchanged"
            )
            out.append(line)
            i += 1
            continue
        if depth > 0:
            if (
                blank(lines, i)
                and is_at(lines, i + 1, "</div>")
                and is_at(lines, i + 2, "</details>")
                and blank(lines, i + 3)
            ):
                out.append("!^")
                depth -= 1
                i += 4
                continue
            if blank(lines, i) and is_at(lines, i + 1, "</details>"):
                out.append("!^")
                depth -= 1
                i += 2
                continue
            if s == "</details>":
                out.append("!^")
                depth -= 1
                i += 1
                continue
        if HEADING_RE.match(line):
            out.append(line)
            i += 1
            continue
        new, bdi_warns = bdi_to_markers(line, i + 1)
        warnings.extend(bdi_warns)
        new = spans_to_markers(new, rules)
        if re.search(r"<span\b", _hide_literals(new)[0]):
            warnings.append(
                f"Line {i + 1}: <span> with no matching rule, left unchanged"
            )
        out.append(new)
        i += 1
    if depth > 0:
        warnings.append(
            f"{depth} <details> block(s) opened but the closing lines were not found"
        )
    return out


def _space_back_line(line):
    # one line: &nbsp; -> ␣, with inline code held out like forward does
    held = []

    def hide(m):
        held.append(m.group(0))
        return f"\x00{len(held) - 1}\x00"

    text = CODE_RE.sub(hide, line)
    text = symbols_back(text)
    return HOLD_RE.sub(lambda m: held[int(m.group(1))], text)


def spaces_back(lines):
    """Step E: &nbsp; -> ␣, the reverse of the forward space-symbol step.

    Runs last on purpose. Forward writes the entity first, then builds the
    color spans, then wraps BDI - so by now every wrapper and span is gone and
    only plain text is left to convert. Fenced code, headings and inline code
    are skipped because forward skips them too.
    """
    out, fence = [], None
    for line in lines:
        m = FENCE_RE.match(line)
        if fence is None:
            if m:  # opening fence
                fence = m.group(1)
                out.append(line)
                continue
        else:  # inside a code block
            if (
                m
                and m.group(1)[0] == fence[0]
                and len(m.group(1)) >= len(fence)
                and line.strip() == m.group(1)
            ):
                fence = None
            out.append(line)
            continue
        if HEADING_RE.match(line):  # headings are skipped by forward too
            out.append(line)
            continue
        out.append(_space_back_line(line))
    return out


HEADING_LEVEL_RE = re.compile(r"^ {0,3}(#{1,6})(?:\s|$)")


def parse_levels(text):
    levels = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d+)\s*-\s*(\d+)", part)
        if m:
            lo, hi = int(m.group(1)), int(m.group(2))
            if lo > hi:
                lo, hi = hi, lo
            levels.update(range(lo, hi + 1))
        elif part.isdigit():
            levels.add(int(part))
    return {n for n in levels if 1 <= n <= 6}


def is_lone_heading(content, levels):
    text = [ln for ln in content if ln.strip()]
    if len(text) != 1:
        return False
    m = HEADING_LEVEL_RE.match(text[0])
    return bool(m) and len(m.group(1)) in levels


def find_rtl_close(lines, i):
    for j in range(i + 2, len(lines)):
        s = lines[j].strip()
        if s == "</div>":
            return j if j >= i + 3 and blank(lines, j - 1) else None
        if s.startswith("```") or s.startswith("^!") or s == DIV_RTL:
            return None
    return None


def remove_rtl(lines, warnings, levels=None):
    out, in_code = [], False
    i = 0
    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if s.startswith("```"):
            in_code = not in_code
            out.append(line)
            i += 1
            continue
        if in_code:
            out.append(line)
            i += 1
            continue
        if s == DIV_RTL:
            j = find_rtl_close(lines, i) if blank(lines, i + 1) else None
            if j is None:
                warnings.append(
                    f'Line {i + 1}: <div dir="rtl"> does not match the expected pattern, left unchanged'
                )
            else:
                content = lines[i + 2 : j - 1]
                if levels is None or is_lone_heading(content, levels):
                    out.extend(content)
                    i = j + 1
                    continue
        out.append(line)
        i += 1
    return out


def remove_link(lines):
    if lines and LINK_RE.match(lines[0]):
        k = 1
        while k < len(lines) and not lines[k].strip():
            k += 1
        return lines[k:]
    return lines


def process(
    lines, rules, do_color, do_rtl, heading_levels, do_bdi, do_link, do_space=None
):
    """lines in (no line endings) -> (lines out, warnings)"""
    warnings = []
    do_space = REVERSE_SPACE if do_space is None else do_space

    # Remove BDI before Color. Otherwise Color converts:
    # <bdi> keep this </bdi> -> @@  keep this  @@
    # and leaves generated padding spaces behind.
    if do_bdi:
        lines = remove_bdi(lines, warnings)  # A

    if do_color:
        lines = colors_back(lines, rules, warnings)  # B

    if do_rtl:
        lines = remove_rtl(lines, warnings)  # C - every wrapper
    elif heading_levels:
        lines = remove_rtl(lines, warnings, heading_levels)  # C - lone headings

    # After every wrapper: forward turns ␣ into &nbsp; inside the color step,
    # which runs before the BDI wrapper is written. Converting the entity
    # earlier would leave ␣ inside a span or a <bdi> and break their patterns.
    if do_space:
        lines = spaces_back(lines)  # E

    if do_link:
        lines = remove_link(lines)  # D

    return lines, warnings


# ------------------------------------------------------------- file helpers


def default_out(src):
    stem = src.stem[:-4] if src.stem.endswith(".out") else src.stem
    return src.with_name(stem + ".raw.md")


def retire_original(src):
    if os.name == "nt":
        to_recycle_bin(src)
        return None
    src = Path(src)
    bak = Path(f"{src}.bak")
    n = 2
    while bak.exists():
        bak = Path(f"{src}.bak.{n}")
        n += 1
    src.rename(bak)
    return bak


# ----------------------------------------------------------------------- GUI


class App:
    def __init__(self, root):
        self.root = root
        self.eol = "\n"
        root.title("Markdown reverse converter")
        root.geometry("1100x720")
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)

        # ── top bar: four checkboxes in one row ───────────────────────────
        what = ttk.LabelFrame(root, text="What to reverse")
        what.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 0))
        # Four equal columns for the four main checkboxes
        what.columnconfigure((0, 1, 2, 3), weight=1, uniform="w")

        self.color_var = tk.BooleanVar(value=REVERSE_COLOR)
        self.rtl_var = tk.BooleanVar(value=REMOVE_RTL)
        self.bdi_var = tk.BooleanVar(value=REMOVE_BDI)  # new
        self.space_var = tk.BooleanVar(value=REVERSE_SPACE)
        self.head_var = tk.BooleanVar(value=HEADINGS_ONLY)
        self.levels_var = tk.StringVar(value=HEADING_LEVELS)

        ttk.Checkbutton(
            what, text="Color (spans, ^! blocks)", variable=self.color_var
        ).grid(row=0, column=0, sticky="w", padx=6, pady=3)

        ttk.Checkbutton(what, text="RTL wrappers (all)", variable=self.rtl_var).grid(
            row=0, column=1, sticky="w", padx=6, pady=3
        )

        ttk.Checkbutton(
            what, text="BDI wrappers (<bdi> / @@)", variable=self.bdi_var
        ).grid(row=0, column=2, sticky="w", padx=6, pady=3)

        ttk.Checkbutton(
            what, text="Space symbol (&nbsp; -> ␣)", variable=self.space_var
        ).grid(row=0, column=3, sticky="w", padx=6, pady=3)

        # Second row: headings-only sub-option (spans columns 0-3)
        hf = ttk.Frame(what)
        hf.grid(row=1, column=0, columnspan=4, sticky="w", padx=6, pady=(0, 3))
        ttk.Checkbutton(
            hf, text="RTL around headings only, levels:", variable=self.head_var
        ).pack(side="left")
        ttk.Entry(hf, textvariable=self.levels_var, width=14).pack(
            side="left", padx=(6, 0)
        )
        ttk.Label(
            hf,
            text='e.g. 1-6, 2,3,4, 0-10  (ignored while "RTL wrappers (all)" is on)',
        ).pack(side="left", padx=8)

        # ── middle panels ─────────────────────────────────────────────────
        top = ttk.Frame(root)
        top.grid(row=1, column=0, sticky="nsew", padx=8, pady=(8, 4))
        top.columnconfigure((0, 1), weight=1, uniform="p")
        top.rowconfigure(0, weight=1)
        self.left = self._panel(
            top,
            0,
            "Final file (with spans / RTL)",
            "Paste from clipboard",
            self.paste_clip,
        )
        self.right = self._panel(
            top,
            1,
            "Raw file (markers)",
            "Copy to clipboard",
            self.copy_clip,
        )

        # ── bottom: paths + rules (left) | options (right) ───────────────
        bottom = ttk.Frame(root)
        bottom.grid(row=2, column=0, sticky="ew", padx=8, pady=4)
        bottom.columnconfigure(0, weight=3)
        bottom.columnconfigure(1, weight=1)

        paths = ttk.LabelFrame(bottom, text="Paths and rules")
        paths.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        paths.columnconfigure(1, weight=1)
        self.in_var, self.out_var = tk.StringVar(), tk.StringVar()
        self._path_row(paths, 0, "Input", self.in_var, self.browse_in, True)
        self._path_row(paths, 1, "Output", self.out_var, self.browse_out, False)
        self.rules_var = tk.StringVar(value=RULES)
        ttk.Label(paths, text="Rules").grid(row=2, column=0, padx=4, pady=3)
        ttk.Entry(paths, textvariable=self.rules_var).grid(
            row=2, column=1, columnspan=3, sticky="ew", padx=4
        )

        opts = ttk.LabelFrame(bottom, text="Options")
        opts.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        self.replace_var = tk.BooleanVar()
        self.link_var = tk.BooleanVar(value=REMOVE_LINK)
        ttk.Checkbutton(
            opts, text="Remove first-line <link>", variable=self.link_var
        ).pack(anchor="w", padx=6, pady=(4, 0))
        ttk.Checkbutton(
            opts,
            text="Replace original\n(original -> Recycle Bin)",
            variable=self.replace_var,
        ).pack(anchor="w", padx=6, pady=4)
        btns = ttk.Frame(opts)
        btns.pack(fill="x", padx=6, pady=4)
        ttk.Button(btns, text="Convert", command=self.do_convert).pack(
            side="left", expand=True, fill="x"
        )
        ttk.Button(btns, text="Save", command=self.save).pack(
            side="left", expand=True, fill="x", padx=(4, 0)
        )

        # ── log ───────────────────────────────────────────────────────────
        logf = ttk.LabelFrame(root, text="Log")
        logf.grid(row=3, column=0, sticky="ew", padx=8, pady=(4, 8))
        logf.columnconfigure(0, weight=1)
        self.log_box = tk.Text(logf, height=5, state="disabled", font=("Consolas", 9))
        self.log_box.grid(row=0, column=0, sticky="ew")
        sb = ttk.Scrollbar(logf, command=self.log_box.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.log_box.config(yscrollcommand=sb.set)

    # ── widget builders ───────────────────────────────────────────────────

    def _panel(self, parent, col, title, btn_text, btn_cmd):
        f = ttk.LabelFrame(parent, text=title)
        f.grid(row=0, column=col, sticky="nsew", padx=4)
        f.columnconfigure(0, weight=1)
        f.rowconfigure(0, weight=1)
        txt = tk.Text(f, wrap="word", undo=True, font=("Consolas", 11))
        txt.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(f, command=txt.yview)
        sb.grid(row=0, column=1, sticky="ns")
        txt.config(yscrollcommand=sb.set)
        ttk.Button(f, text=btn_text, command=btn_cmd).grid(
            row=1, column=0, columnspan=2, sticky="ew"
        )
        return txt

    def _path_row(self, parent, row, label, var, browse_cmd, is_input):
        ttk.Label(parent, text=label).grid(row=row, column=0, padx=4, pady=3)
        e = ttk.Entry(parent, textvariable=var)
        e.grid(row=row, column=1, sticky="ew", padx=4)
        if is_input:
            e.bind("<Return>", lambda _e: self.load())
        ttk.Button(parent, text="Browse", command=browse_cmd).grid(
            row=row, column=2, padx=2
        )
        ttk.Button(
            parent, text="Paste path", command=lambda: self.paste_path(var, is_input)
        ).grid(row=row, column=3, padx=(2, 4))

    # ── helpers ───────────────────────────────────────────────────────────

    def log(self, msg):
        self.log_box.config(state="normal")
        self.log_box.insert("end", f"[{time.strftime('%H:%M:%S')}] {msg}\n")
        self.log_box.see("end")
        self.log_box.config(state="disabled")

    @staticmethod
    def clean(s):
        return s.strip().strip('"')

    def clipboard(self):
        try:
            return self.root.clipboard_get()
        except tk.TclError:
            self.log("Clipboard is empty or not text")
            return None

    @staticmethod
    def set_text(widget, text):
        widget.delete("1.0", "end")
        widget.insert("1.0", text)

    # ── paths ─────────────────────────────────────────────────────────────

    def browse_in(self):
        p = filedialog.askopenfilename(
            filetypes=[("Markdown", "*.md"), ("All files", "*.*")]
        )
        if p:
            self.in_var.set(str(Path(p)))
            self.load()

    def browse_out(self):
        src = self.clean(self.in_var.get())
        p = filedialog.asksaveasfilename(
            defaultextension=".md",
            initialdir=str(Path(src).parent) if src else None,
            initialfile=Path(self.clean(self.out_var.get())).name or None,
        )
        if p:
            self.out_var.set(str(Path(p)))

    def paste_path(self, var, is_input):
        text = self.clipboard()
        if text is not None:
            var.set(self.clean(text))
            if is_input:
                self.load()

    def load(self):
        src = Path(self.clean(self.in_var.get()))
        try:
            raw = src.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError) as e:
            self.log(f"Error: {e}")
            return
        self.eol = "\r\n" if "\r\n" in raw else "\n"
        self.set_text(self.left, raw.replace("\r\n", "\n"))
        self.right.delete("1.0", "end")
        self.out_var.set(str(default_out(src)))
        self.log(f"Loaded: {src}")

    # ── clipboard ─────────────────────────────────────────────────────────

    def paste_clip(self):
        text = self.clipboard()
        if text is not None:
            self.set_text(self.left, text.replace("\r\n", "\n"))
            self.in_var.set("")
            self.log("Pasted text from clipboard (no source file)")

    def copy_clip(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.right.get("1.0", "end-1c"))
        self.root.update()
        self.log("Raw text copied to clipboard")

    # ── actions ───────────────────────────────────────────────────────────

    def do_convert(self):
        rules = parse_rules(self.rules_var.get())
        if not rules[0] and rules[1] is None:
            self.log(
                "Warning: no valid rules, non-footnote spans will be left unchanged"
            )
        levels = set()
        if self.head_var.get() and not self.rtl_var.get():
            levels = parse_levels(self.levels_var.get())
            if not levels:
                self.log("Warning: no valid heading levels, headings are left wrapped")
        elif self.head_var.get():
            self.log(
                'Note: "RTL wrappers (all)" is on, so the headings-only option is not needed'
            )
        text = self.left.get("1.0", "end-1c")
        result, warnings = process(
            text.split("\n"),
            rules,
            self.color_var.get(),
            self.rtl_var.get(),
            levels,
            self.bdi_var.get(),  # new
            self.link_var.get(),
            self.space_var.get(),
        )
        self.set_text(self.right, "\n".join(result))
        for w in warnings:
            self.log("Warning: " + w)
        self.log("Converted")

    def save(self):
        data = self.right.get("1.0", "end-1c").replace("\n", self.eol)
        if not data.strip():
            self.log("Nothing to save (raw panel is empty)")
            return
        src_s = self.clean(self.in_var.get())
        tmp = None
        try:
            if self.replace_var.get():
                src = Path(src_s)
                if not src_s or not src.is_file():
                    raise ValueError("Replace needs an existing input file")
                tmp = src.with_name(src.name + ".tmp")
                with open(tmp, "w", encoding="utf-8", newline="") as f:
                    f.write(data)
                bak = retire_original(src)
                os.replace(tmp, src)
                tmp = None
                self.log(
                    f"Replaced: {src} (original kept in {bak or 'the Recycle Bin'})"
                )
            else:
                dst_s = self.clean(self.out_var.get())
                if not dst_s:
                    raise ValueError("Output path is empty")
                dst = Path(dst_s)
                if src_s and dst.resolve() == Path(src_s).resolve():
                    raise ValueError(
                        "Output equals input; use the Replace option instead"
                    )
                with open(dst, "w", encoding="utf-8", newline="") as f:
                    f.write(data)
                self.log(f"Saved: {dst}")
        except (OSError, ValueError) as e:
            self.log(f"Error: {e}")
            if tmp and tmp.exists():
                tmp.unlink()


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
