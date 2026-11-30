from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from boss_librarian.app import App
from boss_librarian.editor import ParameterEditor
from boss_librarian.library import Library
from boss_librarian.parameters import PARAMETERS
from boss_librarian.protocol import DEVICES
from boss_librarian.preview import WritePreview
from boss_librarian.transfer import ApplyError, ApplyResult


class AppTests(unittest.TestCase):
    def test_algorithm_dropdown_updates_controls_and_commits_one_offline_edit(self):
        cases = (
            ("DD-500", 3, "Tera Echo", "filter_lfo_depth", "25", "tera_resonance", "50"),
            ("RV-500", 0, "Early Reflections", "reverb_time", "2", "early_time", "0.7"),
        )
        for model, mode, algorithm, old_key, old_value, new_key, new_value in cases:
            with self.subTest(model=model):
                root, app, library, patches = self.make_app(model)
                source = bytearray(patches[0])
                source[16] = mode
                library.patches = library.original = (bytes(source),) + patches[1:]
                original = library.patches
                with patch("tkinter.simpledialog.Dialog.wait_window"):
                    editor = ParameterEditor(root, library, 0)
                try:
                    self.assertFalse(editor.widgets[old_key].instate(["disabled"]))
                    self.assertTrue(editor.widgets[new_key].instate(["disabled"]))
                    editor.variables[old_key].set(old_value)
                    editor.variables["algorithm"].set(algorithm)
                    self.assertTrue(editor.widgets[old_key].instate(["disabled"]))
                    self.assertFalse(editor.widgets[new_key].instate(["disabled"]))
                    self.assertEqual(library.patches, original)
                    editor.variables[new_key].set(new_value)
                    self.assertTrue(editor.validate())
                    editor.apply()
                    self.assertEqual(editor.result, {"algorithm": algorithm, new_key: new_value})
                    app.tree.selection_set("0")
                    with patch("boss_librarian.app.ParameterEditor", return_value=editor), patch(
                        "mido.open_output",
                    ) as midi_out:
                        app.edit_parameters()
                    self.assertEqual(app.tree.set("0", "mode"), algorithm)
                    self.assertEqual(len(library._undo), 1)
                    old_field = next(field for field in PARAMETERS[model] if field.key == old_key)
                    self.assertEqual(old_field.read(library.patches[0]), old_field.read(original[0]))
                    app.undo()
                    self.assertEqual(library.patches, original)
                    midi_out.assert_not_called()
                finally:
                    editor.cancel()

    def test_real_write_preview_renders_and_cancel_does_not_start_transfer(self):
        root, app, library, patches = self.make_app("RV-500")
        library.rename(2, "Hidden C")
        app.show_c.set(False)
        seen = []
        def cancel_dialog():
            for child in root.winfo_children():
                if isinstance(child, WritePreview):
                    seen.extend(child.tree.item(item, "values") for item in child.tree.get_children())
                    child.cancel()
        root.after(100, cancel_dialog)
        with patch.object(app, "start_write") as start:
            app.apply_to_pedal()
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][:3], ("01C", "Preset 2", "Hidden C"))
        start.assert_not_called()
        self.assertEqual(library.original, patches)

    def test_restore_confirmation_cancellation_preserves_current_library(self):
        root, app, library, patches = self.make_app("RV-500")
        with patch("boss_librarian.app.filedialog.askopenfilename", return_value="backup.bosswrite"), patch(
            "boss_librarian.app.read_write_backup", return_value=("RV-500", {294: patches[294]}),
        ), patch("boss_librarian.app.WritePreview") as preview, patch.object(app, "start_write") as start:
            preview.return_value.result = False
            app.restore_write_backup()
        self.assertEqual(preview.call_args.args[2][0][0], "99A")
        self.assertTrue(preview.call_args.kwargs["restore"])
        start.assert_not_called()
        self.assertIs(app.library, library)

    def test_apply_preview_includes_hidden_changes_and_cancel_never_writes(self):
        root, app, library, patches = self.make_app("RV-500")
        library.rename(2, "Hidden C")
        app.show_c.set(False)
        with patch("boss_librarian.app.WritePreview") as preview, patch.object(app, "start_write") as start:
            preview.return_value.result = False
            app.apply_to_pedal()
        self.assertEqual(preview.call_args.args[2][0][0], "01C")
        self.assertEqual(preview.call_args.args[2][0][2], "Hidden C")
        start.assert_not_called()
        self.assertEqual(library.original, patches)

    def test_apply_keeps_undo_and_baseline_only_changes_are_unsaved(self):
        root, app, library, patches = self.make_app("RV-500")
        library.rename(0, "Updated")
        result = Library(library.device_name, library.banks, library.patches, library.patches)
        app.saved_patches = library.patches
        app.operation = "apply"
        app.events.put(("write-complete", ApplyResult(result, Path("applied.bosslib"), Path("backup.bosswrite"))))
        app.poll()
        self.assertFalse(app.has_unsaved_changes())
        self.assertEqual(library.changed, 0)
        app.undo()
        self.assertEqual(library.patches, patches)
        self.assertEqual(library.changed, 1)
        self.assertTrue(app.has_unsaved_changes())
        app.saved_patches = library.patches
        app.saved_original = patches
        self.assertTrue(app.has_unsaved_changes())

    def test_uncertain_write_blocks_apply_without_losing_local_edits(self):
        root, app, library, patches = self.make_app("RV-500")
        library.rename(0, "Updated")
        error = ApplyError("01A may be partially written", library, (), Path("backup.bosswrite"), 0)
        app.operation = "apply"
        app.events.put(("write-error", error))
        with patch("boss_librarian.app.messagebox.showerror") as dialog:
            app.poll()
        self.assertTrue(app.write_uncertain)
        self.assertEqual(str(app.apply_button["state"]), "disabled")
        self.assertEqual(library.name(0), "Updated")
        self.assertEqual(library.original, patches)
        dialog.assert_called_once()

    def make_app(self, model="DD-500"):
        root = tk.Tk()
        size = DEVICES[model].patch_size
        base = bytearray(size)
        for field in PARAMETERS[model]:
            base[field.address:field.address + field.width] = field.encode(field.display(field.minimum))
        patches = tuple(f"Preset {i}".ljust(16).encode("ascii") + bytes(base[16:]) for i in range(297))
        library = Library(model, (bytes(DEVICES[model].bank_size),) * 99, patches, patches)
        app = App(root)
        app.set_library(library)
        root.update()
        self.addCleanup(self.destroy_root, root)
        return root, app, library, patches

    @staticmethod
    def destroy_root(root):
        for callback in root.tk.call("after", "info"):
            root.after_cancel(callback)
        root.destroy()

    def test_drag_highlights_target_and_swaps_only_two_presets(self):
        root, app, library, patches = self.make_app()
        source = app.tree.bbox("0")
        destination = app.tree.bbox("4")
        x, source_y, target_y = 20, source[1] + 13, destination[1] + 13
        app.tree.event_generate("<ButtonPress-1>", x=x, y=source_y, time=1000)
        app.tree.event_generate("<B1-Motion>", x=x, y=target_y, state=256)
        self.assertIn("drop-target", app.tree.item("4", "tags"))
        self.assertEqual(app.tree.selection(), ("0",))
        app.tree.event_generate("<ButtonRelease-1>", x=x, y=target_y)
        expected = list(patches)
        expected[0], expected[4] = expected[4], expected[0]
        self.assertEqual(library.patches, tuple(expected))
        self.assertEqual(app.tree.selection(), ("4",))
        self.assertIsNone(app.drop_target)
        self.assertNotIn("drop-target", app.tree.item("4", "tags"))
        self.assertIn("changed", app.tree.item("4", "tags"))
        self.assertEqual(library.banks, (bytes(6),) * 99)
        app.undo()
        self.assertEqual(library.patches, patches)

        app.tree.event_generate("<ButtonPress-1>", x=x, y=source_y, time=2000)
        app.tree.event_generate("<B1-Motion>", x=x, y=target_y, state=256)
        self.assertIn("drop-target", app.tree.item("4", "tags"))
        app.tree.event_generate("<B1-Motion>", x=x, y=0, state=256)
        self.assertNotIn("drop-target", app.tree.item("4", "tags"))
        app.tree.event_generate("<ButtonRelease-1>", x=x, y=0)
        self.assertEqual(library.patches, patches)

        for index in range(9):
            expected_tag = "bank-odd" if (index // 3) % 2 else "bank-even"
            self.assertIn(expected_tag, app.tree.item(str(index), "tags"))
        app.search.set("01")
        for index in (0, 1, 2):
            self.assertIn("bank-even", app.tree.item(str(index), "tags"))
        app.search.set("02")
        for index in (3, 4, 5):
            self.assertIn("bank-odd", app.tree.item(str(index), "tags"))

    def test_keyboard_swaps_adjacent_and_arbitrary_slots_with_undo(self):
        root, app, library, patches = self.make_app()
        root.focus_force()
        app.tree.focus_set()
        app.tree.selection_set("2")
        app.tree.focus("2")
        app.tree.event_generate("<Control-Down>")
        expected = list(patches)
        expected[2], expected[3] = expected[3], expected[2]
        self.assertEqual(library.patches, tuple(expected))
        self.assertEqual(app.tree.selection(), ("3",))
        self.assertEqual(app.tree.focus(), "3")
        app.tree.event_generate("<Control-Up>")
        self.assertEqual(library.patches, patches)
        with patch("boss_librarian.app.simpledialog.askstring", return_value=" 99c "):
            app.tree.event_generate("<Control-m>")
        expected = list(patches)
        expected[2], expected[296] = expected[296], expected[2]
        self.assertEqual(library.patches, tuple(expected))
        self.assertEqual(app.tree.selection(), ("296",))
        self.assertTrue(app.tree.bbox("296"))
        app.tree.event_generate("<Control-Down>")
        self.assertEqual(library.patches, tuple(expected))
        app.undo()
        self.assertEqual(library.patches, patches)
        app.tree.selection_set("0")
        app.swap_adjacent(-1)
        self.assertEqual(library.patches, patches)
        with (
            patch("boss_librarian.app.simpledialog.askstring", return_value="00A"),
            patch("boss_librarian.app.messagebox.showerror") as error,
        ):
            app.swap_with()
            error.assert_called_once()
        self.assertEqual(library.patches, patches)
        app.tree.selection_set("0", "1")
        with patch("boss_librarian.app.simpledialog.askstring") as prompt:
            app.swap_with()
            prompt.assert_not_called()
        app.swap_adjacent(1)
        self.assertEqual(library.patches, patches)

    def test_enter_picks_up_then_swaps_with_navigated_slot(self):
        root, app, library, patches = self.make_app()
        root.focus_force()
        app.tree.focus_set()
        app.tree.selection_set("2")
        app.tree.focus("2")
        with patch("mido.open_output") as midi_out:
            app.tree.event_generate("<Return>")
            self.assertEqual(app.swap_source, 2)
            self.assertIn("swap-source", app.tree.item("2", "tags"))
            self.assertEqual(library.patches, patches)
            app.tree.event_generate("<Down>")
            self.assertEqual(app.tree.selection(), ("3",))
            self.assertEqual(app.swap_source, 2)
            self.assertIn("swap-source", app.tree.item("2", "tags"))
            app.tree.event_generate("<Return>")
            expected = list(patches)
            expected[2], expected[3] = expected[3], expected[2]
            self.assertEqual(library.patches, tuple(expected))
            self.assertEqual(app.tree.selection(), ("3",))
            self.assertIsNone(app.swap_source)
            self.assertNotIn("swap-source", app.tree.item("2", "tags"))
            self.assertEqual(library.banks, (bytes(6),) * 99)
            app.undo()
            self.assertEqual(library.patches, patches)
            midi_out.assert_not_called()

    def test_pending_enter_swap_cancels_without_edits(self):
        root, app, library, patches = self.make_app()
        root.focus_force()
        app.tree.focus_set()
        app.tree.selection_set("0")
        app.tree.focus("0")
        app.tree.event_generate("<Return>")
        app.tree.event_generate("<Down>")
        app.tree.event_generate("<Escape>")
        self.assertIsNone(app.swap_source)
        self.assertNotIn("swap-source", app.tree.item("0", "tags"))
        self.assertEqual(library.patches, patches)

        app.tree.event_generate("<Return>")
        app.tree.event_generate("<Return>")
        self.assertIsNone(app.swap_source)
        self.assertEqual(library.patches, patches)
        self.assertEqual(len(library._undo), 0)

        app.tree.event_generate("<Return>")
        app.search.set("01")
        self.assertIsNone(app.swap_source)
        app.tree.selection_set("0", "1")
        app.tree.event_generate("<Return>")
        self.assertIsNone(app.swap_source)
        self.assertEqual(library.patches, patches)

        app.tree.selection_set("0")
        app.tree.event_generate("<Return>")
        app.worker = object()
        app._set_busy(True)
        app.tree.event_generate("<Return>")
        self.assertIsNone(app.swap_source)
        self.assertEqual(library.patches, patches)

    def test_c_slots_are_only_hidden_and_keyboard_swaps_skip_them(self):
        root, app, library, patches = self.make_app()
        root.focus_force()
        app.tree.focus_set()
        app.tree.selection_set("2")
        app.tree.focus("2")
        app.tree.event_generate("<Return>")
        app.show_c.set(False)
        self.assertIsNone(app.swap_source)
        self.assertEqual(len(app.tree.get_children()), 198)
        self.assertFalse(any(int(item) % 3 == 2 for item in app.tree.get_children()))
        self.assertEqual(library.patches, patches)
        self.assertFalse(app.has_unsaved_changes())
        app.tree.selection_set("1")
        app.tree.focus("1")
        app.tree.event_generate("<Control-Down>")
        expected = list(patches)
        expected[1], expected[3] = expected[3], expected[1]
        self.assertEqual(library.patches, tuple(expected))
        self.assertEqual(library.patches[2], patches[2])
        app.undo()
        app.show_c.set(True)
        self.assertEqual(len(app.tree.get_children()), 297)
        self.assertEqual(library.patches, patches)

    def test_ctrl_enter_opens_local_editor_without_picking_up_or_using_midi(self):
        root, app, library, patches = self.make_app()
        root.focus_force()
        app.tree.focus_set()
        app.tree.selection_set("0")
        app.tree.focus("0")
        app.tree.event_generate("<Return>")
        with (
            patch("boss_librarian.app.ParameterEditor") as editor,
            patch("mido.open_input") as midi_in,
            patch("mido.open_output") as midi_out,
        ):
            editor.return_value.result = {"feedback": "70"}
            app.tree.event_generate("<Control-Return>")
            editor.assert_called_once_with(root, library, 0)
            self.assertIsNone(app.swap_source)
            self.assertEqual(library.patches[0][0x1C], 70)
            self.assertEqual(app.tree.selection(), ("0",))
            self.assertTrue(app.has_unsaved_changes())
            app.undo()
            self.assertEqual(library.patches, patches)
            editor.return_value.result = None
            app.tree.event_generate("<Control-Return>")
            self.assertEqual(library.patches, patches)
            midi_in.assert_not_called()
            midi_out.assert_not_called()

    def test_parameter_dialog_displays_and_validates_without_mutating_library(self):
        root, app, library, patches = self.make_app()
        with patch("tkinter.simpledialog.Dialog.wait_window"):
            editor = ParameterEditor(root, library, 0)
        try:
            self.assertEqual(editor.variables["time"].get(), "1")
            editor.variables["time"].set("812")
            editor.variables["feedback"].set("85")
            self.assertTrue(editor.validate())
            editor.apply()
            self.assertEqual(editor.result, {"time": "812", "feedback": "85"})
            self.assertEqual(library.patches, patches)
            editor.variables["feedback"].set("101")
            with patch("boss_librarian.editor.messagebox.showerror") as error:
                self.assertFalse(editor.validate())
                error.assert_called_once()
            self.assertEqual(library.patches, patches)
        finally:
            editor.cancel()

    def test_advanced_editor_greys_inactive_controls_and_preserves_them(self):
        root, app, library, patches = self.make_app()
        source_patch = bytearray(patches[0])
        source_patch[16] = 3
        library.patches = (bytes(source_patch),) + patches[1:]
        with patch("tkinter.simpledialog.Dialog.wait_window"):
            editor = ParameterEditor(root, library, 0)
        try:
            self.assertTrue(editor.widgets["tera_resonance"].instate(["disabled"]))
            self.assertTrue(editor.labels["tera_resonance"].instate(["disabled"]))
            self.assertFalse(editor.widgets["filter_lfo_depth"].instate(["disabled"]))
            self.assertTrue(editor.widgets["filter_sensitivity"].instate(["disabled"]))
            editor.variables["filter_lfo_depth"].set("25")
            editor.variables["filter_mode"].set("Touch")
            self.assertTrue(editor.widgets["filter_lfo_depth"].instate(["disabled"]))
            self.assertFalse(editor.widgets["filter_sensitivity"].instate(["disabled"]))
            editor.variables["filter_sensitivity"].set("-20")
            self.assertTrue(editor.validate())
            self.assertNotIn("filter_lfo_depth", editor.changes)
            editor.apply()
            library.edit_parameters(0, editor.result)
            self.assertEqual(library.patches[0][2 * 128 + 0x0E], source_patch[2 * 128 + 0x0E])
            self.assertEqual(library.patches[0][2 * 128 + 0x79:2 * 128 + 0x7B], b"\x05\x00")
            editor.navigation.selection_set("Pattern delays")
            editor.show_group()
            root.update_idletasks()
            self.assertTrue(editor.frames["Pattern delays"].winfo_ismapped())
            editor.canvas.yview_moveto(1)
            self.assertGreater(editor.canvas.yview()[0], 0)
        finally:
            editor.cancel()

    def test_assign_editor_updates_source_specific_enablement(self):
        root, app, library, patches = self.make_app()
        with patch("tkinter.simpledialog.Dialog.wait_window"):
            editor = ParameterEditor(root, library, 0)
        try:
            self.assertTrue(editor.widgets["assign_1_target"].instate(["disabled"]))
            editor.variables["assign_1_switch"].set("On")
            self.assertFalse(editor.widgets["assign_1_target"].instate(["disabled"]))
            editor.variables["assign_1_source"].set("Wave pedal")
            self.assertFalse(editor.widgets["assign_1_wave_rate"].instate(["disabled"]))
            self.assertTrue(editor.widgets["assign_1_trigger"].instate(["disabled"]))
            editor.variables["assign_1_wave_rate"].set("Dotted 8th")
            editor.variables["assign_1_source"].set("Internal pedal")
            self.assertTrue(editor.widgets["assign_1_wave_rate"].instate(["disabled"]))
            self.assertFalse(editor.widgets["assign_1_trigger"].instate(["disabled"]))
            self.assertTrue(editor.validate())
            self.assertNotIn("assign_1_wave_rate", editor.changes)
            self.assertEqual(library.patches, patches)
        finally:
            editor.cancel()

    def check_tap_quick_edit(self, model, address, tap_value):
        root, app, library, patches = self.make_app(model)
        root.focus_force()
        app.tree.focus_set()
        app.tree.selection_set("0")
        app.tree.focus("0")
        self.assertEqual(app.tree.set("0", "tap"), "Off")
        with patch("mido.open_output") as midi_out:
            app.tree.event_generate("<F3>")
            self.assertIsNotNone(app.tap_editor)
            app.tap_editor.set("Tap")
            app.tap_editor.event_generate("<<ComboboxSelected>>")
            self.assertIsNone(app.tap_editor)
            expected = bytearray(patches[0])
            expected[address] = tap_value
            self.assertEqual(library.patches, (bytes(expected),) + patches[1:])
            self.assertEqual(app.tree.set("0", "tap"), "Tap")
            self.assertTrue(app.has_unsaved_changes())
            app.undo()
            self.assertEqual(library.patches, patches)
            self.assertEqual(app.tree.set("0", "tap"), "Off")
            app.redo()
            self.assertEqual(app.tree.set("0", "tap"), "Tap")
            app.tree.event_generate("<F3>")
            app.tap_editor.set("Hold")
            app.tap_editor.event_generate("<Escape>")
            self.assertIsNone(app.tap_editor)
            self.assertEqual(library.patches[0], bytes(expected))
            midi_out.assert_not_called()

    def test_dd_tap_quick_edit_uses_dd_enum_and_undo(self):
        self.check_tap_quick_edit("DD-500", 0x38, 1)

    def test_rv_tap_quick_edit_uses_rv_enum_and_undo(self):
        self.check_tap_quick_edit("RV-500", 128 + 0x11, 4)

    def test_tap_cell_double_click_and_refresh_cancel_stale_editor(self):
        root, app, library, patches = self.make_app()
        root.focus_force()
        app.tree.focus_set()
        box = app.tree.bbox("0", "tap")
        x, y = box[0] + 20, box[1] + 13
        with patch.object(app, "rename") as rename:
            app.tree.event_generate("<ButtonPress-1>", x=x, y=y, time=1000)
            app.tree.event_generate("<ButtonRelease-1>", x=x, y=y, time=1001)
            app.tree.event_generate("<ButtonPress-1>", x=x, y=y, time=1100)
            app.tree.event_generate("<ButtonRelease-1>", x=x, y=y, time=1101)
            self.assertIsNotNone(app.tap_editor)
            rename.assert_not_called()
        app.tap_editor.set("Hold")
        app.search.set("Preset 1")
        self.assertIsNone(app.tap_editor)
        self.assertEqual(library.patches, patches)
        app.search.set("")
        app.tree.selection_set("0")
        app.edit_tap_function()
        app.scroll_table("moveto", 0.5)
        self.assertIsNone(app.tap_editor)
        self.assertEqual(library.patches, patches)
        app.worker = object()
        app.edit_tap_function(0)
        self.assertIsNone(app.tap_editor)

    def test_offline_workflow_search_undo_and_save_without_midi(self):
        root = tk.Tk()
        root.withdraw()
        try:
            size = DEVICES["DD-500"].patch_size
            patches = tuple(
                f"Preset {i}".ljust(16).encode("ascii") + bytes(size - 16)
                for i in range(297)
            )
            library = Library("DD-500", (bytes(6),) * 99, patches, patches)
            app = App(root)
            with patch("mido.open_input") as midi_in, patch("mido.open_output") as midi_out:
                app.set_library(library)
                self.assertEqual(len(app.tree.get_children()), 297)
                app.tree.selection_set("0", "4")
                app.copy()
                app.tree.selection_set("10")
                with patch("boss_librarian.app.messagebox.askyesno", return_value=True):
                    app.paste()
                self.assertEqual(library.patches[10:12], (patches[0], patches[4]))
                app.tree.selection_set("10")
                with patch("boss_librarian.app.simpledialog.askstring", return_value="Favorite"):
                    app.rename()
                app.search.set("favorite")
                self.assertEqual(app.tree.get_children(), ("10",))
                app.search.set("")
                app.undo()
                self.assertEqual(library.name(10), "Preset 0")
                app.redo()
                self.assertEqual(library.name(10), "Favorite")
                self.assertTrue(app.has_unsaved_changes())
                with tempfile.TemporaryDirectory() as folder:
                    path = Path(folder) / "working.bosslib"
                    with patch("boss_librarian.app.filedialog.asksaveasfilename", return_value=str(path)):
                        self.assertTrue(app.save_library())
                    self.assertFalse(app.has_unsaved_changes())
                    self.assertEqual(Library.load(path).patches, library.patches)
                midi_in.assert_not_called()
                midi_out.assert_not_called()
        finally:
            self.destroy_root(root)


if __name__ == "__main__":
    unittest.main()
