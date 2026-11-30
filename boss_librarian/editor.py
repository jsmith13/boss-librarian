from decimal import Decimal
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from .library import slot_name
from .parameters import PARAMETERS, update_patch


class ParameterEditor(simpledialog.Dialog):
    def __init__(self, parent, library, index):
        self.device_name = library.device_name
        self.patch = library.patches[index]
        self.fields = PARAMETERS[self.device_name]
        self.initial = {
            field.key: field.display(field.read(self.patch, validate=False)) for field in self.fields
        }
        self.variables = {}
        self.widgets = {}
        self.labels = {}
        self.frames = {}
        self.description = f"{slot_name(index)} - {library.name(index)}"
        super().__init__(parent, title=f"{self.device_name} - parameters")

    def body(self, master):
        ttk.Label(master, text=self.description, font=("Segoe UI", 12, "bold")).pack(anchor="w", pady=6)
        ttk.Label(
            master, text="Use Apply changes in the librarian to sync your edits with the pedal.\n"
                         "Switching algorithms keeps stored parameter values.",
            wraplength=740,
        ).pack(anchor="w", pady=(0, 10))
        content = ttk.Frame(master)
        content.pack(fill="both", expand=True)
        self.navigation = ttk.Treeview(content, show="tree", selectmode="browse", height=18)
        self.navigation.column("#0", width=185, stretch=False)
        self.navigation.tag_configure("inactive", foreground="#888888")
        self.navigation.pack(side="left", fill="y", padx=(0, 12))
        navigation_scroll = ttk.Scrollbar(content, orient="vertical", command=self.navigation.yview)
        self.navigation.configure(yscrollcommand=navigation_scroll.set)
        navigation_scroll.pack(side="left", fill="y")
        self.canvas = tk.Canvas(content, width=490, height=420, highlightthickness=0)
        scrollbar = ttk.Scrollbar(content, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        container = ttk.Frame(self.canvas)
        container.columnconfigure(0, weight=1)
        window = self.canvas.create_window(0, 0, window=container, anchor="nw")
        container.bind("<Configure>", lambda _: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda event: self.canvas.itemconfigure(window, width=event.width))
        self.canvas.bind("<MouseWheel>", self.scroll)
        groups = {}
        first_widget = None
        for field in self.fields:
            if field.group not in groups:
                frame = ttk.Frame(container, padding=14)
                frame.grid(row=0, column=0, sticky="nsew")
                frame.columnconfigure(1, weight=1)
                self.frames[field.group] = frame
                self.navigation.insert("", "end", iid=field.group, text=field.group)
                groups[field.group] = frame, 0
            frame, row = groups[field.group]
            label = ttk.Label(frame, text=field.label)
            label.grid(row=row, column=0, sticky="w", padx=(0, 20), pady=5)
            self.labels[field.key] = label
            variable = tk.StringVar(value=self.initial[field.key])
            self.variables[field.key] = variable
            if field.choices:
                widget = ttk.Combobox(
                    frame, textvariable=variable, values=field.choices, state="readonly", width=22,
                )
            else:
                widget = ttk.Spinbox(
                    frame, textvariable=variable, width=22,
                    from_=field.display(field.minimum), to=field.display(field.maximum),
                    increment=str(Decimal(1) / field.scale),
                )
            widget.grid(row=row, column=1, sticky="ew", pady=5)
            widget.bind("<MouseWheel>", self.scroll)
            label.bind("<MouseWheel>", self.scroll)
            self.widgets[field.key] = widget
            ttk.Label(frame, text=field.unit).grid(row=row, column=2, sticky="w", padx=8)
            groups[field.group] = frame, row + 1
            if first_widget is None:
                first_widget = widget
        ttk.Label(
            master, text="Grey controls are inactive and will not be changed. OK saves one undoable edit.\n"
                         "CONTROL/ASSIGN endpoint values use the target's native units. System preferences can override pedal controls.",
            wraplength=740,
        ).pack(anchor="w", pady=(10, 4))
        self.navigation.bind("<<TreeviewSelect>>", self.show_group)
        for field in self.fields:
            if field.choices:
                self.variables[field.key].trace_add("write", lambda *_: self.refresh_states())
        first_group = self.fields[0].group
        self.navigation.selection_set(first_group)
        self.navigation.focus(first_group)
        self.show_group()
        self.refresh_states()
        return first_widget

    def scroll(self, event):
        self.canvas.yview_scroll(-int(event.delta / 120), "units")
        return "break"

    def show_group(self, event=None):
        selected = self.navigation.selection()
        if not selected:
            return
        for group, frame in self.frames.items():
            if group == selected[0]:
                frame.grid()
            else:
                frame.grid_remove()
        self.canvas.yview_moveto(0)

    def preview(self):
        patch = bytearray(self.patch)
        for field in self.fields:
            if field.choices and self.variables[field.key].get() in field.choices:
                patch[field.address:field.address + field.width] = field.encode(self.variables[field.key].get())
        return bytes(patch)

    def refresh_states(self):
        preview = self.preview()
        enabled_groups = set()
        for field in self.fields:
            enabled = field.active(preview)
            self.widgets[field.key].configure(
                state=("readonly" if field.choices else "normal") if enabled else "disabled",
            )
            self.labels[field.key].state(["!disabled"] if enabled else ["disabled"])
            if enabled:
                enabled_groups.add(field.group)
        for group in self.frames:
            self.navigation.item(group, tags=() if group in enabled_groups else ("inactive",))

    def validate(self):
        preview = self.preview()
        self.changes = {
            field.key: self.variables[field.key].get()
            for field in self.fields
            if field.active(preview) and self.variables[field.key].get() != self.initial[field.key]
        }
        try:
            update_patch(self.device_name, self.patch, self.changes)
        except ValueError as error:
            messagebox.showerror("Invalid parameter", str(error), parent=self)
            return False
        return True

    def apply(self):
        self.result = self.changes
