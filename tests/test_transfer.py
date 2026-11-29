import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from boss_librarian.library import Library
from boss_librarian.protocol import DEVICES, bank_address, data_set, decode_number, parse_data, patch_address
from boss_librarian.transfer import ApplyError, Writer, apply_changes, read_write_backup, restore_backup
from test_parameters import valid_patch


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.model = "RV-500"
        self.device = DEVICES[self.model]
        block = valid_patch(self.model)
        self.library = Library(self.model, (bytes(self.device.bank_size),) * 99, (block,) * 297, (block,) * 297)
        self.library.rename(294, "Updated 99A")
        self.store = dict(enumerate(self.library.original))
        self.writes = []
        self.fake = Mock()
        self.fake.__enter__ = Mock(return_value=self.fake)
        self.fake.__exit__ = Mock(return_value=False)
        self.fake.read.side_effect = self.read
        self.fake.write_patch.side_effect = self.write
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.cancel = threading.Event()

    def read(self, address, size):
        for index in range(297):
            if address == patch_address(index):
                self.assertEqual(size, self.device.patch_size)
                return self.store[index]
        for bank in range(99):
            if address == bank_address(bank):
                self.assertEqual(size, self.device.bank_size)
                return self.library.banks[bank]
        self.fail("Unexpected MIDI read address")

    def write(self, index, data):
        self.writes.append(index)
        self.store[index] = data

    def apply(self):
        with patch("boss_librarian.transfer.Writer", return_value=self.fake):
            return apply_changes(self.library, self.folder / "backups", self.folder, Mock(), self.cancel)

    def test_guarded_chunks_and_readback_for_both_models(self):
        for model, device in DEVICES.items():
            with self.subTest(model=model), patch("boss_librarian.transfer.time.sleep"):
                writer = Writer(device, (294,))
                writer.device_id = 16
                writer.output = Mock()
                block = valid_patch(model)
                writer.read = Mock(return_value=block)
                writer.write_patch(294, block)
                chunks = [
                    parse_data(bytes(call.args[0].bytes()), device, 16)
                    for call in writer.output.send.call_args_list
                ]
                self.assertEqual(b"".join(data for _, data in chunks), block)
                self.assertEqual([address for address, _ in chunks],
                                 [patch_address(294) + offset for offset in range(0, len(block), 128)])
                writer.read.assert_called_once_with(patch_address(294), len(block))
                for address in (
                    bank_address(98), patch_address(295), decode_number(b"\x30\x00\x10\x00"),
                    patch_address(294) + device.patch_size,
                ):
                    with self.assertRaises(ValueError):
                        writer._send(data_set(device, 16, address, b"\x01"))
                with self.assertRaises(ValueError):
                    writer._send(data_set(device, 16, patch_address(294) + device.patch_size - 1, b"\x01\x02"))
                with self.assertRaises(ValueError):
                    writer.write_patch(295, block)
                writer.read.return_value = bytes(len(block))
                with self.assertRaisesRegex(RuntimeError, "did not match"):
                    writer.write_patch(294, block)

    def test_apply_backs_up_and_persists_verified_baseline(self):
        result = self.apply()
        self.assertEqual(self.writes, [294])
        self.assertEqual(result.library.original, self.library.patches)
        self.assertEqual(result.library.changed, 0)
        self.assertEqual(Library.load(result.working_path).original, self.library.patches)
        planned = next(self.folder.glob("*-planned.bosslib"))
        self.assertEqual(Library.load(planned).patches, self.library.patches)
        self.assertEqual(Library.load(planned).original, self.library.original)
        model, presets = read_write_backup(result.backup_path)
        self.assertEqual(model, self.model)
        self.assertEqual(presets, {294: self.library.original[294]})
        with result.backup_path.open() as file:
            record = json.load(file)
        self.assertEqual(record["state"], "complete")
        self.assertEqual(record["presets"][0]["state"], "verified")
        self.library.original = result.library.original
        self.library.undo()
        self.assertEqual(self.library.changed, 1)
        self.assertEqual(self.library.patches[294], presets[294])

    def test_device_conflict_and_backup_failure_never_write(self):
        self.store[294] = b"Changed on pedal" + self.store[294][16:]
        with self.assertRaisesRegex(ApplyError, "before any writes"):
            self.apply()
        self.assertFalse(self.writes)
        self.assertFalse((self.folder / "backups").exists())
        self.store[294] = self.library.original[294]
        with patch("boss_librarian.transfer.atomic_json", side_effect=OSError("Disk full")):
            with self.assertRaises(ApplyError) as caught:
                self.apply()
        self.assertFalse(self.writes)
        self.assertIsNone(caught.exception.backup_path)
        self.assertNotIn("saved in", str(caught.exception))

    def test_cancel_finishes_current_preset_and_keeps_partial_baseline(self):
        self.library.rename(295, "Updated 99B")
        def write_and_cancel(index, data):
            self.write(index, data)
            self.cancel.set()
        self.fake.write_patch.side_effect = write_and_cancel
        with self.assertRaises(ApplyError) as caught:
            self.apply()
        error = caught.exception
        self.assertEqual(self.writes, [294])
        self.assertEqual(error.verified, (294,))
        self.assertIsNone(error.uncertain_slot)
        self.assertEqual(error.library.original[294], self.library.patches[294])
        self.assertEqual(error.library.original[295], self.library.original[295])
        self.assertEqual(error.library.changed, 1)
        self.assertEqual(read_write_backup(error.backup_path)[1],
                         {294: self.library.original[294], 295: self.library.original[295]})

    def test_mid_patch_failure_is_explicit_and_recoverable(self):
        def fail_write(index, data):
            self.store[index] = data[:128] + self.store[index][128:]
            raise TimeoutError("Disconnected")
        self.fake.write_patch.side_effect = fail_write
        with self.assertRaises(ApplyError) as caught:
            self.apply()
        error = caught.exception
        self.assertEqual(error.uncertain_slot, 294)
        self.assertFalse(error.verified)
        self.assertIn("partially written", str(error))
        self.assertEqual(error.library.original, self.library.original)
        self.assertEqual(read_write_backup(error.backup_path)[1][294], self.library.original[294])
        self.assertEqual(Library.load(next(self.folder.glob("*-planned.bosslib"))).patches, self.library.patches)

    def test_save_failure_after_writes_reports_verified_state(self):
        real_save = Library.save
        def fail_final_save(library, path):
            if path.name.endswith("-applied.bosslib"):
                raise OSError("Cannot save verified baseline")
            return real_save(library, path)
        with patch.object(Library, "save", fail_final_save), self.assertRaises(ApplyError) as caught:
            self.apply()
        error = caught.exception
        self.assertEqual(error.verified, (294,))
        self.assertIsNone(error.uncertain_slot)
        self.assertEqual(error.library.changed, 0)
        self.assertIn("finalization failed", str(error))
        self.assertIn("planned local edits are saved", str(error))

    def test_recheck_detects_edits_after_preflight(self):
        reads = 0
        def changing_read(address, size):
            nonlocal reads
            if address == patch_address(294):
                reads += 1
                if reads == 2:
                    return b"Changed on pedal" + self.store[294][16:]
            return self.read(address, size)
        self.fake.read.side_effect = changing_read
        with self.assertRaisesRegex(ApplyError, "during the transfer"):
            self.apply()
        self.assertFalse(self.writes)

    def test_restore_only_original_affected_slots(self):
        original = self.library.original[294]
        result = self.apply()
        current = Library(self.model, self.library.banks, result.library.original, result.library.original)
        self.writes.clear()
        with patch("boss_librarian.transfer.download", return_value=current), patch(
            "boss_librarian.transfer.Writer", return_value=self.fake,
        ):
            restored = restore_backup(result.backup_path, self.folder / "backups", self.folder, Mock(), self.cancel)
        self.assertEqual(self.writes, [294])
        self.assertEqual(self.store[294], original)
        self.assertEqual(restored.library.changed, 0)
        self.assertEqual(read_write_backup(restored.backup_path)[1][294], result.library.patches[294])

    def test_corrupt_backup_and_invalid_parameters_are_rejected(self):
        self.library.patches = tuple(
            b"\x00" * self.device.patch_size if index == 294 else block
            for index, block in enumerate(self.library.patches)
        )
        with self.assertRaisesRegex(ApplyError, "invalid name"):
            self.apply()
        self.assertFalse(self.writes)
        result = self.folder / "invalid.bosswrite"
        result.write_text(json.dumps({
            "format": "boss-write-backup", "version": 1, "device": self.model,
            "presets": [{"slot": True, "original": ""}],
        }), encoding="utf-8")
        with self.assertRaises(ValueError):
            read_write_backup(result)
