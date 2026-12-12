#!/usr/bin/env python3
"""Create Markdown files from clipboard text and process them with md_batch.

Required local modules:
    md_batch.py
    md_color_gui.py
    md_rtl_advance_gui.py

Keep this file in the same folder as md_batch.py, or make sure md_batch
is available in the active Python environment.
"""

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, ttk

try:
    import md_batch
except ImportError:
    md_batch = None

# ==========================================================================
# CONFIG
# ==========================================================================

# Notes are written next to this script, so a double-click or a shortcut
# with any working directory lands in the same place. Change it to your own
# folder if you want the drafts somewhere else.
SAVE_DIR = str(Path(__file__).resolve().parent / "clip_drafts")

DEFAULT_EXT = ".md"
NAME_PREFIX = ""
START_NUMBER = 1
ZERO_PAD = 0

ENCODING = "utf-8"

# Processing option that is ticked by default (at start and after each save).
#   ""        = none
#   "forward" = Color + RTL
#   "reverse" = Reverse
DEFAULT_PROCESSING = "forward"

# Side of the "Paste from clipboard" button under the preview.
#   "right" = above the Auto button
#   "left"  = above the Prefix field
PASTE_BUTTON_SIDE = "right"

# One-click chain next to "Paste from clipboard":
#   Save initial file -> Run selected processing -> Open file
# The processing step always uses DEFAULT_PROCESSING above.
CHAIN_BUTTON_TEXT = "S_R_O"

WINDOW_TITLE = "Clipboard to Markdown"
WINDOW_SIZE = "920x820"
WINDOW_MIN_SIZE = (740, 650)
ALWAYS_ON_TOP = False

PREVIEW_FONT = ("Consolas", 11)
LOG_FONT = ("Consolas", 9)
LOG_HEIGHT = 7

BAD_FILENAME_CHARS = '\\/:*?"<>|'

# Suffix produced by md_batch reverse mode when "Write to new file" is used.
REVERSE_OUTPUT_SUFFIX = ".raw.md"

# ==========================================================================


def default_processing_mode():
    """Return "reverse", "forward", or None from DEFAULT_PROCESSING."""
    value = DEFAULT_PROCESSING.strip().lower()

    if value in {"reverse", "forward"}:
        return value

    return None


def paste_button_side():
    """Return "left" or "right" from PASTE_BUTTON_SIDE."""
    if PASTE_BUTTON_SIDE.strip().lower() == "left":
        return "left"

    return "right"


def normalize_extension(value):
    """Return an extension beginning with a dot."""
    value = value.strip()

    if not value:
        value = DEFAULT_EXT

    if not value.startswith("."):
        value = "." + value

    return value


def format_number(number):
    """Format a number using the configured zero padding."""
    if ZERO_PAD > 0:
        return str(number).zfill(ZERO_PAD)

    return str(number)


def build_filename(prefix, number, extension):
    """Build a filename from prefix, number, and extension."""
    return f"{prefix}{format_number(number)}{extension}"


def first_free_filename(folder, prefix, extension):
    """Find the first unused numbered filename in a folder."""
    number = START_NUMBER

    while True:
        filename = build_filename(prefix, number, extension)

        if not (folder / filename).exists():
            return filename

        number += 1


def invalid_filename_characters(filename):
    """Return invalid Windows filename characters found in a name."""
    return sorted(
        {character for character in filename if character in BAD_FILENAME_CHARS}
    )


def reverse_output_path(source_path):
    """Predict the output path used by reverse mode."""
    if source_path.name.lower().endswith(".md"):
        base_name = source_path.name[:-3]
        return source_path.with_name(base_name + REVERSE_OUTPUT_SUFFIX)

    return source_path.with_name(source_path.name + REVERSE_OUTPUT_SUFFIX)


def ask_duplicate_action(root, filename):
    """Ask what to do with an existing file.

    Returns:
        "overwrite", "next", or "cancel"
    """
    result = {"value": "cancel"}

    dialog = tk.Toplevel(root)
    dialog.title("File already exists")
    dialog.resizable(False, False)
    dialog.transient(root)
    dialog.grab_set()

    message = ttk.Label(
        dialog,
        text=(
            f'The file "{filename}" already exists.\n\n' "Choose what should happen."
        ),
        justify="left",
        padding=(18, 16),
    )
    message.pack(fill="x")

    buttons = ttk.Frame(dialog, padding=(12, 0, 12, 14))
    buttons.pack()

    def choose(value):
        result["value"] = value
        dialog.destroy()

    ttk.Button(
        buttons,
        text="Overwrite",
        command=lambda: choose("overwrite"),
    ).pack(side="left", padx=5)

    ttk.Button(
        buttons,
        text="Next free number",
        command=lambda: choose("next"),
    ).pack(side="left", padx=5)

    ttk.Button(
        buttons,
        text="Cancel",
        command=lambda: choose("cancel"),
    ).pack(side="left", padx=5)

    dialog.protocol(
        "WM_DELETE_WINDOW",
        lambda: choose("cancel"),
    )

    dialog.update_idletasks()

    x_position = root.winfo_rootx() + (root.winfo_width() - dialog.winfo_width()) // 2
    y_position = root.winfo_rooty() + (root.winfo_height() - dialog.winfo_height()) // 3

    dialog.geometry(f"+{x_position}+{y_position}")
    root.wait_window(dialog)

    return result["value"]


class App:
    def __init__(self, root):
        self.root = root
        self.folder = Path(SAVE_DIR)

        self.last_saved_path = None
        self.current_file_path = None

        self.processing = False
        self.manual_filename = False
        self.setting_filename = False

        # Set by the one-click chain so the file opens after processing ends.
        self.pending_open = False

        self.events = queue.Queue()

        self.configure_window()
        self.create_variables()
        self.create_interface()
        self.connect_traces()

        self.auto_filename()
        self.update_processing_controls()
        self.update_file_action_controls()
        self.update_preview_controls()

        self.log(f"Default folder: {self.folder}")

        if DEFAULT_PROCESSING.strip() and default_processing_mode() is None:
            self.log(
                f'Warning: DEFAULT_PROCESSING = "{DEFAULT_PROCESSING}" '
                'is not valid. Use "", "forward" or "reverse".'
            )

        if md_batch is None:
            self.log(
                "Warning: md_batch could not be imported. "
                "File creation works, but processing is unavailable."
            )

    # ======================================================================
    # Window and interface
    # ======================================================================

    def configure_window(self):
        self.root.title(WINDOW_TITLE)
        self.root.geometry(WINDOW_SIZE)
        self.root.minsize(*WINDOW_MIN_SIZE)
        self.root.attributes("-topmost", ALWAYS_ON_TOP)

        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(1, weight=1)

        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def create_variables(self):
        self.folder_var = tk.StringVar(value=str(self.folder))

        self.prefix_var = tk.StringVar(value=NAME_PREFIX)
        self.extension_var = tk.StringVar(value=DEFAULT_EXT)
        self.filename_var = tk.StringVar()

        self.reverse_var = tk.BooleanVar(value=False)
        self.forward_var = tk.BooleanVar(value=False)
        self.new_file_var = tk.BooleanVar(value=False)
        self.apply_default_processing()

        self.saved_path_var = tk.StringVar(value="No file has been saved yet.")
        self.processing_info_var = tk.StringVar(
            value="Save the initial file before processing."
        )
        self.status_var = tk.StringVar(value="Ready")

    def create_interface(self):
        self.create_folder_section()
        self.create_preview_section()
        self.create_clipboard_section()
        self.create_filename_section()
        self.create_save_section()
        self.create_processing_section()
        self.create_file_actions_section()
        self.create_log_section()

    def create_folder_section(self):
        frame = ttk.LabelFrame(
            self.root,
            text="1. Destination folder",
        )
        frame.grid(
            row=0,
            column=0,
            sticky="ew",
            padx=10,
            pady=(10, 0),
        )
        frame.columnconfigure(0, weight=1)

        self.folder_entry = ttk.Entry(
            frame,
            textvariable=self.folder_var,
            state="readonly",
        )
        self.folder_entry.grid(
            row=0,
            column=0,
            sticky="ew",
            padx=(8, 6),
            pady=8,
        )

        self.browse_button = ttk.Button(
            frame,
            text="Browse",
            command=self.browse_folder,
        )
        self.browse_button.grid(
            row=0,
            column=1,
            padx=(0, 8),
            pady=8,
        )

    def create_preview_section(self):
        frame = ttk.LabelFrame(
            self.root,
            text="Text preview",
        )
        frame.grid(
            row=1,
            column=0,
            sticky="nsew",
            padx=10,
            pady=(10, 6),
        )
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)

        self.preview_box = tk.Text(
            frame,
            wrap="word",
            undo=True,
            font=PREVIEW_FONT,
        )
        self.preview_box.grid(
            row=0,
            column=0,
            sticky="nsew",
        )

        vertical_scrollbar = ttk.Scrollbar(
            frame,
            command=self.preview_box.yview,
        )
        vertical_scrollbar.grid(
            row=0,
            column=1,
            sticky="ns",
        )

        horizontal_scrollbar = ttk.Scrollbar(
            frame,
            orient="horizontal",
            command=self.preview_box.xview,
        )
        horizontal_scrollbar.grid(
            row=1,
            column=0,
            sticky="ew",
        )

        self.preview_box.configure(
            yscrollcommand=vertical_scrollbar.set,
            xscrollcommand=horizontal_scrollbar.set,
        )

    def create_clipboard_section(self):
        # Sits between the preview and the file name section.
        frame = ttk.Frame(self.root)
        frame.grid(
            row=2,
            column=0,
            sticky="ew",
            padx=20,
            pady=(0, 8),
        )

        side = paste_button_side()

        self.paste_button = ttk.Button(
            frame,
            text="Paste from clipboard",
            command=self.paste_from_clipboard,
        )

        self.clear_button = ttk.Button(
            frame,
            text="Clear",
            command=self.clear_preview,
        )

        # One click: save the initial file, run the default processing,
        # then open the resulting file.
        self.chain_button = ttk.Button(
            frame,
            text=CHAIN_BUTTON_TEXT,
            command=self.save_run_open,
        )

        # Visual order from left to right: Clear, Paste, S_R_O.
        # "right" stacks inwards from the right edge, so the last button in
        # the packing list ends up leftmost.
        left_to_right = [
            self.clear_button,
            self.paste_button,
            self.chain_button,
        ]

        packing_order = (
            left_to_right if side == "left" else list(reversed(left_to_right))
        )

        for button in packing_order:
            button.pack(side=side, padx=6)

    def create_filename_section(self):
        frame = ttk.LabelFrame(
            self.root,
            text="2. Initial file name",
        )
        frame.grid(
            row=3,
            column=0,
            sticky="ew",
            padx=10,
            pady=(0, 10),
        )
        frame.columnconfigure(5, weight=1)

        ttk.Label(
            frame,
            text="Prefix",
        ).grid(
            row=0,
            column=0,
            padx=(8, 4),
            pady=8,
        )

        self.prefix_entry = ttk.Entry(
            frame,
            textvariable=self.prefix_var,
            width=14,
        )
        self.prefix_entry.grid(
            row=0,
            column=1,
            pady=8,
        )

        ttk.Label(
            frame,
            text="Extension",
        ).grid(
            row=0,
            column=2,
            padx=(12, 4),
            pady=8,
        )

        self.extension_entry = ttk.Entry(
            frame,
            textvariable=self.extension_var,
            width=9,
        )
        self.extension_entry.grid(
            row=0,
            column=3,
            pady=8,
        )

        ttk.Label(
            frame,
            text="Filename",
        ).grid(
            row=0,
            column=4,
            padx=(12, 4),
            pady=8,
        )

        self.filename_entry = ttk.Entry(
            frame,
            textvariable=self.filename_var,
        )
        self.filename_entry.grid(
            row=0,
            column=5,
            sticky="ew",
            pady=8,
        )

        self.auto_button = ttk.Button(
            frame,
            text="Auto",
            command=self.auto_filename,
        )
        self.auto_button.grid(
            row=0,
            column=6,
            padx=(6, 8),
            pady=8,
        )

    def create_save_section(self):
        frame = ttk.Frame(self.root)
        frame.grid(
            row=4,
            column=0,
            sticky="ew",
            padx=10,
            pady=(0, 10),
        )

        ttk.Label(
            frame,
            textvariable=self.status_var,
        ).pack(side="left")

        self.save_button = ttk.Button(
            frame,
            text="Save initial file",
            command=self.save_initial_file,
        )
        self.save_button.pack(side="right")

    def create_processing_section(self):
        frame = ttk.LabelFrame(
            self.root,
            text="3. Optional processing after the initial file is saved",
        )
        frame.grid(
            row=5,
            column=0,
            sticky="ew",
            padx=10,
            pady=(0, 10),
        )
        frame.columnconfigure(3, weight=1)

        self.reverse_check = ttk.Checkbutton(
            frame,
            text="Reverse",
            variable=self.reverse_var,
            command=self.on_reverse_selected,
        )
        self.reverse_check.grid(
            row=0,
            column=0,
            sticky="w",
            padx=(8, 14),
            pady=(8, 4),
        )

        self.forward_check = ttk.Checkbutton(
            frame,
            text="Color + RTL",
            variable=self.forward_var,
            command=self.on_forward_selected,
        )
        self.forward_check.grid(
            row=0,
            column=1,
            sticky="w",
            padx=(0, 14),
            pady=(8, 4),
        )

        self.new_file_check = ttk.Checkbutton(
            frame,
            text="Write to new file",
            variable=self.new_file_var,
            command=self.update_processing_description,
        )
        self.new_file_check.grid(
            row=0,
            column=2,
            sticky="w",
            padx=(0, 14),
            pady=(8, 4),
        )

        self.process_button = ttk.Button(
            frame,
            text="Run selected processing",
            command=self.start_processing,
        )
        self.process_button.grid(
            row=0,
            column=3,
            sticky="e",
            padx=(8, 8),
            pady=(8, 4),
        )

        ttk.Label(
            frame,
            textvariable=self.processing_info_var,
        ).grid(
            row=1,
            column=0,
            columnspan=4,
            sticky="w",
            padx=8,
            pady=(2, 8),
        )

    def create_file_actions_section(self):
        frame = ttk.LabelFrame(
            self.root,
            text="4. Saved or processed file",
        )
        frame.grid(
            row=6,
            column=0,
            sticky="ew",
            padx=10,
            pady=(0, 10),
        )
        frame.columnconfigure(0, weight=1)

        self.saved_path_entry = ttk.Entry(
            frame,
            textvariable=self.saved_path_var,
            state="readonly",
        )
        self.saved_path_entry.grid(
            row=0,
            column=0,
            sticky="ew",
            padx=(8, 6),
            pady=8,
        )

        self.copy_path_button = ttk.Button(
            frame,
            text="Copy path",
            command=self.copy_current_path,
        )
        self.copy_path_button.grid(
            row=0,
            column=1,
            padx=(0, 6),
            pady=8,
        )

        self.open_file_button = ttk.Button(
            frame,
            text="Open file",
            command=self.open_current_file,
        )
        self.open_file_button.grid(
            row=0,
            column=2,
            padx=(0, 8),
            pady=8,
        )

    def create_log_section(self):
        frame = ttk.LabelFrame(
            self.root,
            text="Log",
        )
        frame.grid(
            row=7,
            column=0,
            sticky="ew",
            padx=10,
            pady=(0, 10),
        )
        frame.columnconfigure(0, weight=1)

        self.log_box = tk.Text(
            frame,
            height=LOG_HEIGHT,
            state="disabled",
            wrap="word",
            font=LOG_FONT,
        )
        self.log_box.grid(
            row=0,
            column=0,
            sticky="ew",
        )

        scrollbar = ttk.Scrollbar(
            frame,
            command=self.log_box.yview,
        )
        scrollbar.grid(
            row=0,
            column=1,
            sticky="ns",
        )

        self.log_box.configure(
            yscrollcommand=scrollbar.set,
        )

    def connect_traces(self):
        self.prefix_var.trace_add(
            "write",
            self.on_filename_pattern_changed,
        )
        self.extension_var.trace_add(
            "write",
            self.on_filename_pattern_changed,
        )
        self.filename_var.trace_add(
            "write",
            self.on_filename_edited,
        )

        # The preview has no textvariable, so content changes are watched
        # through the widget's modified flag.
        self.preview_box.bind(
            "<<Modified>>",
            self.on_preview_modified,
        )

    # ======================================================================
    # Logging and state
    # ======================================================================

    def log(self, message):
        timestamp = datetime.now().strftime("%H:%M:%S")

        self.log_box.configure(state="normal")
        self.log_box.insert(
            "end",
            f"{timestamp}  {message}\n",
        )
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def set_current_file(self, path):
        self.current_file_path = Path(path)
        self.saved_path_var.set(str(self.current_file_path))
        self.update_file_action_controls()
        self.update_processing_description()

    def update_file_action_controls(self):
        enabled = (
            self.current_file_path is not None
            and self.current_file_path.exists()
            and not self.processing
        )

        state = "normal" if enabled else "disabled"

        self.copy_path_button.configure(state=state)
        self.open_file_button.configure(state=state)

    def on_preview_modified(self, *_):
        # Fires twice per change: once with the flag set, once after reset.
        if not self.preview_box.edit_modified():
            return

        self.preview_box.edit_modified(False)
        self.update_preview_controls()

    def update_preview_controls(self):
        """Enable the text-dependent buttons only when the preview has text."""
        has_text = bool(self.preview_box.get("1.0", "end-1c").strip())
        enabled = has_text and not self.processing
        state = "normal" if enabled else "disabled"

        self.clear_button.configure(state=state)
        self.save_button.configure(state=state)
        self.chain_button.configure(state=state)

    def update_processing_controls(self):
        has_saved_file = (
            self.last_saved_path is not None and self.last_saved_path.exists()
        )
        processing_available = (
            has_saved_file and md_batch is not None and not self.processing
        )

        selection_state = "normal" if processing_available else "disabled"

        self.reverse_check.configure(state=selection_state)
        self.forward_check.configure(state=selection_state)

        if processing_available and self.reverse_var.get():
            self.new_file_check.configure(state="normal")
        else:
            self.new_file_check.configure(state="disabled")

            if self.forward_var.get():
                self.new_file_var.set(False)

        mode_selected = self.reverse_var.get() or self.forward_var.get()

        process_state = (
            "normal" if processing_available and mode_selected else "disabled"
        )
        self.process_button.configure(state=process_state)

        self.update_processing_description()

    def set_main_controls_enabled(self, enabled):
        state = "normal" if enabled else "disabled"

        self.browse_button.configure(state=state)
        self.paste_button.configure(state=state)
        self.prefix_entry.configure(state=state)
        self.extension_entry.configure(state=state)
        self.filename_entry.configure(state=state)
        self.auto_button.configure(state=state)

        self.preview_box.configure(state="normal" if enabled else "disabled")

        # Clear, Save and S_R_O depend on the preview content as well.
        self.update_preview_controls()

    # ======================================================================
    # Filename handling
    # ======================================================================

    def set_filename(self, filename):
        self.setting_filename = True
        self.filename_var.set(filename)
        self.setting_filename = False
        self.manual_filename = False

    def auto_filename(self):
        prefix = self.prefix_var.get().strip()
        extension = normalize_extension(self.extension_var.get())

        try:
            filename = first_free_filename(
                self.folder,
                prefix,
                extension,
            )
        except OSError as error:
            filename = build_filename(
                prefix,
                START_NUMBER,
                extension,
            )
            self.log(f"Folder could not be checked: {error}")

        self.set_filename(filename)

    def on_filename_pattern_changed(self, *_):
        if not self.manual_filename:
            self.auto_filename()

    def on_filename_edited(self, *_):
        if not self.setting_filename:
            self.manual_filename = True

    def validate_filename(self, filename):
        if not filename:
            self.log("The filename is empty.")
            return False

        if filename in {".", ".."}:
            self.log("The filename is not valid.")
            return False

        invalid = invalid_filename_characters(filename)

        if invalid:
            self.log("Invalid filename characters: " + " ".join(invalid))
            return False

        if filename.endswith(" ") or filename.endswith("."):
            self.log("A Windows filename cannot end with a space or dot.")
            return False

        return True

    # ======================================================================
    # Main actions
    # ======================================================================

    def browse_folder(self):
        initial_folder = self.folder if self.folder.exists() else Path.home()

        selected = filedialog.askdirectory(
            parent=self.root,
            initialdir=str(initial_folder),
            mustexist=False,
        )

        if not selected:
            return

        self.folder = Path(selected)
        self.folder_var.set(str(self.folder))

        self.log(f"Selected folder: {self.folder}")
        self.auto_filename()

    def paste_from_clipboard(self):
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            self.status_var.set("Clipboard has no text")
            self.log("Clipboard is empty or does not contain text.")
            return

        self.preview_box.delete("1.0", "end")
        self.preview_box.insert("1.0", text)

        self.status_var.set(f"Clipboard text loaded: {len(text)} characters")
        self.log(f"Loaded {len(text)} characters from clipboard.")

    def clear_preview(self):
        if not self.preview_box.get("1.0", "end-1c"):
            self.status_var.set("Preview is already empty")
            return

        self.preview_box.delete("1.0", "end")

        self.status_var.set("Preview cleared")
        self.log("Preview cleared.")

    def save_initial_file(self):
        """Save the preview text as the initial file.

        Returns True when a file was written, so the one-click chain knows
        whether it may continue with processing.
        """
        text = self.preview_box.get("1.0", "end-1c")

        if not text.strip():
            self.status_var.set("Nothing to save")
            self.log("The text preview is empty.")
            return False

        filename = self.filename_var.get().strip()

        if not self.validate_filename(filename):
            self.status_var.set("Invalid filename")
            return False

        try:
            self.folder.mkdir(
                parents=True,
                exist_ok=True,
            )
        except OSError as error:
            self.status_var.set("Folder creation failed")
            self.log(f"Could not create folder: {error}")
            return False

        path = self.folder / filename

        if path.exists():
            action = ask_duplicate_action(
                self.root,
                filename,
            )

            if action == "cancel":
                self.status_var.set("Save cancelled")
                self.log(f"Save cancelled because {filename} exists.")
                return False

            if action == "next":
                prefix = self.prefix_var.get().strip()
                extension = normalize_extension(self.extension_var.get())
                filename = first_free_filename(
                    self.folder,
                    prefix,
                    extension,
                )
                self.set_filename(filename)
                path = self.folder / filename

                self.log(f"Using next free filename: {filename}")

            if action == "overwrite":
                self.log(f"Overwrite confirmed: {filename}")

        try:
            path.write_text(
                text,
                encoding=ENCODING,
            )
        except OSError as error:
            self.status_var.set("Save failed")
            self.log(f"Save failed: {error}")
            return False

        self.last_saved_path = path

        # Processing always starts from the newly created initial file.
        self.set_current_file(path)

        # Each new file starts with the default processing choice.
        self.apply_default_processing()

        self.status_var.set(f"Saved: {filename}")
        self.log(f"Saved {len(text)} characters to {path}")

        self.auto_filename()
        self.update_processing_controls()

        return True

    def save_run_open(self):
        """Save, process with the default mode, then open the result."""
        if self.processing:
            self.status_var.set("Processing is already running")
            self.log("Processing is already running.")
            return

        self.pending_open = True

        if not self.save_initial_file():
            self.pending_open = False
            return

        self.start_processing()

        if not self.processing:
            # Processing could not start (no md_batch, or no mode selected).
            # The initial file exists, so open it instead of doing nothing.
            self.pending_open = False
            self.open_current_file()

    # ======================================================================
    # Processing options
    # ======================================================================

    def apply_default_processing(self):
        """Tick the checkbox named in DEFAULT_PROCESSING, or none."""
        mode = default_processing_mode()

        self.reverse_var.set(mode == "reverse")
        self.forward_var.set(mode == "forward")
        self.new_file_var.set(False)

    def on_reverse_selected(self):
        # These are checkboxes, but only one processing mode can run at a time.
        if self.reverse_var.get():
            self.forward_var.set(False)

        self.update_processing_controls()

    def on_forward_selected(self):
        # Color + RTL always replaces the initial file.
        if self.forward_var.get():
            self.reverse_var.set(False)
            self.new_file_var.set(False)

        self.update_processing_controls()

    def selected_processing_mode(self):
        if self.reverse_var.get():
            return "reverse"

        if self.forward_var.get():
            return "forward"

        return None

    def update_processing_description(self):
        if self.last_saved_path is None:
            self.processing_info_var.set("Save the initial file before processing.")
            return

        if self.processing:
            self.processing_info_var.set("Processing is running...")
            return

        mode = self.selected_processing_mode()

        if mode == "reverse":
            if self.new_file_var.get():
                predicted = reverse_output_path(self.last_saved_path)
                self.processing_info_var.set(f"Reverse output: {predicted.name}")
            else:
                self.processing_info_var.set("Reverse will replace the initial file.")
            return

        if mode == "forward":
            self.processing_info_var.set("Color + RTL will replace the initial file.")
            return

        self.processing_info_var.set("Choose Reverse or Color + RTL.")

    def start_processing(self):
        if self.processing:
            return

        if md_batch is None:
            self.log("Processing unavailable: md_batch could not be imported.")
            return

        if self.last_saved_path is None or not self.last_saved_path.exists():
            self.log("Save the initial file before processing.")
            self.update_processing_controls()
            return

        mode = self.selected_processing_mode()

        if mode is None:
            self.log("Choose Reverse or Color + RTL.")
            return

        new_file = mode == "reverse" and self.new_file_var.get()

        source_path = self.last_saved_path

        self.processing = True
        self.status_var.set("Processing...")
        self.set_main_controls_enabled(False)
        self.update_processing_controls()
        self.update_file_action_controls()

        self.log(f"Starting {mode}: " f"file={source_path}; new_file={new_file}")

        worker = threading.Thread(
            target=self.processing_worker,
            args=(source_path, mode, new_file),
            daemon=False,
        )
        worker.start()

        self.root.after(
            50,
            self.drain_processing_events,
        )

    def processing_worker(
        self,
        source_path,
        mode,
        new_file,
    ):
        try:
            report = md_batch.run_batch(
                [str(source_path)],
                mode,
                new_file,
                log=lambda message: self.events.put(("log", message)),
            )

            self.events.put(
                (
                    "done",
                    {
                        "report": report,
                        "source_path": source_path,
                        "mode": mode,
                        "new_file": new_file,
                    },
                )
            )
        except Exception as error:
            self.events.put(("error", str(error)))

    def drain_processing_events(self):
        while True:
            try:
                event_type, payload = self.events.get_nowait()
            except queue.Empty:
                break

            if event_type == "log":
                self.log(payload)
                continue

            if event_type == "error":
                self.finish_processing_error(payload)
                continue

            if event_type == "done":
                self.finish_processing_success(payload)

        if self.processing:
            self.root.after(
                50,
                self.drain_processing_events,
            )

    def finish_processing_success(self, payload):
        report = payload["report"]
        source_path = payload["source_path"]
        mode = payload["mode"]
        new_file = payload["new_file"]

        failed = sum(getattr(item, "status", "") == "error" for item in report)
        warned = sum(bool(getattr(item, "warnings", None)) for item in report)

        if failed:
            self.status_var.set("Processing failed")
            self.log(f"Processing finished with {failed} failed item(s).")
        else:
            self.status_var.set("Processing finished")

            if mode == "reverse" and new_file:
                output_path = reverse_output_path(source_path)

                if output_path.exists():
                    self.set_current_file(output_path)
                else:
                    self.set_current_file(source_path)
                    self.log(
                        "The expected new output path was not found; "
                        "the initial file remains selected."
                    )
            else:
                self.set_current_file(source_path)

            self.log(
                f"Processing finished: "
                f"mode={mode}; failed={failed}; warned={warned}"
            )

        chain_requested_open = self.pending_open
        open_after_processing = self.pending_open and not failed
        self.pending_open = False

        self.processing = False
        self.set_main_controls_enabled(True)
        self.update_processing_controls()
        self.update_file_action_controls()

        if open_after_processing:
            self.open_current_file()
        elif chain_requested_open:
            self.log("The file was not opened because processing failed.")

    def finish_processing_error(self, error_message):
        self.processing = False

        if self.pending_open:
            self.log("The file was not opened because processing failed.")

        self.pending_open = False

        self.status_var.set("Processing failed")
        self.log(f"Processing error: {error_message}")

        self.set_main_controls_enabled(True)
        self.update_processing_controls()
        self.update_file_action_controls()

    # ======================================================================
    # File actions
    # ======================================================================

    def copy_current_path(self):
        if self.current_file_path is None:
            self.log("No file path is available.")
            return

        path_text = str(self.current_file_path.resolve())

        self.root.clipboard_clear()
        self.root.clipboard_append(path_text)
        self.root.update()

        self.status_var.set("Path copied")
        self.log(f"Copied path: {path_text}")

    def open_current_file(self):
        if self.current_file_path is None:
            self.log("No file is available to open.")
            return

        if not self.current_file_path.exists():
            self.status_var.set("File not found")
            self.log(f"File not found: {self.current_file_path}")
            self.update_file_action_controls()
            return

        try:
            self.open_with_default_application(self.current_file_path)
        except OSError as error:
            self.status_var.set("Could not open file")
            self.log(f"Open failed: {error}")
            return

        self.status_var.set(f"Opened: {self.current_file_path.name}")
        self.log(f"Opened file: {self.current_file_path}")

    @staticmethod
    def open_with_default_application(path):
        if sys.platform.startswith("win"):
            os.startfile(str(path))
            return

        if sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
            return

        subprocess.Popen(["xdg-open", str(path)])

    # ======================================================================
    # Closing
    # ======================================================================

    def close(self):
        if self.processing:
            self.log(
                "Processing is still running. " "Wait for it to finish before closing."
            )
            self.status_var.set("Wait for processing to finish")
            return

        self.root.destroy()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
