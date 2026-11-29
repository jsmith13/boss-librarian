"""Lossless local snapshots and undoable operations; never talks to hardware."""

import base64
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path

from .protocol import DEVICES
from .parameters import update_patch
from .storage import atomic_json


def slot_name(index: int) -> str:
    if not 0 <= index < 297:
        raise ValueError("Invalid patch slot.")
    return f"{index // 3 + 1:02}{'ABC'[index % 3]}"


@dataclass
class Library:
    device_name: str
    banks: tuple[bytes, ...]
    original: tuple[bytes, ...]
    patches: tuple[bytes, ...]
    captured_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    _undo: list[tuple[bytes, ...]] = field(default_factory=list, init=False, repr=False)
    _redo: list[tuple[bytes, ...]] = field(default_factory=list, init=False, repr=False)

    def __post_init__(self):
        if self.device_name not in DEVICES:
            raise ValueError("Unsupported pedal model.")
        device = DEVICES[self.device_name]
        for blocks, count, size in (
            (self.banks, 99, device.bank_size),
            (self.original, 297, device.patch_size),
            (self.patches, 297, device.patch_size),
        ):
            if len(blocks) != count or any(
                not isinstance(block, bytes) or len(block) != size
                or any(byte > 127 for byte in block)
                for block in blocks
            ):
                raise ValueError("Library has incomplete or invalid MIDI blocks.")
        if not isinstance(self.captured_at, str):
            raise ValueError("Invalid snapshot timestamp.")

    @property
    def changed(self) -> int:
        return sum(a != b for a, b in zip(self.original, self.patches))

    def name(self, index: int) -> str:
        return self.patches[index][:16].decode("ascii").rstrip()

    def mode(self, index: int) -> str:
        mode = self.patches[index][16]
        modes = DEVICES[self.device_name].modes
        return modes[mode] if mode < len(modes) else f"Unknown ({mode})"

    def _commit(self, patches: list[bytes]):
        updated = tuple(patches)
        if updated == self.patches:
            return
        self._undo.append(self.patches)
        self._redo.clear()
        self.patches = updated

    def rename(self, index: int, name: str):
        slot_name(index)
        if not isinstance(name, str) or len(name) > 16 or any(not 32 <= ord(c) <= 126 for c in name):
            raise ValueError("Names must contain up to 16 printable ASCII characters.")
        patches = list(self.patches)
        patches[index] = name.ljust(16).encode("ascii") + patches[index][16:]
        self._commit(patches)

    def copy(self, indices: list[int]) -> tuple[bytes, ...]:
        if not indices:
            raise ValueError("Select at least one patch.")
        for index in indices:
            slot_name(index)
        return tuple(self.patches[index] for index in indices)

    def paste(self, destination: int, blocks: tuple[bytes, ...]):
        slot_name(destination)
        if not blocks or destination + len(blocks) > 297:
            raise ValueError("Copied patches would extend past 99C.")
        size = DEVICES[self.device_name].patch_size
        if any(len(block) != size or any(b > 127 for b in block) for block in blocks):
            raise ValueError("Clipboard contains incompatible patches.")
        patches = list(self.patches)
        patches[destination:destination + len(blocks)] = blocks
        self._commit(patches)

    def swap(self, source: int, destination: int):
        slot_name(source)
        slot_name(destination)
        patches = list(self.patches)
        patches[source], patches[destination] = patches[destination], patches[source]
        self._commit(patches)

    def edit_parameters(self, index: int, changes: dict[str, str]):
        slot_name(index)
        patches = list(self.patches)
        patches[index] = update_patch(self.device_name, patches[index], changes)
        self._commit(patches)

    def undo(self):
        if self._undo:
            self._redo.append(self.patches)
            self.patches = self._undo.pop()

    def redo(self):
        if self._redo:
            self._undo.append(self.patches)
            self.patches = self._redo.pop()

    def save(self, path: Path):
        payload = {
            "format": "boss-librarian", "version": 1,
            "device": self.device_name, "captured_at": self.captured_at,
            "banks": [base64.b64encode(b).decode("ascii") for b in self.banks],
            "original": [base64.b64encode(b).decode("ascii") for b in self.original],
            "patches": [base64.b64encode(b).decode("ascii") for b in self.patches],
        }
        atomic_json(path, payload)

    @classmethod
    def load(cls, path: Path):
        if path.stat().st_size > 2_000_000:
            raise ValueError("Library file is unexpectedly large.")
        with path.open(encoding="utf-8") as file:
            payload = json.load(file)
        if (
            not isinstance(payload, dict)
            or payload.get("format") != "boss-librarian"
            or type(payload.get("version")) is not int
            or payload["version"] != 1
        ):
            raise ValueError("Not a supported Boss Librarian file.")
        try:
            blocks = {}
            for key in ("banks", "original", "patches"):
                values = payload[key]
                if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
                    raise ValueError("Invalid library block list.")
                blocks[key] = tuple(base64.b64decode(value, validate=True) for value in values)
            return cls(payload["device"], blocks["banks"], blocks["original"],
                       blocks["patches"], payload["captured_at"])
        except (KeyError, TypeError) as error:
            raise ValueError("Library file is missing required data.") from error
