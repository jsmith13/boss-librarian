# Boss Librarian

A responsive, offline-first Windows librarian for the BOSS DD-500 and RV-500.
Read the pedal once, organize and edit the cached presets instantly, then send
changes back explicitly with **Apply changes**.

## Setup

Requires Python 3.11 or newer with Tkinter, and a USB MIDI connection to the pedal.
DD-500 firmware version 2 is required. Connect one pedal at a time and close the
BOSS editor before transferring data.

From the project folder in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m boss_librarian
```

You can also double-click `Start Boss Librarian.cmd`. The launcher prefers the
project's `.venv`, then `%USERPROFILE%\miniconda3`, then Python on PATH. This avoids
using a different Python installation without the required MIDI dependencies.
To open a saved library:

```powershell
& '.\Start Boss Librarian.cmd' --library '.\my-library.bosslib'
```

## Workflow

1. Select the connected model and choose **Read pedal**. An original snapshot is
   saved in `backups`.
2. Rearrange, copy, rename, or edit presets without MIDI transfers. Save working
   libraries as `.bosslib` files.
3. Choose **Apply changes**, review the affected slots, and confirm the transfer.
   The app checks for pedal-side changes, backs up the affected presets and planned
   library, then writes and reads back each changed preset.

Apply stops rather than overwriting a preset or bank setting changed since the
snapshot. Save your edits before reading the pedal again. Cancellation finishes
and verifies the current preset before stopping; transfer errors report any
verified writes and potentially incomplete preset.

**Restore write backup** restores the original presets recorded in a `.bosswrite`
file, backing up their current contents before any restoration writes. Backups
and transfer records remain in `backups`; planned and applied working libraries
are saved in the project folder.

Do not operate, disconnect, or power off the pedal during a transfer. Reselect a
preset on the pedal after applying changes to hear it.

## Controls

| Action | Control |
| --- | --- |
| Swap two presets | Drag onto the destination slot |
| Keyboard swap | Enter to pick up, navigate, Enter to swap; Escape to cancel |
| Swap with adjacent visible slot | Ctrl+Up / Ctrl+Down |
| Swap with a specified slot | Ctrl+M |
| Copy / paste | Ctrl+C / Ctrl+V |
| Rename | F2 |
| Edit parameters | Ctrl+Enter |
| Edit TAP/CTL function | F3 or double-click its table cell |
| Undo / redo | Ctrl+Z / Ctrl+Y |
| Save library | Ctrl+S |

**Show C slots** changes visibility only. Copy/paste still fills consecutive
physical slots, including hidden C slots; swaps exchange exactly two presets.
Bank settings remain in their existing banks.

The parameter editor includes algorithm selection, sound settings, CONTROL,
expression, and ASSIGN 1-8. Changing the algorithm immediately updates which
controls are enabled and keeps stored parameter values. Inapplicable controls
are disabled and their stored values are preserved. CONTROL/ASSIGN endpoints use native
target units, and pedal system preferences can override stored control settings.
Bank/system settings and the temporary editing buffer are not written.
Presets cannot be copied between the two models.

## Validation and development

Both pedals have passed a controlled name-only write and exact restoration on
99A, with power-cycle persistence checks and complete comparisons of all 297
stored presets and 99 bank settings. This does not constitute exhaustive
hardware testing of every parameter or bulk-transfer scenario.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m compileall -q boss_librarian tests
```

The UI tests require a graphical desktop. Tests use simulated MIDI transports
and do not write to connected pedals.

Pedal libraries (`*.bosslib`), write backups (`*.bosswrite`), and the `backups`
folder are ignored by Git. Keep these local data files backed up separately.

The protocol implementations follow the published BOSS MIDI maps:

- [DD-500 version 2 MIDI implementation](https://static.roland.com/assets/media/pdf/DD-500_Ver-200_MIDI_Imple.pdf)
- [RV-500 MIDI implementation](https://static.roland.com/assets/media/pdf/RV-500_MIDI_Imple_eng01_W.pdf)
