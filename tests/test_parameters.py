from pathlib import Path
import tempfile
import unittest

from boss_librarian.library import Library
from boss_librarian.parameters import PARAMETERS, update_patch
from boss_librarian.protocol import DEVICES


def valid_patch(model):
    patch = bytearray([101] * DEVICES[model].patch_size)
    patch[:16] = b"Test preset     "
    patch[16] = 0
    for field in PARAMETERS[model]:
        patch[field.address:field.address + field.width] = field.encode(field.display(field.minimum))
    return bytes(patch)


class ParameterTests(unittest.TestCase):
    def test_algorithm_changes_preserve_other_bytes_and_support_undo_and_save(self):
        for model, device in DEVICES.items():
            with self.subTest(model=model):
                original = valid_patch(model)
                library = Library(model, (bytes(device.bank_size),) * 99, (original,) * 297, (original,) * 297)
                library.edit_parameters(0, {"algorithm": device.modes[-1]})
                expected = original[:16] + bytes((len(device.modes) - 1,)) + original[17:]
                self.assertEqual(library.patches[0], expected)
                self.assertEqual(library.mode(0), device.modes[-1])
                self.assertEqual(library.patches[1:], library.original[1:])
                library.undo()
                self.assertEqual(library.patches, library.original)
                library.redo()
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "algorithm.bosslib"
                    library.save(path)
                    self.assertEqual(Library.load(path).patches[0], expected)
                with self.assertRaises(ValueError):
                    library.edit_parameters(0, {"algorithm": "Not an algorithm"})
                self.assertEqual(library.patches[0], expected)

    def test_algorithm_change_validates_newly_active_values_without_resetting_them(self):
        patch = bytearray(valid_patch("DD-500"))
        field = next(field for field in PARAMETERS["DD-500"] if field.key == "tera_resonance")
        patch[field.address] = 101
        original = bytes(patch)
        with self.assertRaisesRegex(ValueError, "outside the documented range"):
            update_patch("DD-500", original, {"algorithm": "Tera Echo"})
        updated = update_patch("DD-500", original, {"tera_resonance": "50", "algorithm": "Tera Echo"})
        self.assertEqual(updated[16], 1)
        self.assertEqual(updated[field.address], 50)
        with self.assertRaisesRegex(ValueError, "inactive"):
            update_patch("DD-500", updated, {"algorithm": "Standard", "tera_resonance": "40"})

    def test_dd_nibbles_signed_tone_and_preservation(self):
        original = valid_patch("DD-500")
        updated = update_patch("DD-500", original, {
            "time": "10000", "tone": "-25", "feedback": "72", "mod_rate": "Dotted 8th",
        })
        self.assertEqual(updated[0x11:0x15], b"\x02\x07\x01\x00")
        self.assertEqual(updated[0x1D], 25)
        self.assertEqual(updated[0x1C], 72)
        self.assertEqual(updated[0x21], 108)
        touched = {0x11, 0x12, 0x13, 0x14, 0x1D, 0x1C, 0x21}
        for index, byte in enumerate(original):
            if index not in touched:
                self.assertEqual(updated[index], byte)

    def test_rv_scales_offsets_and_multibyte_values(self):
        updated = update_patch("RV-500", valid_patch("RV-500"), {
            "reverb_time": "10.0", "pre_delay": "200", "delay_time": "2000",
            "reverb_low": "-50", "reverb_high": "50", "density": "10", "connection": "Series",
        })
        self.assertEqual(updated[0x11], 99)
        self.assertEqual(updated[0x12:0x14], b"\x0C\x08")
        self.assertEqual(updated[0x1F:0x22], b"\x07\x0C\x0F")
        fields = {field.key: field for field in PARAMETERS["RV-500"]}
        self.assertEqual(fields["reverb_time"].display(fields["reverb_time"].read(updated)), "10")
        self.assertEqual(fields["reverb_low"].read(updated), 0)
        self.assertEqual(fields["reverb_high"].read(updated), 100)
        self.assertEqual(fields["density"].read(updated), 9)

    def test_invalid_edits_are_atomic_and_do_not_change_library(self):
        model = "DD-500"
        original = valid_patch(model)
        library = Library(model, (bytes(6),) * 99, (original,) * 297, (original,) * 297)
        for changes in (
            {"feedback": "50", "time": "10001"}, {"time": "0"}, {"tone": "0.5"},
            {"feedback": "NaN"}, {"feedback": "1e-9999999"}, {"unknown": "1"},
            {"mod_rate": "Invalid"}, {"feedback": "1e9999999"},
        ):
            with self.assertRaises(ValueError):
                library.edit_parameters(0, changes)
            self.assertEqual(library.patches, library.original)
        broken = bytearray(original)
        broken[0x11] = 16
        with self.assertRaises(ValueError):
            update_patch(model, bytes(broken), {"time": "120"})

    def test_parameter_edits_are_one_undo_step_and_persist(self):
        for model in DEVICES:
            original = valid_patch(model)
            size = DEVICES[model].bank_size
            library = Library(model, (bytes(size),) * 99, (original,) * 297, (original,) * 297)
            changes = {"carryover": "On", "direct_level": "80"}
            library.edit_parameters(0, changes)
            updated = library.patches
            library.undo()
            self.assertEqual(library.patches, library.original)
            library.redo()
            self.assertEqual(library.patches, updated)
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "edited.bosslib"
                library.save(path)
                self.assertEqual(Library.load(path).patches, updated)

    def test_algorithm_and_subtype_rules_reject_inactive_edits(self):
        patch = bytearray(valid_patch("DD-500"))
        with self.assertRaises(ValueError):
            update_patch("DD-500", bytes(patch), {"tera_resonance": "50"})
        with self.assertRaises(ValueError):
            update_patch("DD-500", bytes(patch), {"eq_low_gain": "-6"})
        updated = update_patch("DD-500", bytes(patch), {"eq_switch": "Post", "eq_low_gain": "-6"})
        self.assertEqual(updated[0x26], 14)
        patch[16] = 3
        updated = update_patch("DD-500", bytes(patch), {
            "filter_mode": "Touch", "filter_sensitivity": "-20",
        })
        self.assertEqual(updated[2 * 128 + 0x79:2 * 128 + 0x7B], b"\x05\x00")
        with self.assertRaises(ValueError):
            update_patch("DD-500", updated, {"filter_lfo_depth": "25"})
        fields = {field.key: field for field in PARAMETERS["DD-500"]}
        self.assertTrue(fields["filter_sensitivity"].active(updated))
        self.assertFalse(fields["filter_lfo_depth"].active(updated))

        rv = bytearray(valid_patch("RV-500"))
        rv[16] = 10
        with self.assertRaises(ValueError):
            update_patch("RV-500", bytes(rv), {"reverb_low": "0"})
        rv_updated = update_patch("RV-500", bytes(rv), {"srv_low_gain": "-6", "srv_mid_frequency": "2.75"})
        self.assertEqual(rv_updated[0x77], 18)
        self.assertEqual(rv_updated[0x7A:0x7D], b"\x01\x01\x03")

    def test_pattern_steps_preserve_values_when_made_inactive(self):
        patch = bytearray(valid_patch("DD-500"))
        patch[16] = 7
        updated = update_patch("DD-500", bytes(patch), {
            "pattern_type": "Gate", "pattern": "User", "pattern_steps": "24",
            "pattern_step_24_length": "85", "pattern_step_24_level": "70",
        })
        reduced = update_patch("DD-500", updated, {"pattern_steps": "8"})
        self.assertEqual(reduced[3 * 128 + 0x3E:3 * 128 + 0x40], b"\x55\x46")
        with self.assertRaises(ValueError):
            update_patch("DD-500", reduced, {"pattern_step_24_length": "90"})

    def test_last_assign_encodes_targets_and_signed_endpoints_without_overlaps(self):
        dd = update_patch("DD-500", valid_patch("DD-500"), {
            "assign_8_switch": "On", "assign_8_source": "Internal pedal",
            "assign_8_target": "TAP/CTL LED", "assign_8_trigger": "CC#95",
        })
        self.assertEqual(dd[128 + 0x71:128 + 0x73], b"\x0C\x0D")
        self.assertEqual(dd[2 * 128 + 3], 68)
        rv = update_patch("RV-500", valid_patch("RV-500"), {
            "assign_8_switch": "On", "assign_8_source": "Wave pedal",
            "assign_8_target": "Rev Time", "assign_8_min": "0", "assign_8_max": "100",
            "assign_8_wave_rate": "Dotted 8th", "assign_8_wave_form": "Sine",
        })
        self.assertEqual(rv[2 * 128 + 0x52:2 * 128 + 0x58], b"\x00\x00\x00\x00\x06\x04")
        self.assertEqual(rv[2 * 128 + 0x58:2 * 128 + 0x5E], b"\x00\x00\x00\x00\x0C\x08")
        self.assertEqual(rv[2 * 128 + 0x60], 108)
        with self.assertRaises(ValueError):
            update_patch("RV-500", rv, {"assign_8_trigger": "Patch change"})


if __name__ == "__main__":
    unittest.main()
