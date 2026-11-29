import base64
from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
import threading
import time

import mido

from .library import Library, slot_name
from .parameters import PARAMETERS
from .protocol import (
    Cancelled, DEVICES, Reader, bank_address, data_set, download, parse_data, patch_address,
)
from .storage import atomic_json


class Writer(Reader):
    def __init__(self, device, slots: tuple[int, ...]):
        super().__init__(device)
        if not slots or any(type(index) is not int or not 0 <= index < 297 for index in slots):
            raise ValueError("Specify the stored preset slots allowed for this transfer.")
        self.slots = frozenset(slots)

    def _send(self, message: bytes):
        if self.device_id is not None:
            response = parse_data(message, self.device, self.device_id)
            if response is not None:
                address, data = response
                allowed = any(
                    patch_address(index) <= address
                    and address + len(data) <= patch_address(index) + self.device.patch_size
                    for index in self.slots
                )
                if not allowed or not 1 <= len(data) <= 128:
                    raise ValueError("Write is outside the explicitly allowed stored preset slots.")
                if self.output is None:
                    raise RuntimeError("MIDI output is not open.")
                self.output.send(mido.Message.from_bytes(message))
                return
        super()._send(message)

    def write_patch(self, index: int, data: bytes):
        if index not in self.slots or self.device_id is None:
            raise ValueError("Preset is not authorized for this transfer.")
        if len(data) != self.device.patch_size or any(byte > 127 for byte in data):
            raise ValueError("Invalid preset block.")
        address = patch_address(index)
        # Finish and verify this preset before honoring cancellation between presets.
        for offset in range(0, len(data), 128):
            self._send(data_set(self.device, self.device_id, address + offset, data[offset:offset + 128]))
            time.sleep(0.05)
        if self.read(address, len(data)) != data:
            raise RuntimeError(f"{slot_name(index)} did not match the requested data after writing.")


@dataclass(frozen=True)
class ApplyResult:
    library: Library
    working_path: Path
    backup_path: Path | None


class ApplyError(Exception):
    def __init__(self, message, library, verified, backup_path, uncertain_slot=None):
        super().__init__(message)
        self.library = library
        self.verified = tuple(verified)
        self.backup_path = backup_path
        self.uncertain_slot = uncertain_slot


def changed_slots(library: Library) -> tuple[int, ...]:
    return tuple(index for index in range(297) if library.original[index] != library.patches[index])


def _validate_patch(model: str, data: bytes):
    device = DEVICES[model]
    if len(data) != device.patch_size or any(byte > 127 for byte in data):
        raise ValueError("Invalid MIDI preset block.")
    if any(not 32 <= byte <= 126 for byte in data[:16]) or data[16] >= len(device.modes):
        raise ValueError("Preset has an invalid name or algorithm.")
    for field in PARAMETERS[model]:
        field.read(data, validate=field.active(data))


def apply_changes(library: Library, backup_folder: Path, working_folder: Path, progress, cancel: threading.Event):
    slots = changed_slots(library)
    if not slots:
        raise ValueError("There are no local changes to apply.")
    originals = list(library.original)
    verified = []
    uncertain_slot = None
    backup_path = None
    planned_path = None
    record = None
    device = DEVICES[library.device_name]
    stamp = f"{library.device_name}-{datetime.now():%Y%m%d-%H%M%S-%f}"

    def check_cancel():
        if cancel.is_set():
            raise Cancelled("Transfer cancelled between presets.")

    def resulting_library():
        return Library(library.device_name, library.banks, tuple(originals),
                       library.patches, library.captured_at)

    try:
        for index in slots:
            _validate_patch(library.device_name, library.patches[index])
        with Writer(device, slots) as writer:
            bank_indices = sorted({index // 3 for index in slots})
            banks = []
            for done, bank in enumerate(bank_indices, 1):
                check_cancel()
                current = writer.read(bank_address(bank), device.bank_size)
                if current != library.banks[bank]:
                    raise RuntimeError(f"Bank {bank + 1:02} settings changed on the pedal. Read it again before applying.")
                banks.append({"bank": bank, "data": base64.b64encode(current).decode("ascii")})
                progress("Checking bank settings", done, len(bank_indices))
            entries = []
            for done, index in enumerate(slots, 1):
                check_cancel()
                current = writer.read(patch_address(index), device.patch_size)
                if current != library.original[index]:
                    raise RuntimeError(
                        f"{slot_name(index)} changed on the pedal since this library was read. "
                        "No overwrite was allowed. Save your local edits and read the pedal again."
                    )
                entries.append({
                    "slot": index, "original": base64.b64encode(current).decode("ascii"),
                    "intended": base64.b64encode(library.patches[index]).decode("ascii"), "state": "pending",
                })
                progress("Checking affected presets", done, len(slots))
            backup_folder.mkdir(parents=True, exist_ok=True)
            working_folder.mkdir(parents=True, exist_ok=True)
            candidate = backup_folder / f"{stamp}.bosswrite"
            prepared = {
                "format": "boss-write-backup", "version": 1, "device": library.device_name,
                "created_at": datetime.now().isoformat(), "state": "prepared", "banks": banks,
                "presets": entries,
            }
            atomic_json(candidate, prepared)
            backup_path, record = candidate, prepared
            planned_path = working_folder / f"{stamp}-planned.bosslib"
            library.save(planned_path)
            record["planned_library"] = str(planned_path)
            atomic_json(backup_path, record)
            for done, entry in enumerate(entries, 1):
                check_cancel()
                index = entry["slot"]
                if writer.read(bank_address(index // 3), device.bank_size) != library.banks[index // 3]:
                    raise RuntimeError(f"Bank {index // 3 + 1:02} settings changed during the transfer.")
                if writer.read(patch_address(index), device.patch_size) != library.original[index]:
                    raise RuntimeError(f"{slot_name(index)} changed during the transfer. Stopped before overwriting it.")
                entry["state"] = "writing"
                record["state"] = "writing"
                atomic_json(backup_path, record)
                uncertain_slot = index
                writer.write_patch(index, library.patches[index])
                originals[index] = library.patches[index]
                verified.append(index)
                uncertain_slot = None
                entry["state"] = "verified"
                atomic_json(backup_path, record)
                progress("Writing and verifying presets", done, len(slots))
        result = resulting_library()
        working_path = working_folder / f"{stamp}-applied.bosslib"
        result.save(working_path)
        record["state"] = "complete"
        atomic_json(backup_path, record)
        return ApplyResult(result, working_path, backup_path)
    except Exception as error:
        detail = str(error)
        if record is not None:
            record["state"] = "cancelled" if isinstance(error, Cancelled) else "failed"
            record["error"] = f"{type(error).__name__}: {error}"
            try:
                atomic_json(backup_path, record)
            except OSError as logging_error:
                detail += f"\nCould not update the transfer record: {logging_error}"
        if uncertain_slot is not None:
            summary = (
                f"Write failed at {slot_name(uncertain_slot)}; that preset may be partially written. "
                f"{len(verified)} earlier preset writes were verified."
            )
        elif len(verified) == len(slots):
            summary = f"All {len(slots)} preset writes were verified, but finalization failed."
        elif verified:
            summary = f"Transfer stopped after {len(verified)} verified preset writes."
        else:
            summary = "Transfer stopped before any writes; the pedal was not modified."
        if backup_path is not None:
            detail += f"\nOriginal affected presets are saved in: {backup_path}"
        if planned_path is not None and planned_path.exists():
            detail += f"\nYour planned local edits are saved in: {planned_path}"
        raise ApplyError(f"{summary}\n{detail}", resulting_library(), verified,
                         backup_path, uncertain_slot) from error


def read_write_backup(path: Path) -> tuple[str, dict[int, bytes]]:
    if path.stat().st_size > 2_000_000:
        raise ValueError("Write backup is unexpectedly large.")
    with path.open(encoding="utf-8") as file:
        record = json.load(file)
    if (
        not isinstance(record, dict) or record.get("format") != "boss-write-backup"
        or type(record.get("version")) is not int or record["version"] != 1
        or not isinstance(record.get("device"), str) or record["device"] not in DEVICES
        or not isinstance(record.get("presets"), list) or not 1 <= len(record["presets"]) <= 297
    ):
        raise ValueError("Not a supported write backup.")
    model = record["device"]
    presets = {}
    for entry in record["presets"]:
        if (
            not isinstance(entry, dict) or type(entry.get("slot")) is not int
            or not 0 <= entry["slot"] < 297 or entry["slot"] in presets
            or not isinstance(entry.get("original"), str)
        ):
            raise ValueError("Write backup contains invalid or duplicate preset slots.")
        data = base64.b64decode(entry["original"], validate=True)
        _validate_patch(model, data)
        presets[entry["slot"]] = data
    return model, presets


def restore_backup(path: Path, backup_folder: Path, working_folder: Path, progress, cancel: threading.Event):
    model, presets = read_write_backup(path)
    current = download(model, lambda done, total: progress("Reading current pedal", done, total), cancel)
    patches = list(current.patches)
    for index, data in presets.items():
        patches[index] = data
    plan = Library(model, current.banks, current.original, tuple(patches), current.captured_at)
    if not changed_slots(plan):
        working_folder.mkdir(parents=True, exist_ok=True)
        working_path = working_folder / f"{model}-{datetime.now():%Y%m%d-%H%M%S-%f}-restored.bosslib"
        plan.save(working_path)
        return ApplyResult(plan, working_path, None)
    return apply_changes(plan, backup_folder, working_folder, progress, cancel)
