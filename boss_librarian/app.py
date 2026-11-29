import argparse
from datetime import datetime
from pathlib import Path
import queue
import re
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from .library import Library, slot_name
from .editor import ParameterEditor
from .parameters import PARAMETERS
from .protocol import Cancelled, DEVICES, download
from .preview import WritePreview
from .transfer import ApplyError, apply_changes, changed_slots, read_write_backup, restore_backup


PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKUPS = PROJECT_ROOT / "backups"


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.library: Library | None = None
        self.file_path: Path | None = None
        self.saved_patches = None
        self.saved_original = None
        self.write_uncertain = False
        self.operation = None
        self.clipboard: tuple[str, tuple[bytes, ...]] | None = None
        self.events: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.worker: threading.Thread | None = None
        self.drag_source = None
        self.drag_position = None
        self.drop_target = None
        self.swap_source = None
        self.tap_editor = None
        self.tap_edit_slot = None
        self.root.title("Boss Librarian")
        self.root.geometry("960x720")
        self.root.minsize(740, 480)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        style = ttk.Style(root)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Treeview", rowheight=26)
        frame = ttk.Frame(root, padding=14)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Boss Librarian", font=("Segoe UI", 19, "bold")).pack(anchor="w")
        ttk.Label(
            frame,
            text="Arrange presets and edit parameters, then Apply changes to sync with your pedal.",
        ).pack(anchor="w", pady=(4, 12))

        connection = ttk.Frame(frame)
        connection.pack(fill="x")
        self.device = tk.StringVar(value="DD-500")
        self.device_box = ttk.Combobox(
            connection, textvariable=self.device, values=tuple(DEVICES), state="readonly", width=12,
        )
        self.device_box.pack(side="left")
        self.read_button = ttk.Button(connection, text="Read pedal...", command=self.read_pedal)
        self.read_button.pack(side="left", padx=8)
        self.cancel_button = ttk.Button(connection, text="Cancel transfer", command=self.cancel.set, state="disabled")
        self.cancel_button.pack(side="left")
        self.show_c = tk.BooleanVar(value=True)
        ttk.Checkbutton(connection, text="Show C slots", variable=self.show_c).pack(side="left", padx=12)
        self.open_button = ttk.Button(connection, text="Open library...", command=self.open_library)
        self.open_button.pack(side="right")
        self.save_button = ttk.Button(connection, text="Save library...", command=self.save_library)
        self.save_button.pack(side="right", padx=8)

        transfer_bar = ttk.Frame(frame)
        transfer_bar.pack(fill="x", pady=(8, 0))
        self.apply_button = ttk.Button(transfer_bar, text="Apply changes...", command=self.apply_to_pedal)
        self.apply_button.pack(side="left")
        self.restore_button = ttk.Button(transfer_bar, text="Restore write backup...", command=self.restore_write_backup)
        self.restore_button.pack(side="left", padx=8)
        ttk.Label(transfer_bar, text="Reselect a preset on the pedal after applying changes to hear it.").pack(side="left")

        toolbar = ttk.Frame(frame)
        toolbar.pack(fill="x", pady=12)
        self.edit_buttons = []
        for label, command in (
            ("Copy", self.copy), ("Paste", self.paste), ("Swap with...", self.swap_with),
            ("Rename...", self.rename),
            ("Parameters...", self.edit_parameters),
            ("Undo", self.undo), ("Redo", self.redo),
        ):
            button = ttk.Button(toolbar, text=label, command=command)
            button.pack(side="left", padx=(0, 6))
            self.edit_buttons.append(button)
        ttk.Label(toolbar, text="Search:").pack(side="left", padx=(14, 4))
        self.search = tk.StringVar()
        search_box = ttk.Entry(toolbar, textvariable=self.search)
        search_box.pack(side="left", fill="x", expand=True)
        self.search.trace_add("write", lambda *_: self.refresh())
        self.show_c.trace_add("write", lambda *_: self.refresh())

        tree_frame = ttk.Frame(frame)
        tree_frame.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(
            tree_frame, columns=("slot", "name", "mode", "tap", "change"),
            show="headings", selectmode="extended",
        )
        for column, label, width in (
            ("slot", "Pedal slot", 100), ("name", "Preset name", 340),
            ("mode", "Algorithm", 180), ("tap", "TAP/CTL function", 150),
            ("change", "Pending changes", 130),
        ):
            self.tree.heading(column, text=label)
            self.tree.column(column, width=width, minwidth=70, stretch=column == "name")
        scrollbar = ttk.Scrollbar(tree_frame, orient="vertical", command=self.scroll_table)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.tree.tag_configure("drop-target", background="#cfe5ff")
        self.tree.tag_configure("swap-source", background="#fff0c2")
        self.tree.tag_configure("bank-even", background="#ffffff")
        self.tree.tag_configure("bank-odd", background="#f0f3f6")
        self.tree.tag_configure("changed", foreground="#0b5795")
        self.tree.bind("<Double-1>", self.double_click)
        self.tree.bind("<MouseWheel>", lambda _: self.cancel_tap_edit(), add="+")
        self.tree.bind("<Configure>", lambda _: self.cancel_tap_edit(), add="+")
        self.tree.bind("<ButtonPress-1>", self.drag_start, add="+")
        self.tree.bind("<B1-Motion>", self.drag_motion)
        self.tree.bind("<ButtonRelease-1>", self.drag_end, add="+")
        self.tree.bind("<Leave>", lambda _: self.set_drop_target(None))
        self.tree.bind("<Escape>", self.cancel_rearrangement)
        self.tree.bind("<Return>", self.enter_swap)
        self.tree.bind("<Control-Return>", lambda _: self.edit_parameters())
        self.tree.bind("<Control-c>", lambda _: self.copy())
        self.tree.bind("<Control-v>", lambda _: self.paste())
        self.tree.bind("<F2>", lambda _: self.rename())
        self.tree.bind("<F3>", lambda _: self.edit_tap_function())
        self.tree.bind("<Control-Up>", lambda _: self.swap_adjacent(-1))
        self.tree.bind("<Control-Down>", lambda _: self.swap_adjacent(1))
        self.tree.bind("<Control-m>", lambda _: self.swap_with())
        self.root.bind("<Control-z>", lambda _: self.undo())
        self.root.bind("<Control-y>", lambda _: self.redo())
        self.root.bind("<Control-s>", lambda _: self.save_library())

        ttk.Label(
            frame,
            text="Enter: pick up preset; navigate; Enter: swap. Esc: cancel. Drag to swap.\n"
                 "Ctrl+Enter: parameters. F3 / double-click TAP/CTL: quick edit. Ctrl+Up/Down: swap. Ctrl+M: choose slot.\n"
                 "Copy/paste fills consecutive slots, including hidden C slots. Bank settings stay put.",
        ).pack(anchor="w", pady=(10, 6))
        self.progress = ttk.Progressbar(frame, maximum=99)
        self.progress.pack(fill="x")
        self.status = tk.StringVar(value="Connect one pedal over USB, or open a saved library.")
        ttk.Label(frame, textvariable=self.status, wraplength=880).pack(anchor="w", pady=(6, 0))
        self._set_busy(False)
        self.root.after(50, self.poll)

    def _set_busy(self, busy: bool):
        if busy:
            self.cancel_rearrangement()
        for button in (self.read_button, self.open_button, self.restore_button):
            button.configure(state="disabled" if busy else "normal")
        self.device_box.configure(state="disabled" if busy else "readonly")
        self.cancel_button.configure(state="normal" if busy else "disabled")
        state = "normal" if self.library is not None and not busy else "disabled"
        for button in (*self.edit_buttons, self.save_button):
            button.configure(state=state)
        can_apply = self.library is not None and self.library.changed and not busy and not self.write_uncertain
        self.apply_button.configure(state="normal" if can_apply else "disabled")

    def is_busy(self):
        return self.worker is not None

    def has_unsaved_changes(self):
        return self.library is not None and (
            self.library.patches != self.saved_patches or self.library.original != self.saved_original
        )

    def can_replace(self):
        if not self.has_unsaved_changes():
            return True
        choice = messagebox.askyesnocancel(
            "Unsaved library", "Save your local changes before continuing?", parent=self.root,
        )
        if choice is None:
            return False
        return self.save_library() if choice else True

    def set_library(self, library: Library, path: Path | None = None):
        self.library = library
        self.file_path = path
        self.saved_patches = library.patches
        self.saved_original = library.original
        self.write_uncertain = False
        self.clipboard = None
        self.device.set(library.device_name)
        self.search.set("")
        self.refresh()
        self._set_busy(self.is_busy())

    def refresh(self, select: tuple[str, ...] | None = None):
        selected = self.tree.selection() if select is None else select
        position = self.tree.yview()[0]
        self.cancel_tap_edit()
        self.cancel_drag()
        self.cancel_swap()
        self.tree.delete(*self.tree.get_children())
        if self.library is None:
            return
        term = self.search.get().casefold()
        tap_field = next(field for field in PARAMETERS[self.library.device_name] if field.key == "tap_function")
        for index in range(297):
            if not self.show_c.get() and index % 3 == 2:
                continue
            name, mode, slot = self.library.name(index), self.library.mode(index), slot_name(index)
            tap = tap_field.display(tap_field.read(self.library.patches[index], validate=False))
            if term and term not in f"{slot} {name} {mode} {tap}".casefold():
                continue
            changed = self.library.patches[index] != self.library.original[index]
            tags = ("bank-odd" if (index // 3) % 2 else "bank-even",)
            if changed:
                tags += ("changed",)
            self.tree.insert(
                "", "end", iid=str(index),
                values=(slot, name, mode, tap, "Modified" if changed else ""),
                tags=tags,
            )
        visible = [item for item in selected if self.tree.exists(item)]
        self.tree.selection_set(visible)
        if visible:
            self.tree.focus(visible[0])
        self.tree.yview_moveto(position)
        if not self.is_busy():
            saved = " - unsaved file changes" if self.has_unsaved_changes() else ""
            self.status.set(
                f"{self.library.device_name}: {self.library.changed} changes pending Apply"
                f"{saved}."
            )
            if self.write_uncertain:
                self.status.set("An interrupted write needs review. Read the pedal or restore its write backup.")
        self._set_busy(self.is_busy())

    def selected(self):
        return sorted(int(item) for item in self.tree.selection())

    def scroll_table(self, *args):
        self.cancel_tap_edit()
        self.tree.yview(*args)

    def double_click(self, event):
        row = self.tree.identify_row(event.y)
        if not row or self.library is None or self.is_busy():
            return "break"
        self.tree.selection_set(row)
        self.tree.focus(row)
        column = self.tree.identify_column(event.x)
        if column == "#4":
            self.edit_tap_function(int(row))
        else:
            self.rename()
        return "break"

    def edit_tap_function(self, index: int | None = None):
        if self.library is None or self.is_busy():
            return "break"
        if index is None:
            indices = self.selected()
            if len(indices) != 1:
                return "break"
            index = indices[0]
        box = self.tree.bbox(str(index), "tap")
        if not box:
            return "break"
        self.cancel_rearrangement()
        field = next(field for field in PARAMETERS[self.library.device_name] if field.key == "tap_function")
        self.tap_edit_slot = index
        self.tap_editor = ttk.Combobox(self.tree, values=field.choices, state="readonly")
        self.tap_editor.set(field.display(field.read(self.library.patches[index], validate=False)))
        self.tap_editor.place(x=box[0], y=box[1], width=box[2], height=box[3])
        self.tap_editor.bind("<<ComboboxSelected>>", self.commit_tap_edit)
        self.tap_editor.bind("<Return>", self.commit_tap_edit)
        self.tap_editor.bind("<Escape>", self.cancel_tap_edit)
        self.tap_editor.focus_set()
        return "break"

    def commit_tap_edit(self, event=None):
        if self.tap_editor is None or self.tap_edit_slot is None:
            return "break"
        if self.library is None or self.is_busy():
            self.cancel_tap_edit()
            return "break"
        index = self.tap_edit_slot
        try:
            self.library.edit_parameters(index, {"tap_function": self.tap_editor.get()})
        except ValueError as error:
            messagebox.showerror("Cannot change TAP/CTL", str(error), parent=self.root)
            return "break"
        self.refresh((str(index),))
        self.tree.focus_set()
        return "break"

    def cancel_tap_edit(self, event=None):
        if self.tap_editor is not None:
            self.tap_editor.destroy()
            self.tap_editor = None
            self.tap_edit_slot = None
            self.tree.focus_set()
        return "break" if event is not None else None

    def copy(self):
        if self.library is None or self.is_busy():
            return
        indices = self.selected()
        if indices:
            self.clipboard = self.library.device_name, self.library.copy(indices)
            self.status.set(f"Copied {len(indices)} presets. Select a destination and Paste.")

    def paste(self):
        if self.library is None or self.is_busy() or self.clipboard is None:
            return
        indices = self.selected()
        if not indices:
            return
        model, blocks = self.clipboard
        if model != self.library.device_name:
            messagebox.showerror("Incompatible clipboard", "Presets cannot be copied between pedal models.")
            return
        destination = indices[0]
        if destination + len(blocks) > 297:
            messagebox.showerror("Not enough slots", "Copied presets would extend past 99C.", parent=self.root)
            return
        end = slot_name(destination + len(blocks) - 1)
        if not messagebox.askyesno(
            "Paste presets",
            f"Replace {slot_name(destination)} through {end} in the library?\n\n"
            "You can undo this.",
            parent=self.root,
        ):
            return
        self.library.paste(destination, blocks)
        self.refresh(tuple(str(i) for i in range(destination, destination + len(blocks))))

    def rename(self):
        if self.library is None or self.is_busy():
            return
        indices = self.selected()
        if len(indices) != 1:
            return
        index = indices[0]
        name = simpledialog.askstring(
            "Rename preset", f"Name for {slot_name(index)} (16 ASCII characters maximum):",
            initialvalue=self.library.name(index), parent=self.root,
        )
        if name is None:
            return
        try:
            self.library.rename(index, name)
        except ValueError as error:
            messagebox.showerror("Invalid name", str(error), parent=self.root)
            return
        self.refresh()

    def undo(self):
        if self.library is not None and not self.is_busy():
            self.library.undo()
            self.refresh()

    def redo(self):
        if self.library is not None and not self.is_busy():
            self.library.redo()
            self.refresh()

    def edit_parameters(self):
        if self.library is None or self.is_busy():
            return "break"
        indices = self.selected()
        if len(indices) != 1:
            return "break"
        self.cancel_rearrangement()
        index = indices[0]
        try:
            editor = ParameterEditor(self.root, self.library, index)
            if editor.result is not None:
                self.library.edit_parameters(index, editor.result)
                self.refresh((str(index),))
        except ValueError as error:
            messagebox.showerror("Cannot edit parameters", str(error), parent=self.root)
        return "break"

    def swap_slots(self, source: int, destination: int):
        if self.library is None or self.is_busy() or source == destination:
            return
        self.library.swap(source, destination)
        self.refresh((str(destination),))
        if self.tree.exists(str(destination)):
            self.tree.see(str(destination))
        self.tree.focus_set()

    def enter_swap(self, event=None):
        if self.library is None or self.is_busy():
            return "break"
        indices = self.selected()
        if len(indices) != 1:
            self.status.set("Select one preset, then press Enter to pick it up for a swap.")
            return "break"
        current = indices[0]
        if self.swap_source is None:
            self.cancel_drag()
            self.swap_source = current
            item = str(current)
            self.tree.item(item, tags=(*self.tree.item(item, "tags"), "swap-source"))
            self.status.set(
                f"Picked up {slot_name(current)}. Navigate to a destination and press Enter to swap; Esc cancels."
            )
        else:
            source = self.swap_source
            self.cancel_swap()
            if source == current:
                self.refresh((str(current),))
            else:
                self.swap_slots(source, current)
        return "break"

    def cancel_swap(self):
        if self.swap_source is not None:
            item = str(self.swap_source)
            if self.tree.exists(item):
                tags = tuple(tag for tag in self.tree.item(item, "tags") if tag != "swap-source")
                self.tree.item(item, tags=tags)
            self.swap_source = None

    def cancel_rearrangement(self, event=None):
        self.cancel_tap_edit()
        pending = self.swap_source is not None
        self.cancel_drag()
        self.cancel_swap()
        if pending:
            self.status.set("Swap cancelled. No presets were changed.")
        return "break"

    def swap_adjacent(self, direction: int):
        indices = self.selected()
        if self.library is not None and not self.is_busy() and len(indices) == 1:
            visible = [int(item) for item in self.tree.get_children()]
            position = visible.index(indices[0]) + direction
            if 0 <= position < len(visible):
                self.swap_slots(indices[0], visible[position])
        return "break"

    def swap_with(self):
        indices = self.selected()
        if self.library is None or self.is_busy() or len(indices) != 1:
            return "break"
        source = indices[0]
        destination = simpledialog.askstring(
            "Swap presets", f"Swap {slot_name(source)} with which slot? (01A through 99C)",
            parent=self.root,
        )
        if destination is not None:
            match = re.fullmatch(r"(0?[1-9]|[1-9][0-9])([ABC])", destination.strip().upper())
            if match is None:
                messagebox.showerror("Invalid slot", "Enter a slot from 01A through 99C.", parent=self.root)
            else:
                index = (int(match[1]) - 1) * 3 + "ABC".index(match[2])
                self.swap_slots(source, index)
        return "break"

    def set_drop_target(self, target):
        if self.drop_target and self.tree.exists(self.drop_target):
            tags = tuple(tag for tag in self.tree.item(self.drop_target, "tags") if tag != "drop-target")
            self.tree.item(self.drop_target, tags=tags)
        self.drop_target = target
        if target and self.tree.exists(target):
            self.tree.item(target, tags=(*self.tree.item(target, "tags"), "drop-target"))

    def cancel_drag(self, event=None):
        self.set_drop_target(None)
        self.drag_source = None
        self.drag_position = None
        return "break"

    def drag_start(self, event):
        self.cancel_rearrangement()
        self.drag_source = self.tree.identify_row(event.y)
        self.drag_position = event.x, event.y
        if event.state & 0x0005:
            self.drag_source = None

    def is_dragging(self, event):
        return (
            self.drag_source is not None and self.drag_position is not None
            and self.library is not None and not self.is_busy()
            and len(self.tree.selection()) == 1
            and abs(event.x - self.drag_position[0]) + abs(event.y - self.drag_position[1]) >= 8
        )

    def drag_motion(self, event):
        target = self.tree.identify_row(event.y)
        if not self.is_dragging(event) or not target or target == self.drag_source:
            target = None
        self.set_drop_target(target)
        return "break"

    def drag_end(self, event):
        source = self.drag_source
        destination = self.tree.identify_row(event.y)
        swap = self.is_dragging(event) and destination and destination != source
        self.cancel_drag()
        if swap:
            self.swap_slots(int(source), int(destination))

    def save_library(self):
        if self.library is None or self.is_busy():
            return False
        filename = filedialog.asksaveasfilename(
            parent=self.root, title="Save library",
            defaultextension=".bosslib", filetypes=[("Boss Librarian library", "*.bosslib")],
            initialdir=str(self.file_path.parent if self.file_path else PROJECT_ROOT),
            initialfile=self.file_path.name if self.file_path else f"{self.library.device_name}-library.bosslib",
        )
        if not filename:
            return False
        path = Path(filename)
        if path.resolve().parent == BACKUPS.resolve():
            messagebox.showerror(
                "Keep backups unchanged", "Save the working library outside the backups folder.", parent=self.root,
            )
            return False
        try:
            self.library.save(path)
        except OSError as error:
            messagebox.showerror("Save failed", str(error), parent=self.root)
            return False
        self.file_path = path
        self.saved_patches = self.library.patches
        self.saved_original = self.library.original
        self.refresh()
        return True

    def open_library(self):
        if self.is_busy() or not self.can_replace():
            return
        filename = filedialog.askopenfilename(
            parent=self.root, title="Open library",
            filetypes=[("Boss Librarian library", "*.bosslib"), ("All files", "*.*")],
            initialdir=str(PROJECT_ROOT),
        )
        if not filename:
            return
        path = Path(filename)
        try:
            library = Library.load(path)
        except (OSError, ValueError) as error:
            messagebox.showerror("Open failed", str(error), parent=self.root)
            return
        self.set_library(library, None if path.resolve().parent == BACKUPS.resolve() else path)

    def read_pedal(self):
        if self.is_busy() or not self.can_replace():
            return
        model = self.device.get()
        if not messagebox.askokcancel(
            "Read pedal",
            f"Read all 99 banks from {model} and save a local snapshot?\n\n"
            "Close the BOSS editor and do not operate the pedal until the read finishes.",
            parent=self.root,
        ):
            return
        self.cancel.clear()
        self.operation = "read"
        self.progress["maximum"] = 99
        self.progress["value"] = 0

        def work():
            try:
                library = download(
                    model, lambda done, total: self.events.put(("progress", done, total)), self.cancel,
                )
                BACKUPS.mkdir(exist_ok=True)
                path = BACKUPS / f"{model}-{datetime.now():%Y%m%d-%H%M%S-%f}.bosslib"
                library.save(path)
                self.events.put(("complete", library, path))
            except Cancelled as error:
                self.events.put(("cancelled", str(error)))
            except Exception as error:
                self.events.put(("error", f"{type(error).__name__}: {error}"))

        self.worker = threading.Thread(target=work, daemon=True)
        self._set_busy(True)
        self.status.set(f"Reading {model}. Please do not operate the pedal during this transfer.")
        self.worker.start()

    def apply_to_pedal(self):
        if self.library is None or self.is_busy() or self.write_uncertain:
            return
        indices = changed_slots(self.library)
        if not indices:
            return
        rows = []
        for index in indices:
            before, after = self.library.original[index], self.library.patches[index]
            count = sum(a != b for a, b in zip(before, after))
            rows.append((
                slot_name(index), before[:16].decode("ascii").rstrip(), self.library.name(index),
                f"{count} MIDI bytes changed",
            ))
        if not WritePreview(self.root, self.library.device_name, rows).result:
            return
        plan = Library(self.library.device_name, self.library.banks, self.library.original,
                       self.library.patches, self.library.captured_at)
        self.start_write("apply", lambda progress: apply_changes(plan, BACKUPS, PROJECT_ROOT, progress, self.cancel))

    def restore_write_backup(self):
        if self.is_busy():
            return
        filename = filedialog.askopenfilename(
            parent=self.root, title="Restore originals from a write backup",
            initialdir=str(BACKUPS), filetypes=[("Write backup", "*.bosswrite")],
        )
        if not filename:
            return
        path = Path(filename)
        try:
            model, presets = read_write_backup(path)
        except (OSError, ValueError) as error:
            messagebox.showerror("Invalid write backup", str(error), parent=self.root)
            return
        rows = [
            (slot_name(index), "(read before restoration)", data[:16].decode("ascii").rstrip(), "Restore recorded original")
            for index, data in sorted(presets.items())
        ]
        if not WritePreview(self.root, model, rows, restore=True).result or not self.can_replace():
            return
        self.start_write("restore", lambda progress: restore_backup(path, BACKUPS, PROJECT_ROOT, progress, self.cancel))

    def start_write(self, operation, action):
        self.cancel.clear()
        self.operation = operation
        self.progress["value"] = 0

        def work():
            try:
                result = action(lambda stage, done, total: self.events.put(("write-progress", stage, done, total)))
                self.events.put(("write-complete", result))
            except ApplyError as error:
                self.events.put(("write-error", error))
            except Exception as error:
                self.events.put(("write-error", f"Unexpected transfer failure: {type(error).__name__}: {error}"))

        self.worker = threading.Thread(target=work, daemon=True)
        self._set_busy(True)
        self.status.set("Checking the pedal and preparing recovery data. Please do not operate the pedal.")
        self.worker.start()

    def poll(self):
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            if event[0] == "progress":
                self.progress["value"] = event[1]
                self.status.set(f"Reading bank {event[1]} of {event[2]}. Please do not operate the pedal.")
            elif event[0] == "write-progress":
                self.progress["maximum"] = event[3]
                self.progress["value"] = event[2]
                self.status.set(f"{event[1]}: {event[2]} of {event[3]}. Please do not operate the pedal.")
            else:
                self.worker = None
                if event[0] == "complete":
                    self.set_library(event[1])
                    self.status.set(f"Read complete. Original snapshot saved to {event[2]}.")
                elif event[0] == "error":
                    self.status.set("Read failed. The previous local library and the pedal are unchanged.")
                    messagebox.showerror("Read failed", event[1], parent=self.root)
                elif event[0] == "write-complete":
                    result = event[1]
                    if self.operation == "restore":
                        self.set_library(result.library, result.working_path)
                    else:
                        self.library.original = result.library.original
                        self.file_path = result.working_path
                        self.saved_patches = self.library.patches
                        self.saved_original = self.library.original
                        self.refresh()
                    self.status.set(f"Transfer complete and verified. Working library saved to {result.working_path}.")
                elif event[0] == "write-error":
                    error = event[1]
                    if isinstance(error, ApplyError):
                        if self.operation == "restore" and (error.verified or error.uncertain_slot is not None):
                            self.set_library(error.library)
                            self.saved_patches = self.saved_original = None
                        elif self.operation == "apply":
                            self.library.original = error.library.original
                        self.write_uncertain = error.uncertain_slot is not None
                        self.refresh()
                    else:
                        self.write_uncertain = True
                        self.refresh()
                    self.status.set(str(error))
                    messagebox.showerror("Transfer stopped", str(error), parent=self.root)
                else:
                    self.status.set(event[1])
                self._set_busy(False)
                self.operation = None
        self.root.after(50, self.poll)

    def close(self):
        if self.is_busy():
            self.cancel.set()
            self.status.set(
                "Stopping transfer; any current preset write will finish and be verified first. "
                "Close again after the transfer stops."
            )
            return
        if self.can_replace():
            self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description="Offline BOSS librarian with verified preset synchronization")
    parser.add_argument("--library", type=Path)
    parser.add_argument("--smoke-test", action="store_true")
    args = parser.parse_args()
    root = tk.Tk()
    app = App(root)
    if args.library is not None:
        try:
            path = args.library
            app.set_library(Library.load(path), None if path.resolve().parent == BACKUPS.resolve() else path)
        except (OSError, ValueError) as error:
            messagebox.showerror("Open failed", str(error), parent=root)
    if args.smoke_test:
        root.update()
        if app.library is not None and len(app.tree.get_children()) != 297:
            raise RuntimeError("The interface did not render all 297 presets.")
        print("Desktop UI initialized successfully.")
        root.destroy()
    else:
        root.mainloop()
