import json
from pathlib import Path
import tempfile
import unittest

from boss_librarian.library import Library
from boss_librarian.protocol import DEVICES


def library(device_name="DD-500"):
    device = DEVICES[device_name]
    patches = tuple(
        f"Patch {i}".ljust(16).encode("ascii") + bytes((i % 12,))
        + bytes([i % 128]) * (device.patch_size - 17)
        for i in range(297)
    )
    return Library(device_name, (bytes(device.bank_size),) * 99, patches, patches)


class LibraryTests(unittest.TestCase):
    def test_copy_is_detached_and_preserves_all_parameters(self):
        lib = library()
        clipboard = lib.copy([0, 4])
        lib.rename(0, "Changed")
        lib.paste(2, clipboard)
        self.assertEqual(lib.patches[2:4], (lib.original[0], lib.original[4]))
        self.assertEqual(lib.banks, (bytes(6),) * 99)

    def test_swap_rename_undo_redo(self):
        lib = library()
        original = lib.patches
        lib.swap(0, 296)
        self.assertEqual(lib.changed, 2)
        lib.rename(0, "New name")
        self.assertEqual(lib.patches[0][16:], original[296][16:])
        lib.undo()
        self.assertEqual(lib.patches[0], original[296])
        lib.undo()
        self.assertEqual(lib.patches, original)
        lib.redo()
        self.assertEqual(lib.patches[296], original[0])
        lib.rename(1, "Another")
        lib.redo()
        self.assertEqual(lib.name(1), "Another")

    def test_invalid_edits_do_not_modify_library(self):
        lib = library()
        for name in ("a" * 17, "line\nbreak", "\u00e9"):
            with self.assertRaises(ValueError):
                lib.rename(0, name)
        with self.assertRaises(ValueError):
            lib.paste(296, lib.copy([0, 1]))
        with self.assertRaises(ValueError):
            lib.paste(0, library("RV-500").copy([0]))
        self.assertEqual(lib.changed, 0)

    def test_roundtrip_preserves_snapshot_and_working_copy(self):
        for model in DEVICES:
            lib = library(model)
            lib.swap(0, 8)
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "library.bosslib"
                lib.save(path)
                loaded = Library.load(path)
                self.assertEqual(loaded.banks, lib.banks)
                self.assertEqual(loaded.original, lib.original)
                self.assertEqual(loaded.patches, lib.patches)
                payload = json.loads(path.read_text())
                payload["patches"].pop()
                path.write_text(json.dumps(payload))
                with self.assertRaises(ValueError):
                    Library.load(path)


if __name__ == "__main__":
    unittest.main()
