#!/usr/bin/env python3
"""
Reverse generated BDI wrappers in Markdown files.

Conversions:
    <bdi> text </bdi>  ->  text
    @@ text @@         ->  text

Safety:
- Fenced code blocks are preserved.
- Inline code is preserved.
- Incomplete markers are preserved and reported.
- Logs are displayed only; no log file is created.
- File replacement is atomic.
- Repeated execution is idempotent.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

DEFAULT_EXTENSIONS = (
    ".md",
    ".markdown",
    ".mdown",
    ".mkd",
)

BDI_OPEN_RE = re.compile(
    r"<bdi\b[^>]*>",
    flags=re.IGNORECASE,
)

BDI_CLOSE_RE = re.compile(
    r"</bdi\s*>",
    flags=re.IGNORECASE,
)

FENCE_START_RE = re.compile(r"^[ ]{0,3}(?P<fence>`{3,}|~{3,})")


@dataclass(frozen=True)
class ReverseLog:
    """One display-only log entry."""

    level: str
    code: str
    path: Path | None
    line: int | None
    column: int | None
    message: str
    preview: str = ""


LogCallback = Callable[[ReverseLog], None]


@dataclass(frozen=True)
class ReverseResult:
    scanned_files: int
    changed_files: int
    warning_count: int
    error_count: int


def _clean_preview(text: str, limit: int = 120) -> str:
    """Create a short, one-line preview for display logs."""
    preview = text.replace("\r", " ").replace("\n", " ").strip()

    if len(preview) > limit:
        return preview[:limit] + "..."

    return preview


def format_log(entry: ReverseLog) -> str:
    """
    Format a log entry for console or GUI display.

    Example:
        [WARNING] note.md | line 42, column 8 |
        Unclosed <bdi> tag | <bdi> Python
    """
    location: list[str] = []

    if entry.path is not None:
        location.append(str(entry.path))

    if entry.line is not None:
        line_location = f"line {entry.line}"

        if entry.column is not None:
            line_location += f", column {entry.column}"

        location.append(line_location)

    parts = [f"[{entry.level}]"]

    if location:
        parts.append(" | ".join(location))

    parts.append(entry.message)

    if entry.preview:
        parts.append(entry.preview)

    return " | ".join(parts)


def print_log(entry: ReverseLog) -> None:
    """Default display-only logger used by direct execution."""
    stream = sys.stderr if entry.level == "ERROR" else sys.stdout
    print(format_log(entry), file=stream)


def _emit(
    callback: LogCallback | None,
    *,
    level: str,
    code: str,
    path: Path | None,
    line: int | None,
    column: int | None,
    message: str,
    preview: str = "",
) -> None:
    if callback is None:
        return

    callback(
        ReverseLog(
            level=level,
            code=code,
            path=path,
            line=line,
            column=column,
            message=message,
            preview=_clean_preview(preview),
        )
    )


def _find_fence_marker(line: str) -> tuple[str, int] | None:
    match = FENCE_START_RE.match(line)

    if match is None:
        return None

    fence = match.group("fence")
    return fence[0], len(fence)


def _is_closing_fence(
    line: str,
    fence_char: str,
    minimum_length: int,
) -> bool:
    pattern = re.compile(
        rf"^[ ]{{0,3}}"
        rf"{re.escape(fence_char)}{{{minimum_length},}}"
        rf"[ \t]*\r?\n?$"
    )
    return bool(pattern.match(line))


def _remove_generated_padding(inner: str) -> str:
    """
    Remove exactly one generated space from each side.

    Examples:
        " Python " -> "Python"
        "Python"   -> "Python"
    """
    if len(inner) >= 2 and inner.startswith(" ") and inner.endswith(" "):
        return inner[1:-1]

    return inner


def _find_matching_bdi_close(
    text: str,
    content_start: int,
) -> tuple[int, int] | None:
    """
    Find the closing tag matching an opening BDI tag.

    Nested BDI is handled defensively.
    """
    depth = 1
    position = content_start

    while position < len(text):
        next_open = BDI_OPEN_RE.search(text, position)
        next_close = BDI_CLOSE_RE.search(text, position)

        if next_close is None:
            return None

        if next_open is not None and next_open.start() < next_close.start():
            depth += 1
            position = next_open.end()
            continue

        depth -= 1

        if depth == 0:
            return next_close.start(), next_close.end()

        position = next_close.end()

    return None


def _unwrap_bdi_elements(
    text: str,
    *,
    path: Path | None,
    line_number: int,
    column_offset: int,
    on_log: LogCallback | None,
) -> tuple[str, int]:
    """
    Remove complete BDI elements and report incomplete tags.

    Incomplete tags are always preserved.
    """
    output: list[str] = []
    position = 0
    warning_count = 0

    while position < len(text):
        next_open = BDI_OPEN_RE.search(text, position)
        next_close = BDI_CLOSE_RE.search(text, position)

        if next_open is None and next_close is None:
            output.append(text[position:])
            break

        # Closing tag appears before any opening tag.
        if next_close is not None and (
            next_open is None or next_close.start() < next_open.start()
        ):
            output.append(text[position : next_close.end()])

            warning_count += 1
            _emit(
                on_log,
                level="WARNING",
                code="ORPHAN_BDI_CLOSE",
                path=path,
                line=line_number,
                column=column_offset + next_close.start() + 1,
                message="Closing </bdi> has no matching opening tag",
                preview=text[next_close.start() :],
            )

            position = next_close.end()
            continue

        if next_open is None:
            output.append(text[position:])
            break

        matching_close = _find_matching_bdi_close(
            text,
            next_open.end(),
        )

        if matching_close is None:
            output.append(text[position:])

            warning_count += 1
            _emit(
                on_log,
                level="WARNING",
                code="UNCLOSED_BDI",
                path=path,
                line=line_number,
                column=column_offset + next_open.start() + 1,
                message="Opening <bdi> has no matching closing tag",
                preview=text[next_open.start() :],
            )
            break

        close_start, close_end = matching_close

        output.append(text[position : next_open.start()])

        inner = text[next_open.end() : close_start]

        nested_inner, nested_warnings = _unwrap_bdi_elements(
            inner,
            path=path,
            line_number=line_number,
            column_offset=column_offset + next_open.end(),
            on_log=on_log,
        )

        warning_count += nested_warnings
        output.append(_remove_generated_padding(nested_inner))
        position = close_end

    return "".join(output), warning_count


def _unwrap_at_markers(
    text: str,
    *,
    path: Path | None,
    line_number: int,
    column_offset: int,
    on_log: LogCallback | None,
) -> tuple[str, int]:
    """
    Reverse the generated Markdown BDI syntax:

        @@ text @@ -> text

    Only the spaced form generated by the forward processor is treated as
    BDI syntax. Arbitrary uses such as @@name are not changed or reported.
    """
    output: list[str] = []
    position = 0
    warning_count = 0

    while position < len(text):
        opening = text.find("@@ ", position)

        if opening == -1:
            output.append(text[position:])
            break

        closing = text.find(" @@", opening + 3)

        if closing == -1:
            output.append(text[position:])

            warning_count += 1
            _emit(
                on_log,
                level="WARNING",
                code="UNCLOSED_AT_MARKER",
                path=path,
                line=line_number,
                column=column_offset + opening + 1,
                message="Opening @@ marker has no matching closing marker",
                preview=text[opening:],
            )
            break

        output.append(text[position:opening])
        output.append(text[opening + 3 : closing])
        position = closing + 3

    return "".join(output), warning_count


INLINE_CODE_PLACEHOLDER = "\ue000LITERAL_{:08d}\ue001"


def _protect_literal_islands(
    line: str,
) -> tuple[str, list[str]]:
    """
    Protect complete literal islands without splitting the line.

    Two kinds of island are literal text, not markup: an inline-code span and
    an HTML comment. A wrapper may begin before them and end after them, and a
    ``<bdi>`` written inside one is text the reader sees, so it must not be
    unwrapped.
    """
    protected: list[str] = []
    output: list[str] = []
    position = 0
    text_length = len(line)

    while position < text_length:
        code_start = line.find("`", position)
        comment_start = line.find("<!--", position)

        if code_start == -1 and comment_start == -1:
            output.append(line[position:])
            break

        if comment_start != -1 and (code_start == -1 or comment_start < code_start):
            closing_start = line.find("-->", comment_start + 4)

            if closing_start == -1:
                # An unterminated comment still hides the rest of the line.
                island_end = text_length
            else:
                island_end = closing_start + 3

            output.append(line[position:comment_start])

            index = len(protected)
            protected.append(line[comment_start:island_end])
            output.append(INLINE_CODE_PLACEHOLDER.format(index))

            position = island_end
            continue

        opening_start = code_start
        opening_end = opening_start + 1

        while opening_end < text_length and line[opening_end] == "`":
            opening_end += 1

        delimiter = line[opening_start:opening_end]
        closing_start = line.find(delimiter, opening_end)

        if closing_start == -1:
            # Incomplete Markdown backticks are left unchanged.
            output.append(line[position:])
            break

        closing_end = closing_start + len(delimiter)

        output.append(line[position:opening_start])

        index = len(protected)
        protected.append(line[opening_start:closing_end])
        output.append(INLINE_CODE_PLACEHOLDER.format(index))

        position = closing_end

    return "".join(output), protected


def _restore_literal_islands(
    line: str,
    protected: list[str],
) -> str:
    """Restore literal islands after BDI processing."""
    for index, original in enumerate(protected):
        placeholder = INLINE_CODE_PLACEHOLDER.format(index)
        line = line.replace(placeholder, original)

    return line


def _process_non_fenced_line(
    line: str,
    *,
    path: Path | None,
    line_number: int,
    on_log: LogCallback | None,
) -> tuple[str, int]:
    """
    Process the whole line while preserving inline code.

    Important:
    The line must not be processed segment by segment because a valid
    wrapper may contain inline code:

        <bdi> text `code` text </bdi>
        @@ text `code` text @@
    """
    protected_line, literal_islands = _protect_literal_islands(line)

    processed, bdi_warnings = _unwrap_bdi_elements(
        protected_line,
        path=path,
        line_number=line_number,
        column_offset=0,
        on_log=on_log,
    )

    processed, marker_warnings = _unwrap_at_markers(
        processed,
        path=path,
        line_number=line_number,
        column_offset=0,
        on_log=on_log,
    )

    processed = _restore_literal_islands(
        processed,
        literal_islands,
    )

    return (
        processed,
        bdi_warnings + marker_warnings,
    )


def reverse_bdi_markdown(
    text: str,
    *,
    path: str | Path | None = None,
    on_log: LogCallback | None = None,
) -> tuple[str, int]:
    """
    Process a complete Markdown document.

    Returns:
        transformed text, warning count
    """
    display_path = Path(path) if path is not None else None

    output: list[str] = []
    warning_count = 0

    in_fence = False
    fence_char = ""
    fence_length = 0

    for line_number, line in enumerate(
        text.splitlines(keepends=True),
        start=1,
    ):
        if in_fence:
            output.append(line)

            if _is_closing_fence(
                line,
                fence_char,
                fence_length,
            ):
                in_fence = False
                fence_char = ""
                fence_length = 0

            continue

        fence = _find_fence_marker(line)

        if fence is not None:
            output.append(line)
            fence_char, fence_length = fence
            in_fence = True
            continue

        processed, line_warnings = _process_non_fenced_line(
            line,
            path=display_path,
            line_number=line_number,
            on_log=on_log,
        )

        output.append(processed)
        warning_count += line_warnings

    return "".join(output), warning_count


def _read_text_preserving_newlines(
    path: Path,
    encoding: str,
) -> str:
    with path.open(
        "r",
        encoding=encoding,
        newline="",
    ) as file:
        return file.read()


def _atomic_write(
    path: Path,
    content: str,
    *,
    encoding: str,
) -> None:
    original_mode = path.stat().st_mode
    temporary_name: str | None = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding=encoding,
            newline="",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary.write(content)
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary_name = temporary.name

        os.chmod(temporary_name, original_mode)
        os.replace(temporary_name, path)

    except Exception:
        if temporary_name is not None:
            try:
                Path(temporary_name).unlink(missing_ok=True)
            except OSError:
                pass

        raise


def reverse_bdi_file(
    path: str | Path,
    *,
    backup: bool = True,
    encoding: str = "utf-8",
    on_log: LogCallback | None = None,
) -> tuple[bool, int]:
    """
    Process one Markdown file.

    Returns:
        changed, warning count
    """
    file_path = Path(path)

    original = _read_text_preserving_newlines(
        file_path,
        encoding,
    )

    transformed, warning_count = reverse_bdi_markdown(
        original,
        path=file_path,
        on_log=on_log,
    )

    if transformed == original:
        return False, warning_count

    if backup:
        backup_path = file_path.with_name(file_path.name + ".bak")
        shutil.copy2(file_path, backup_path)

    _atomic_write(
        file_path,
        transformed,
        encoding=encoding,
    )

    return True, warning_count


def iter_markdown_files(
    root: str | Path,
    *,
    recursive: bool = True,
    extensions: tuple[str, ...] = DEFAULT_EXTENSIONS,
) -> Iterator[Path]:
    root_path = Path(root)

    if root_path.is_file():
        if (
            not root_path.name.endswith((".bak", ".tmp"))
            and root_path.suffix.lower() in extensions
        ):
            yield root_path

        return

    if not root_path.is_dir():
        raise FileNotFoundError(f"Path does not exist: {root_path}")

    iterator = root_path.rglob("*") if recursive else root_path.glob("*")

    for path in iterator:
        if not path.is_file():
            continue

        if path.name.endswith((".bak", ".tmp")):
            continue

        if path.suffix.lower() in extensions:
            yield path


def reverse_bdi_path(
    root: str | Path,
    *,
    recursive: bool = True,
    backup: bool = True,
    encoding: str = "utf-8",
    on_log: LogCallback | None = None,
) -> ReverseResult:
    """
    Process a Markdown file or directory.

    on_log can be connected directly to a GUI log box.
    """
    scanned_files = 0
    changed_files = 0
    warning_count = 0
    error_count = 0

    for path in iter_markdown_files(
        root,
        recursive=recursive,
    ):
        scanned_files += 1

        try:
            changed, file_warnings = reverse_bdi_file(
                path,
                backup=backup,
                encoding=encoding,
                on_log=on_log,
            )

            warning_count += file_warnings

            if changed:
                changed_files += 1

            _emit(
                on_log,
                level="INFO",
                code="FILE_CHANGED" if changed else "FILE_UNCHANGED",
                path=path,
                line=None,
                column=None,
                message=("File changed" if changed else "No changes needed"),
            )

        except (OSError, UnicodeError) as error:
            error_count += 1

            _emit(
                on_log,
                level="ERROR",
                code="FILE_ERROR",
                path=path,
                line=None,
                column=None,
                message=str(error),
            )

    return ReverseResult(
        scanned_files=scanned_files,
        changed_files=changed_files,
        warning_count=warning_count,
        error_count=error_count,
    )


def _ask_for_path() -> str:
    print("Enter a Markdown file or folder path.")
    entered_path = input("Path: ").strip()

    # Permit a copied Windows path surrounded by quotation marks.
    if (
        len(entered_path) >= 2
        and entered_path[0] == entered_path[-1]
        and entered_path[0] in {'"', "'"}
    ):
        entered_path = entered_path[1:-1]

    return entered_path


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Remove complete <bdi>...</bdi> and @@ ... @@ "
            "wrappers from Markdown files."
        )
    )

    parser.add_argument(
        "path",
        nargs="?",
        help=("Markdown file or folder. " "If omitted, the program asks for it."),
    )

    parser.add_argument(
        "--no-recursive",
        action="store_true",
        help="Do not scan subdirectories.",
    )

    parser.add_argument(
        "--no-backup",
        action="store_true",
        help="Do not create .bak files.",
    )

    parser.add_argument(
        "--encoding",
        default="utf-8",
        help="File encoding. Default: utf-8",
    )

    return parser


def main() -> int:
    parser = build_argument_parser()
    arguments = parser.parse_args()

    entered_path = arguments.path or _ask_for_path()

    if not entered_path:
        print("[ERROR] No path was entered.", file=sys.stderr)
        return 1

    root = Path(entered_path).expanduser()

    if not root.exists():
        print(
            f"[ERROR] Path does not exist: {root}",
            file=sys.stderr,
        )
        return 1

    print()
    print(f"Processing: {root}")
    print("-" * 72)

    try:
        result = reverse_bdi_path(
            root,
            recursive=not arguments.no_recursive,
            backup=not arguments.no_backup,
            encoding=arguments.encoding,
            on_log=print_log,
        )

    except (OSError, UnicodeError) as error:
        print(f"[ERROR] {error}", file=sys.stderr)
        return 1

    print("-" * 72)
    print(f"Scanned files : {result.scanned_files}")
    print(f"Changed files : {result.changed_files}")
    print(f"Warnings      : {result.warning_count}")
    print(f"Errors        : {result.error_count}")

    if result.error_count:
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
