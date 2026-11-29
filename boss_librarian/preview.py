import tkinter as tk
from tkinter import simpledialog, ttk


class WritePreview(simpledialog.Dialog):
    def __init__(self, parent, model: str, rows: list[tuple[str, str, str, str]], restore=False):
        self.model, self.rows, self.restore = model, rows, restore
        self.result = False
        super().__init__(parent, title="Restore original presets" if restore else "Apply changes to pedal")

    def body(self, master):
        action = "Restore" if self.restore else "Write"
        ttk.Label(
            master, text=f"{action} {len(self.rows)} stored presets on {self.model}?",
            font=("Segoe UI", 12, "bold"),
        ).pack(anchor="w", pady=(0, 8))
        text = (
            "These recorded originals will replace the current presets in the listed slots."
            if self.restore else "Only the listed local changes will be sent. Hidden C slots are included."
        )
        text += (
            "\nAffected presets are freshly backed up before writing. Every write is read back and verified."
            "\nBank/system settings and the temporary editing buffer are not written."
            "\nClose the BOSS editor. Do not operate, disconnect, or power off the pedal during transfer."
        )
        ttk.Label(master, text=text, wraplength=780).pack(anchor="w", pady=(0, 10))
        frame = ttk.Frame(master)
        frame.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(
            frame, columns=("slot", "old", "new", "details"), show="headings",
            height=min(16, max(3, len(self.rows))),
        )
        for column, label, width in (
            ("slot", "Slot", 65), ("old", "Current preset" if self.restore else "Captured preset", 180),
            ("new", "Restore original" if self.restore else "Local preset", 180),
            ("details", "Changes", 350),
        ):
            self.tree.heading(column, text=label)
            self.tree.column(column, width=width, minwidth=50)
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        for row in self.rows:
            self.tree.insert("", "end", values=row)

    def buttonbox(self):
        frame = ttk.Frame(self, padding=10)
        frame.pack()
        ttk.Button(
            frame, text="Restore to pedal" if self.restore else "Apply to pedal", command=self.ok,
        ).pack(side="left", padx=6)
        ttk.Button(frame, text="Cancel", command=self.cancel).pack(side="left", padx=6)
        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)

    def apply(self):
        self.result = True
