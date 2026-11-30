"""Patch fields and applicability from BOSS MIDI maps and parameter guides."""

from dataclasses import dataclass
from decimal import Decimal, DecimalException

from .protocol import DEVICES


NOTES = (
    "16th", "8th triplet", "Dotted 16th", "8th", "Quarter triplet",
    "Dotted 8th", "Quarter", "Half triplet", "Dotted quarter", "Half",
    "Whole triplet", "Dotted half", "Whole",
)


@dataclass(frozen=True)
class Parameter:
    key: str
    label: str
    group: str
    address: int
    maximum: int
    minimum: int = 0
    width: int = 1
    offset: int = 0
    scale: int = 1
    unit: str = ""
    choices: tuple[str, ...] = ()
    modes: tuple[int, ...] = ()
    when: tuple[tuple[int, tuple[int, ...]], ...] = ()
    always_modes: tuple[int, ...] = ()
    alternatives: tuple[tuple[tuple[int, tuple[int, ...]], ...], ...] = ()

    def active(self, patch: bytes) -> bool:
        return (
            patch[16] in self.always_modes
            or (
                (not self.modes or patch[16] in self.modes)
                and all(patch[address] in values for address, values in self.when)
                and (
                    not self.alternatives
                    or any(all(patch[address] in values for address, values in rule)
                           for rule in self.alternatives)
                )
            )
        )

    def read(self, patch: bytes, validate: bool = True) -> int:
        data = patch[self.address:self.address + self.width]
        if len(data) != self.width:
            raise ValueError(f"{self.label}: incomplete parameter data.")
        if self.width == 1:
            value = data[0]
        else:
            # Multi-byte sound parameters are packed as nibbles, not MIDI addresses.
            if any(byte > 15 for byte in data):
                raise ValueError(f"{self.label}: invalid nibble encoding.")
            value = 0
            for byte in data:
                value = value * 16 + byte
        if validate and not self.minimum <= value <= self.maximum:
            raise ValueError(f"{self.label}: stored value {value} is outside the documented range.")
        return value

    def display(self, value: int) -> str:
        if self.choices:
            return self.choices[value] if 0 <= value < len(self.choices) else f"Unknown ({value})"
        return format(Decimal(value - self.offset) / self.scale, "f")

    def encode(self, text: str) -> bytes:
        if self.choices:
            try:
                value = self.choices.index(text)
            except ValueError as error:
                raise ValueError(f"{self.label}: select a listed value.") from error
        else:
            try:
                display = Decimal(text)
                if not display.is_finite() or display != display.quantize(Decimal(1) / self.scale):
                    raise ValueError(f"{self.label}: enter a value in steps of {Decimal(1) / self.scale}.")
                number = display * self.scale + self.offset
            except DecimalException as error:
                raise ValueError(f"{self.label}: enter a number.") from error
            if not self.minimum <= number <= self.maximum:
                raise ValueError(
                    f"{self.label}: use {self.display(self.minimum)} through {self.display(self.maximum)}."
                )
            value = int(number)
        if not self.minimum <= value <= self.maximum:
            raise ValueError(f"{self.label}: value is outside the documented range.")
        if self.width == 1:
            return bytes((value,))
        return bytes((value >> (4 * shift)) & 15 for shift in reversed(range(self.width)))


PARAMETERS = {
    "DD-500": (
        Parameter("algorithm", "Algorithm", "Delay", 0x10, len(DEVICES["DD-500"].modes) - 1,
                  choices=DEVICES["DD-500"].modes),
        Parameter("time", "Delay time", "Delay", 0x11, 10000, minimum=1, width=4, unit="ms"),
        Parameter("note", "Note division", "Delay", 0x1B, 12, choices=NOTES),
        Parameter("feedback", "Feedback", "Delay", 0x1C, 100),
        Parameter("tone", "Tone", "Delay", 0x1D, 100, offset=50),
        Parameter("effect_level", "Effect level", "Mix / modulation", 0x1E, 120),
        Parameter("direct_level", "Direct level", "Mix / modulation", 0x1F, 100),
        Parameter("mod_depth", "Modulation depth", "Mix / modulation", 0x20, 100),
        Parameter(
            "mod_rate", "Modulation rate", "Mix / modulation", 0x21, 113,
            choices=tuple(str(i) for i in range(101)) + (
                "Whole", "Dotted half", "Whole triplet", "Half", "Dotted quarter",
                "Half triplet", "Quarter", "Dotted 8th", "Quarter triplet",
                "8th", "Dotted 16th", "8th triplet", "16th",
            ),
        ),
        Parameter("carryover", "Carryover", "Mix / modulation", 0x22, 1, choices=("Off", "On")),
    ),
    "RV-500": (
        Parameter("algorithm", "Algorithm", "Reverb", 0x10, len(DEVICES["RV-500"].modes) - 1,
                  choices=DEVICES["RV-500"].modes),
        Parameter("reverb_time", "Reverb time", "Reverb", 0x11, 99, offset=-1, scale=10, unit="s",
                  modes=(0, 1, 2, 3, 4, 5, 8, 10, 11)),
        Parameter("pre_delay", "Pre-delay", "Reverb", 0x12, 200, width=2, unit="ms",
                  modes=(0, 1, 2, 3, 4, 5, 6, 7, 8, 10, 11)),
        Parameter("reverb_level", "Effect level", "Reverb", 0x14, 100,
                  modes=tuple(range(11))),
        Parameter("reverb_low", "Low tone", "Reverb", 0x15, 100, offset=50,
                  modes=tuple(range(9))),
        Parameter("reverb_high", "High tone", "Reverb", 0x16, 100, offset=50,
                  modes=tuple(range(9))),
        Parameter("density", "Density", "Reverb", 0x1B, 9, offset=-1,
                  modes=tuple(range(8))),
        Parameter("reverb_mod_depth", "Modulation depth", "Reverb", 0x1C, 100),
        Parameter("reverb_mod_rate", "Modulation rate", "Reverb", 0x1D, 100),
        Parameter(
            "connection", "Delay connection", "Delay", 0x1E, 2,
            choices=("Off", "Series", "Parallel"),
        ),
        Parameter("delay_time", "Delay time", "Delay", 0x1F, 1999, width=3, offset=-1, unit="ms",
                  when=((0x1E, (1, 2)),)),
        Parameter("delay_note", "Note division", "Delay", 0x28, 12, choices=NOTES,
                  when=((0x1E, (1, 2)),), always_modes=(11,)),
        Parameter("delay_feedback", "Feedback / echo intensity", "Delay", 0x29, 100,
                  when=((0x1E, (1, 2)),), always_modes=(11,)),
        Parameter("delay_level", "Effect level", "Delay", 0x2A, 120,
                  when=((0x1E, (1, 2)),)),
        Parameter("delay_low", "Low tone / echo bass", "Delay", 0x2B, 100, offset=50,
                  when=((0x1E, (1, 2)),), always_modes=(11,)),
        Parameter("delay_high", "High tone / echo treble", "Delay", 0x2C, 100, offset=50,
                  when=((0x1E, (1, 2)),), always_modes=(11,)),
        Parameter("delay_mod_depth", "Modulation depth", "Delay", 0x2D, 100,
                  when=((0x1E, (1, 2)),)),
        Parameter("delay_mod_rate", "Modulation rate", "Delay", 0x2E, 100,
                  when=((0x1E, (1, 2)),)),
        Parameter("carryover", "Carryover", "Output", 0x31, 1, choices=("Off", "On")),
        Parameter("direct_level", "Direct level", "Output", 0x32, 100),
    ),
}


def _labels(text: str) -> tuple[str, ...]:
    return tuple(value.strip() for value in text.split(","))


def _address(high: int, low: int) -> int:
    return high * 128 + low


ON_OFF = ("Off", "On")
PEDAL_MODES = ("Momentary", "Toggle")
RATES = next(field.choices for field in PARAMETERS["DD-500"] if field.key == "mod_rate")
FREQUENCIES = _labels(
    "20 Hz,25 Hz,31.5 Hz,40 Hz,50 Hz,63 Hz,80 Hz,100 Hz,125 Hz,160 Hz,200 Hz,"
    "250 Hz,315 Hz,400 Hz,500 Hz,630 Hz,800 Hz,1 kHz,1.25 kHz,1.6 kHz,2 kHz,"
    "2.5 kHz,3.15 kHz,4 kHz,5 kHz,6.3 kHz,8 kHz,10 kHz"
)
LOW_CUTS = ("Flat",) + FREQUENCIES[:17]
HIGH_CUTS = FREQUENCIES[15:] + ("12.5 kHz", "16 kHz", "Flat")
HEADS = _labels("1,2,3,1+2,1+3,2+3,1+2+3")
CC_SOURCES = tuple(f"CC#{number}" for number in (*range(1, 32), *range(64, 96)))
SOURCES = ("TAP/CTL", "EXP pedal", "CTL1 pedal", "CTL2 pedal",
           "Internal pedal", "Wave pedal", "Input") + CC_SOURCES
TRIGGERS = ("Patch change", "EXP low", "EXP middle", "EXP high",
            "CTL1 pedal", "CTL2 pedal") + CC_SOURCES


def _dd_advanced() -> tuple[Parameter, ...]:
    eq_active = (
        ((16, tuple(mode for mode in range(12) if mode != 1)), (0x23, (1, 2, 3))),
        ((16, (1,)), (_address(3, 0x4A), (1, 2))),
    )
    fields = [
        Parameter("bpm", "Tempo", "Delay", 0x15, 2400000, minimum=15, width=6, scale=10, unit="BPM"),
        Parameter("eq_switch", "EQ position", "EQ", 0x23, 3,
                  choices=("Off", "Pre", "Feedback loop", "Post"),
                  modes=tuple(mode for mode in range(12) if mode != 1)),
        Parameter("eq_level", "Total level", "EQ", 0x24, 40, offset=20, unit="dB", alternatives=eq_active),
        Parameter("eq_low_cut", "Low cut", "EQ", 0x25, 17, choices=LOW_CUTS, alternatives=eq_active),
        Parameter("eq_low_gain", "Low gain", "EQ", 0x26, 40, offset=20, unit="dB", alternatives=eq_active),
        Parameter("eq_low_mid_gain", "Low-mid gain", "EQ", 0x27, 40, offset=20, unit="dB", alternatives=eq_active),
        Parameter("eq_low_mid_frequency", "Low-mid frequency", "EQ", 0x28, 27,
                  choices=FREQUENCIES, alternatives=eq_active),
        Parameter("eq_low_mid_q", "Low-mid Q", "EQ", 0x29, 5,
                  choices=("0.5", "1", "2", "4", "8", "16"), alternatives=eq_active),
        Parameter("eq_high_mid_gain", "High-mid gain", "EQ", 0x2A, 40, offset=20, unit="dB", alternatives=eq_active),
        Parameter("eq_high_mid_frequency", "High-mid frequency", "EQ", 0x2B, 27,
                  choices=FREQUENCIES, alternatives=eq_active),
        Parameter("eq_high_mid_q", "High-mid Q", "EQ", 0x2C, 5,
                  choices=("0.5", "1", "2", "4", "8", "16"), alternatives=eq_active),
        Parameter("eq_high_gain", "High gain", "EQ", 0x2D, 40, offset=20, unit="dB", alternatives=eq_active),
        Parameter("eq_high_cut", "High cut", "EQ", 0x2E, 15, choices=HIGH_CUTS, alternatives=eq_active),
        Parameter("low_damp", "Low damping", "Damping / ducking", 0x2F, 20, offset=20, unit="dB"),
        Parameter("low_damp_frequency", "Low damping frequency", "Damping / ducking", 0x30, 16,
                  choices=FREQUENCIES[:17]),
        Parameter("high_damp", "High damping", "Damping / ducking", 0x31, 20, offset=20, unit="dB"),
        Parameter("high_damp_frequency", "High damping frequency", "Damping / ducking", 0x32, 14,
                  choices=HIGH_CUTS[:-1]),
        Parameter("duck_sensitivity", "Ducking sensitivity", "Damping / ducking", 0x33, 100),
        Parameter("duck_pre", "Ducking pre-depth", "Damping / ducking", 0x34, 100),
        Parameter("duck_post", "Ducking post-depth", "Damping / ducking", 0x35, 100),
        Parameter("effect_pan", "Effect pan (L / R)", "Mix / modulation", 0x36, 100, offset=50),
        Parameter("direct_pan", "Direct pan (L / R)", "Mix / modulation", 0x37, 100, offset=50),
        Parameter("input_level", "Input level", "Mix / modulation", _address(2, 8), 100),
        Parameter("tera_resonance", "Resonance", "Tera Echo", _address(2, 9), 100, modes=(1,)),
        Parameter("tera_eq", "EQ position", "Tera Echo", _address(3, 0x4A), 2,
                  choices=("Off", "Pre", "Post"), modes=(1,)),
        Parameter("slow_sensitivity", "Sensitivity", "Slow Attack", _address(2, 0x0A), 100, modes=(2,)),
        Parameter("slow_rise", "Rise time", "Slow Attack", _address(2, 0x0B), 100, modes=(2,)),
        Parameter("slow_target", "Target", "Slow Attack", _address(2, 0x75), 1,
                  choices=("Effect", "All"), modes=(2,)),
        Parameter("slow_curve", "Curve", "Slow Attack", _address(2, 0x76), 100, offset=50, modes=(2,)),
        Parameter("filter_mode", "Modulation type", "Filter", _address(2, 0x77), 1,
                  choices=("Auto", "Touch"), modes=(3,)),
        Parameter("filter_lfo_type", "LFO shape", "Filter", _address(2, 0x0C), 2,
                  choices=("Triangle", "Sine", "Square"), modes=(3,),
                  when=((_address(2, 0x77), (0,)),)),
        Parameter("filter_lfo_rate", "LFO rate", "Filter", _address(2, 0x0D), 113,
                  choices=RATES, modes=(3,), when=((_address(2, 0x77), (0,)),)),
        Parameter("filter_lfo_depth", "LFO depth", "Filter", _address(2, 0x0E), 100,
                  modes=(3,), when=((_address(2, 0x77), (0,)),)),
        Parameter("filter_type", "Filter type", "Filter", _address(2, 0x0F), 2,
                  choices=("Low-pass", "Band-pass", "High-pass"), modes=(3,)),
        # The MIDI map caps the index at 19 although its label list also includes 10 kHz.
        Parameter("filter_cutoff", "Cutoff (MIDI map max: 8 kHz)", "Filter", _address(2, 0x10), 19,
                  choices=FREQUENCIES[7:27], modes=(3,)),
        Parameter("filter_resonance", "Resonance", "Filter", _address(2, 0x11), 100, modes=(3,)),
        Parameter("filter_position", "Position", "Filter", _address(2, 0x12), 1,
                  choices=("Pre", "Post"), modes=(3,)),
        Parameter("filter_polarity", "Touch polarity", "Filter", _address(2, 0x78), 1,
                  choices=("Down", "Up"), modes=(3,), when=((_address(2, 0x77), (1,)),)),
        Parameter("filter_sensitivity", "Touch sensitivity", "Filter", _address(2, 0x79), 200,
                  width=2, offset=100, modes=(3,), when=((_address(2, 0x77), (1,)),)),
        Parameter("filter_peak", "Touch peak", "Filter", _address(2, 0x7B), 100,
                  modes=(3,), when=((_address(2, 0x77), (1,)),)),
        Parameter("filter_frequency", "Touch frequency", "Filter", _address(2, 0x7C), 100,
                  modes=(3,), when=((_address(2, 0x77), (1,)),)),
        Parameter("filter_decay", "Touch decay", "Filter", _address(2, 0x7D), 100,
                  modes=(3,), when=((_address(2, 0x77), (1,)),)),
        Parameter("shimmer_type", "Shimmer type", "Shimmer", _address(2, 0x7F), 1,
                  choices=("Pitch", "Overtone"), modes=(4,)),
        Parameter("pitch", "Pitch shift", "Shimmer", _address(2, 0x13), 48, offset=24,
                  unit="semitones", modes=(4,), when=((_address(2, 0x7F), (0,)),)),
        Parameter("pitch_fine", "Pitch fine", "Shimmer", _address(2, 0x14), 100, offset=50,
                  modes=(4,), when=((_address(2, 0x7F), (0,)),)),
        Parameter("pitch_balance", "Pitch / direct balance", "Shimmer", _address(2, 0x15), 100,
                  modes=(4,), when=((_address(2, 0x7F), (0,)),)),
        Parameter("direct_feedback", "Direct feedback", "Shimmer", _address(2, 0x16), 100,
                  unit="%", modes=(4,), when=((_address(2, 0x7F), (0,)),)),
        Parameter("pitch_rise", "Pitch rise time", "Shimmer", _address(2, 0x7E), 10,
                  modes=(4,), when=((_address(2, 0x7F), (0,)),)),
        Parameter("pitch_mode", "Pitch-shifter mode", "Shimmer", _address(3, 3), 1,
                  choices=("Mono", "Stereo"), modes=(4,), when=((_address(2, 0x7F), (0,)),)),
        Parameter("pitch_feedback", "Pitch feedback", "Shimmer", _address(3, 4), 100,
                  modes=(4,), when=((_address(2, 0x7F), (0,)),)),
        Parameter("pitch2_feedback", "Pitch 2 feedback", "Shimmer", _address(3, 5), 100,
                  modes=(4,), when=((_address(2, 0x7F), (0,)), (_address(3, 3), (1,)))),
        Parameter("pitch2", "Pitch 2 shift", "Shimmer", _address(3, 6), 48, offset=24,
                  unit="semitones", modes=(4,),
                  when=((_address(2, 0x7F), (0,)), (_address(3, 3), (1,)))),
        Parameter("pitch2_fine", "Pitch 2 fine", "Shimmer", _address(3, 7), 100, offset=50,
                  modes=(4,), when=((_address(2, 0x7F), (0,)), (_address(3, 3), (1,)))),
        Parameter("pitch_character", "Pitch-shifter character", "Shimmer", _address(3, 8), 1,
                  offset=-1, modes=(4,), when=((_address(2, 0x7F), (0,)),)),
        Parameter("sfx_bit_depth", "Lo-fi bit depth", "SFX", _address(2, 0x17), 15,
                  choices=("Off",) + tuple(str(i) for i in reversed(range(1, 16))), modes=(5,)),
        Parameter("sfx_sample_rate", "Lo-fi sample rate", "SFX", _address(2, 0x18), 31,
                  choices=("Off",) + tuple(f"1/{i}" for i in range(2, 33)), modes=(5,)),
        Parameter("sfx_balance", "Lo-fi balance", "SFX", _address(2, 0x19), 100, modes=(5,)),
        Parameter("sfx_type", "Modulation type", "SFX", _address(3, 9), 1,
                  choices=("Tremolo", "Phaser"), modes=(5,)),
        Parameter("tremolo_wave", "Tremolo waveform", "SFX", _address(2, 0x1A), 100,
                  modes=(5,), when=((_address(3, 9), (0,)),)),
        Parameter("tremolo_rate", "Tremolo rate", "SFX", _address(2, 0x1B), 113,
                  choices=RATES, modes=(5,), when=((_address(3, 9), (0,)),)),
        Parameter("tremolo_depth", "Tremolo depth", "SFX", _address(2, 0x1C), 100,
                  modes=(5,), when=((_address(3, 9), (0,)),)),
        Parameter("sfx_position", "Modulation position", "SFX", _address(2, 0x1D), 1,
                  choices=("Pre", "Post"), modes=(5,)),
        Parameter("phaser_rate", "Phaser rate", "SFX", _address(3, 0x0A), 113,
                  choices=RATES, modes=(5,), when=((_address(3, 9), (1,)),)),
        Parameter("phaser_depth", "Phaser depth", "SFX", _address(3, 0x0B), 100,
                  modes=(5,), when=((_address(3, 9), (1,)),)),
        Parameter("phaser_resonance", "Phaser resonance", "SFX", _address(3, 0x0C), 100,
                  modes=(5,), when=((_address(3, 9), (1,)),)),
        Parameter("phaser_manual", "Phaser manual", "SFX", _address(3, 0x0D), 100,
                  modes=(5,), when=((_address(3, 9), (1,)),)),
        Parameter("pattern_type", "Pattern type", "Pattern", _address(3, 0x0E), 1,
                  choices=("Delay", "Gate"), modes=(7,)),
        Parameter("pattern", "Pattern", "Pattern", _address(2, 0x1E), 10,
                  choices=tuple(f"PAT{i}" for i in range(1, 11)) + ("User",), modes=(7,)),
        Parameter("pattern_note", "Pattern note", "Pattern", _address(2, 0x5F), 12,
                  choices=NOTES, modes=(7,)),
        Parameter("pattern_steps", "Gate step count", "Pattern", _address(3, 0x0F), 3,
                  choices=("8", "12", "16", "24"), modes=(7,),
                  when=((_address(3, 0x0E), (1,)), (_address(2, 0x1E), (10,)))),
        Parameter("dual_mode", "Connection", "Dual", _address(2, 0x60), 4,
                  choices=("Series", "Parallel", "A/B", "A/B series", "A/B parallel"), modes=(8,)),
        Parameter("dual_d1_type", "Delay 1 type", "Dual", _address(2, 0x61), 2,
                  choices=("Standard", "Analog", "Tape"), modes=(8,)),
        Parameter("dual_d1_level", "Delay 1 level", "Dual", _address(2, 0x62), 100, modes=(8,)),
        Parameter("dual_link", "Link delay 2", "Dual", _address(2, 0x63), 1, choices=ON_OFF, modes=(8,)),
        Parameter("dual_time", "Delay 2 time", "Dual", _address(2, 0x64), 5000,
                  minimum=1, width=4, unit="ms", modes=(8,), when=((_address(2, 0x63), (0,)),)),
        Parameter("dual_time_link", "Linked delay 2 time", "Dual", _address(2, 0x68), 100,
                  minimum=1, unit="%", modes=(8,), when=((_address(2, 0x63), (1,)),)),
        Parameter("dual_feedback", "Delay 2 feedback", "Dual", _address(2, 0x69), 100,
                  modes=(8,), when=((_address(2, 0x63), (0,)),)),
        Parameter("dual_feedback_link", "Linked delay 2 feedback", "Dual", _address(2, 0x6A), 100,
                  unit="%", modes=(8,), when=((_address(2, 0x63), (1,)),)),
        Parameter("dual_d2_level", "Delay 2 level", "Dual", _address(2, 0x6B), 100, modes=(8,)),
        Parameter("dual_d2_type", "Delay 2 type", "Dual", _address(3, 0x40), 2,
                  choices=("Standard", "Analog", "Tape"), modes=(8,)),
        Parameter("vintage_type", "Model", "Vintage Digital", _address(2, 0x6C), 2,
                  choices=("SDE-2000", "SDE-3000", "DD-2"), modes=(9,)),
        Parameter("vintage_filter", "Filter", "Vintage Digital", _address(2, 0x6D), 1,
                  choices=ON_OFF, modes=(9,), when=((_address(2, 0x6C), (1,)),)),
        Parameter("vintage_double_time", "Double time", "Vintage Digital", _address(2, 0x6E), 1,
                  choices=ON_OFF, modes=(9,), when=((_address(2, 0x6C), (0, 1)),)),
        Parameter("vintage_delay_phase", "Delay phase", "Vintage Digital", _address(2, 0x71), 1,
                  choices=("Normal", "Inverted"), modes=(9,), when=((_address(2, 0x6C), (0, 1)),)),
        Parameter("vintage_feedback_phase", "Feedback phase", "Vintage Digital", _address(2, 0x72), 1,
                  choices=("Normal", "Inverted"), modes=(9,), when=((_address(2, 0x6C), (0, 1)),)),
        Parameter("tape_type", "Model", "Tape", _address(2, 0x6F), 2,
                  choices=("RE-201", "EchoP", "EchoR"), modes=(10,)),
        Parameter("tape_heads", "Tape heads", "Tape", _address(2, 0x73), 6,
                  choices=HEADS, modes=(10,), when=((_address(2, 0x6F), (0,)),)),
        Parameter("tape_wow", "Wow and flutter", "Tape", _address(3, 0x41), 100, modes=(10,)),
        Parameter("tape_mod_rate", "Modulation rate", "Tape", _address(3, 0x42), 100, modes=(10,)),
        Parameter("disk_heads", "Disk heads", "Tape", _address(3, 0x43), 11,
                  choices=_labels("1,2,3,4,1+2,2+3,3+4,1+3,2+4,1+2+3,2+3+4,1+2+3+4"),
                  modes=(10,), when=((_address(2, 0x6F), (2,)),)),
        Parameter("disk_selector", "Disk selector", "Tape", _address(3, 0x44), 2,
                  choices=("Echo", "Repeat", "Swell"), modes=(10,), when=((_address(2, 0x6F), (2,)),)),
        Parameter("analog_stage", "BBD stages", "Analog", _address(2, 0x70), 2,
                  choices=("4096", "4096 x 2", "4096 x 4"), modes=(11,)),
        Parameter("feedback_damp", "Feedback damping", "Damping / ducking", _address(2, 0x74), 10,
                  modes=(0, 2, 3, 4, 5, 6, 7)),
        Parameter("mod_mode", "Modulation mode", "Mix / modulation", _address(3, 0x45), 1,
                  choices=("Single", "Bi-phase")),
        Parameter("input_mode", "Input mode", "Mix / modulation", _address(3, 0x46), 1,
                  choices=("A/B", "Mix")),
        Parameter("tempo_hold", "Tempo hold", "Delay", _address(3, 0x47), 1, choices=ON_OFF),
        Parameter("output_gain", "Output gain", "Mix / modulation", _address(3, 0x48), 12, offset=6, unit="dB"),
        Parameter("feedback_loop", "Feedback loop (requires SYSTEM enable)", "Mix / modulation",
                  _address(3, 0x49), 1, choices=ON_OFF),
    ]
    for key, label, low in (("upper", "Upper", 0), ("lower", "Lower", 1), ("direct", "Direct", 2)):
        fields.append(Parameter(f"overtone_{key}", f"Overtone {label.lower()}", "Shimmer",
                                _address(3, low), 100, modes=(4,), when=((_address(2, 0x7F), (1,)),)))
    pattern_times = tuple(f"{i}%" for i in range(101)) + tuple(
        f"{i}/{divisor}" for divisor in (16, 12, 32, 24) for i in range(divisor + 1)
    )
    for index in range(16):
        address = _address(2, 0x1F) + index * 4
        when = ((_address(3, 0x0E), (0,)), (_address(2, 0x1E), (10,)))
        fields.extend((
            Parameter(f"pattern_delay_{index + 1}_time", f"Delay {index + 1} time", "Pattern delays",
                      address, 188, width=2, choices=pattern_times, modes=(7,), when=when),
            Parameter(f"pattern_delay_{index + 1}_level", f"Delay {index + 1} level", "Pattern delays",
                      address + 2, 100, modes=(7,), when=when),
            Parameter(f"pattern_delay_{index + 1}_pan", f"Delay {index + 1} pan", "Pattern delays",
                      address + 3, 100, offset=50, modes=(7,), when=when),
        ))
    for index in range(24):
        when = (
            (_address(3, 0x0E), (1,)), (_address(2, 0x1E), (10,)),
            (_address(3, 0x0F), tuple(i for i, count in enumerate((8, 12, 16, 24)) if index < count)),
        )
        for offset, label in ((0, "length"), (1, "level")):
            fields.append(Parameter(f"pattern_step_{index + 1}_{label}", f"Step {index + 1} {label}",
                                    "Pattern gates", _address(3, 0x10) + index * 2 + offset, 100,
                                    modes=(7,), when=when))
    return tuple(fields)


def _rv_advanced() -> tuple[Parameter, ...]:
    tone_modes = tuple(range(9))
    damp_modes = (0, 1, 2, 3, 4, 5, 8, 9)
    fields = [
        Parameter("reverb_low_cut", "Low cut", "Reverb", 0x17, 17, choices=LOW_CUTS, modes=tone_modes),
        Parameter("reverb_high_cut", "High cut", "Reverb", 0x18, 15, choices=HIGH_CUTS, modes=tone_modes),
        Parameter("reverb_low_damp", "Low damping", "Reverb", 0x19, 100, offset=50, modes=damp_modes),
        Parameter("reverb_high_damp", "High damping", "Reverb", 0x1A, 100, offset=50, modes=damp_modes),
        Parameter("delay_bpm", "Delay tempo", "Delay", 0x22, 2400000,
                  minimum=1, width=6, scale=10, unit="BPM", when=((0x1E, (1, 2)),)),
        Parameter("delay_input", "Delay input level", "Delay", 0x2F, 100, when=((0x1E, (1, 2)),)),
        Parameter("delay_tempo_hold", "Delay tempo hold", "Delay", 0x30, 1,
                  choices=ON_OFF, when=((0x1E, (1, 2)),)),
        Parameter("duck_sensitivity", "Ducking sensitivity", "Output", 0x33, 100),
        Parameter("duck_pre", "Ducking pre-depth", "Output", 0x34, 100),
        Parameter("duck_post", "Ducking post-depth", "Output", 0x35, 100),
        Parameter("output_gain", "Output gain", "Output", 0x36, 12, offset=6, unit="dB"),
        Parameter("input_level", "Input level", "Output", 0x37, 100),
        Parameter("room_type", "Room size", "Room / Hall / Spring", 0x39, 3,
                  choices=("Ambience", "Small", "Medium", "Large"), modes=(0,)),
        Parameter("hall_type", "Hall size", "Room / Hall / Spring", 0x3A, 2,
                  choices=("Small", "Medium", "Large"), modes=(1,)),
        Parameter("spring_number", "Spring count", "Room / Hall / Spring", 0x3B, 2,
                  offset=-1, modes=(3,)),
        Parameter("fast_decay", "Decay", "Fast Decay / Early Ref", 0x44, 9, offset=-1, modes=(5,)),
        Parameter("early_time", "Early reflection time", "Fast Decay / Early Ref", 0x45, 9,
                  offset=-1, scale=10, unit="s", modes=(6,)),
        Parameter("early_type", "Early reflection type", "Fast Decay / Early Ref", 0x46, 3,
                  offset=-1, modes=(6,)),
        Parameter("early_envelope", "Early reflection envelope", "Fast Decay / Early Ref", 0x47, 9,
                  offset=-1, modes=(6,)),
        Parameter("nonlinear_type", "Type", "Non-linear", 0x48, 2,
                  choices=("Gate", "Reverse", "Non-linear"), modes=(7,)),
        Parameter("nonlinear_time", "Reverb time", "Non-linear", 0x49, 9,
                  offset=-1, scale=10, unit="s", modes=(7,), when=((0x48, (1, 2)),)),
        Parameter("gate_threshold", "Gate threshold", "Non-linear", 0x4A, 100,
                  modes=(7,), when=((0x48, (0,)),)),
        Parameter("gate_hold", "Gate hold time", "Non-linear", 0x4B, 9,
                  offset=-1, scale=10, unit="s", modes=(7,), when=((0x48, (0,)),)),
        Parameter("reverse_gate", "Reverse gate time", "Non-linear", 0x4C, 9,
                  offset=-1, scale=10, unit="s", modes=(7,), when=((0x48, (1, 2)),)),
        Parameter("sfx_type", "Type", "SFX", 0x4D, 2, choices=("Lo-fi", "Slowverb", "Storm"), modes=(8,)),
        Parameter("sfx_lofi", "Lo-fi bandwidth", "SFX", 0x4E, 9,
                  offset=-1, modes=(8,), when=((0x4D, (0,)),)),
        Parameter("sfx_distortion", "Distortion", "SFX", 0x4F, 10,
                  modes=(8,), when=((0x4D, (0,)),)),
        Parameter("sfx_lofi_level", "Lo-fi level", "SFX", 0x50, 100,
                  modes=(8,), when=((0x4D, (0,)),)),
        Parameter("sfx_direct_level", "Lo-fi direct level", "SFX", 0x51, 100,
                  modes=(8,), when=((0x4D, (0,)),)),
        Parameter("dual_crossover", "Crossover", "Dual", 0x6F, 17,
                  choices=("Parallel",) + FREQUENCIES[7:24], modes=(9,)),
        Parameter("srv_selection", "Model", "SRV", 0x70, 14,
                  choices=_labels("R0.3,R1.0,R7.0,R15,R22,R26,R32,R37,H15,H22,H26,H32,H37,P-B,P-A"),
                  modes=(10,)),
        Parameter("srv_hf_damp", "High-frequency damping", "SRV", 0x71, 100,
                  minimum=5, scale=100, modes=(10,)),
        Parameter("srv_density", "Density", "SRV", 0x72, 9, modes=(10,)),
        Parameter("srv_attack_gain", "Attack gain", "SRV", 0x73, 9, modes=(10,)),
        Parameter("srv_attack_time", "Attack time", "SRV", 0x74, 9, modes=(10,)),
        Parameter("srv_early_density", "Early reflection density", "SRV", 0x75, 9, modes=(10,)),
        Parameter("srv_early_level", "Early reflection level", "SRV", 0x76, 99, modes=(10,)),
        Parameter("srv_low_gain", "Low gain", "SRV", 0x77, 36, offset=24, unit="dB", modes=(10,)),
        Parameter("srv_low_frequency", "Low frequency", "SRV", 0x78, 100,
                  minimum=4, scale=100, unit="kHz", modes=(10,)),
        Parameter("srv_mid_gain", "Mid gain", "SRV", 0x79, 36, offset=24, unit="dB", modes=(10,)),
        Parameter("srv_mid_frequency", "Mid frequency", "SRV", 0x7A, 999,
                  minimum=25, width=3, scale=100, unit="kHz", modes=(10,)),
        Parameter("srv_mid_q", "Mid Q", "SRV", 0x7D, 90, minimum=2, scale=10, modes=(10,)),
        Parameter("srv_high_gain", "High gain", "SRV", 0x7E, 36, offset=24, unit="dB", modes=(10,)),
        Parameter("srv_high_frequency", "High frequency", "SRV", 0x7F, 999,
                  minimum=80, width=3, scale=100, unit="kHz", modes=(10,)),
        Parameter("srv_high_q", "High Q", "SRV", _address(1, 2), 90, minimum=2, scale=10, modes=(10,)),
        Parameter("srv_output_mode", "Output mode", "SRV", _address(1, 3), 1,
                  choices=("Mono", "Stereo"), modes=(10,)),
        Parameter("echo_time", "Repeat rate", "Space Echo", _address(1, 4), 9999,
                  width=4, offset=-1, unit="ms", modes=(11,)),
        Parameter("echo_bpm", "Echo tempo", "Space Echo", _address(1, 8), 2400000,
                  minimum=1, width=6, scale=10, unit="BPM", modes=(11,)),
        Parameter("echo_heads", "Heads", "Space Echo", _address(1, 0x0E), 6, choices=HEADS, modes=(11,)),
        Parameter("echo_level", "Echo volume", "Space Echo", _address(1, 0x0F), 120, modes=(11,)),
        Parameter("echo_reverb_level", "Reverb effect level", "Space Echo", _address(1, 0x10), 100, modes=(11,)),
    ]
    for index in range(2):
        base = 0x3C + index * 4
        for key, label, offset, maximum, bias in (
            ("pitch", "Pitch", 0, 48, 24), ("fine", "Fine", 1, 100, 50),
            ("level", "Level", 2, 100, 0), ("release", "Release", 3, 100, 0),
        ):
            fields.append(Parameter(f"shimmer_{index + 1}_{key}", f"{label} {index + 1}",
                                    "Shimmer", base + offset, maximum, offset=bias, modes=(4,)))
    for key, label, address, subtype in (
        ("rise", "Slowverb rise time", 0x52, 1), ("sensitivity", "Slowverb sensitivity", 0x53, 1),
        ("lower", "Lower harmonic", 0x54, 1), ("upper", "Upper harmonic", 0x55, 1),
        ("unison", "Unison mix", 0x56, 1), ("detune", "Detune", 0x57, 1),
        ("color", "Storm color", 0x58, 2), ("depth", "Storm depth", 0x59, 2),
        ("speed", "Storm speed", 0x5A, 2),
    ):
        fields.append(Parameter(f"sfx_{key}", label, "SFX", address, 100,
                                modes=(8,), when=((0x4D, (subtype,)),)))
    for index in range(2):
        base = 0x5B + index * 10
        prefix = f"dual_{index + 1}"
        group = f"Dual reverb {index + 1}"
        fields.extend((
            Parameter(f"{prefix}_type", "Type", group, base, 3,
                      choices=("Room", "Hall", "Plate", "Spring"), modes=(9,)),
            Parameter(f"{prefix}_time", "Time", group, base + 1, 99,
                      offset=-1, scale=10, unit="s", modes=(9,)),
            Parameter(f"{prefix}_pre_delay", "Pre-delay", group, base + 2, 200,
                      width=2, unit="ms", modes=(9,)),
            Parameter(f"{prefix}_density", "Density", group, base + 4, 9, offset=-1, modes=(9,)),
            Parameter(f"{prefix}_low", "Low tone", group, base + 5, 100, offset=50, modes=(9,)),
            Parameter(f"{prefix}_high", "High tone", group, base + 6, 100, offset=50, modes=(9,)),
            Parameter(f"{prefix}_low_cut", "Low cut", group, base + 7, 17, choices=LOW_CUTS, modes=(9,)),
            Parameter(f"{prefix}_high_cut", "High cut", group, base + 8, 15, choices=HIGH_CUTS, modes=(9,)),
            Parameter(f"{prefix}_level", "Effect level", group, base + 9, 100, modes=(9,)),
        ))
    return tuple(fields)


def _controls(device_name: str) -> tuple[Parameter, ...]:
    fields = []
    if device_name == "DD-500":
        functions = _labels("Off,Tap,Hold,Warp,Twist,Momentary,Roll 1/2,Roll 1/4,Roll 1/8,Fade")
        for index, name in enumerate(("TAP/CTL", "CTL1", "CTL2")):
            key = ("tap", "ctl1", "ctl2")[index]
            address = (0x38, 0x39, 0x3B)[index]
            choices = functions if index == 0 else functions[:5] + (
                "Momentary", "Roll 1/2", "Roll 1/4", "Roll 1/8", "Fade",
                "Effect switch", "Bank up", "Bank down", "Loop on/off", "Loop clear",
            )
            mode_address = (_address(3, 0x4B), 0x3A, 0x3C)[index]
            fields.extend((
                Parameter(f"{key}_function", "Function", name, address, len(choices) - 1, choices=choices),
                Parameter(f"{key}_mode", "Switch mode", name, mode_address, 1,
                          choices=PEDAL_MODES, when=((address, (2, 3, 4, 5, 6, 7, 8, 9)),)),
                Parameter(f"{key}_rise", "Twist rise time", name, _address(3, 0x4C) + index * 2,
                          100, when=((address, (4,)),)),
                Parameter(f"{key}_fall", "Twist fall time", name, _address(3, 0x4D) + index * 2,
                          100, when=((address, (4,)),)),
            ))
            for offset, label, function in ((0, "Hold", 2), (1, "Warp", 3), (2, "Twist", 4)):
                fields.append(Parameter(f"{key}_{label.lower()}_level", f"{label} level", name,
                                        _address(3, 0x52) + index * 3 + offset, 120,
                                        when=((address, (function,)),)))
        fields.extend((
            Parameter("exp_function", "Function", "Expression pedal", 0x3D, 6,
                      choices=("Off", "Time", "Feedback", "Tone", "Effect level", "Mod depth", "Mod rate")),
            Parameter("exp_min", "Minimum (target units)", "Expression pedal", 0x3E, 10000,
                      width=4, when=((0x3D, tuple(range(1, 7))),)),
            Parameter("exp_max", "Maximum (target units)", "Expression pedal", 0x42, 10000,
                      width=4, when=((0x3D, tuple(range(1, 7))),)),
            Parameter("assign_input_sensitivity", "ASSIGN input sensitivity", "Expression pedal",
                      _address(2, 6), 100),
            Parameter("effect_switch", "Effect switch", "Mix / modulation", _address(2, 7), 1, choices=ON_OFF),
            Parameter("fade_state", "Fade state", "Mix / modulation", _address(3, 0x5B), 1, choices=ON_OFF),
        ))
    else:
        functions = _labels("Off,Hold,Warp,Twist,Tap,Momentary,Fade,Bank up,Bank down")
        for index, name in enumerate(("TAP/CTL", "CTL1", "CTL2")):
            key = ("tap", "ctl1", "ctl2")[index]
            address = _address(1, 0x11) + index * 5
            fields.extend((
                Parameter(f"{key}_function", "Function", name, address, 8, choices=functions),
                Parameter(f"{key}_mode", "Switch mode", name, address + 1, 1,
                          choices=PEDAL_MODES, when=((address, (1, 2, 3, 5, 6)),)),
                Parameter(f"{key}_hold", "Hold time", name, address + 2, 100, when=((address, (1,)),)),
                Parameter(f"{key}_rise", "Twist rise time", name, address + 3, 100, when=((address, (3,)),)),
                Parameter(f"{key}_fall", "Twist fall time", name, address + 4, 100, when=((address, (3,)),)),
            ))
        exp_choices = _labels(
            "Off,Reverb time,Reverb pre-delay,Reverb low,Reverb high,Reverb level,Reverb mod depth,"
            "Reverb mod rate,Delay time,Delay feedback,Delay low,Delay high,Delay level,Delay mod depth,Delay mod rate"
        )
        fields.extend((
            Parameter("exp_function", "Function", "Expression pedal", _address(1, 0x20), 14, choices=exp_choices),
            Parameter("exp_min", "Minimum (target units)", "Expression pedal", _address(1, 0x21), 2400100,
                      width=6, offset=100, when=((_address(1, 0x20), tuple(range(1, 15))),)),
            Parameter("exp_max", "Maximum (target units)", "Expression pedal", _address(1, 0x27), 2400100,
                      width=6, offset=100, when=((_address(1, 0x20), tuple(range(1, 15))),)),
            Parameter("assign_input_sensitivity", "ASSIGN input sensitivity", "Expression pedal",
                      _address(2, 0x65), 100),
            Parameter("effect_switch", "Effect switch", "Output", _address(2, 0x66), 1, choices=ON_OFF),
            Parameter("fade_state", "Fade state", "Output", 0x38, 1, choices=ON_OFF),
        ))
    return tuple(fields)


def _assign_targets(device_name: str) -> tuple[str, ...]:
    if device_name == "RV-500":
        return _labels(
            "Effect Switch,Rev Mode,Rev Time,Rev PreDelay,Rev ELevel,Rev Low,Rev High,Rev LoCut,Rev HiCut,"
            "Rev LoDamp,Rev HiDamp,Rev Density,Rev ModDepth,Rev ModRate,Delay Connect,Delay Time,Delay BPM,"
            "Delay Note,Delay Feedback,Delay ELevel,Delay Low,Delay High,Delay ModDepth,Delay ModRate,"
            "Delay InputLvl,Carry Over,Direct Level,Input Level,Duck Sens,Duck Pre Depth,Duck Pst Depth,"
            "Output Gain,Room Type,Hall Type,Spring Number,Shimmer Pitch1,Shimmer Fine1,Shimmer Rel1,"
            "Shimmer Level1,Shimmer Pitch2,Shimmer Fine2,Shimmer Rel2,Shimmer Level2,FstDecay Decay,ER Time,"
            "ER Type,ER Envelope,NonLinear Type,Gate Threshold,Gate HoldTime,Reverse Time,Reverse GateTm,"
            "SFX Type,LO-FI LO-FI,LO-FI Dist,LO-FI Level,LO-FI DLevel,SlwVerb RiseTm,SlwVerb Sens,"
            "SlwVerb Lower,SlwVerb Upper,SlwVerb Unison,SlwVerb Detune,Storm Color,Storm Depth,Storm Speed,"
            "Dual Type1,Dual Time1,Dual PreDly1,Dual Low1,Dual High1,Dual LoCut1,Dual HiCut1,Dual Density1,"
            "Dual ELevel1,Dual Type2,Dual Time2,Dual PreDly2,Dual Low2,Dual High2,Dual LoCut2,Dual HiCut2,"
            "Dual Density2,Dual ELevel2,Dual CrsOver,SRV Selection,SRV HfDamp,SRV Density,SRV AttackGain,"
            "SRV AttackTime,SRV ER Density,SRV ER Level,SRV LowGain,SRV LowFreq,SRV MidGain,SRV MidFreq,"
            "SRV MidQ,SRV HighGain,SRV HighFreq,SRV HighQ,SRV OutputMode,SpaceE Repeat,SpaceE BPM,"
            "SpaceE Intnsty,SpaceE EchoVol,SpaceE HeadSel,SpaceE Bass,SpaceE Treble,SpaceE RevELvl,LED"
        )
    targets = _labels(
        "EFFECT SW,MODE,TIME,BPM,NOTE,FEEDBACK,TONE,EFFECT LEVEL,FEEDBACK DAMP,MOD DEPTH,MOD RATE,MOD MODE,"
        "CARRYOVER,DIRECT LEVEL,INPUT LEVEL,EQ SW,EQ LEVEL,EQ LO.CUT,EQ LO.GAIN,EQ LM.GAIN,EQ LM.FREQ,"
        "EQ LM.Q,EQ HM.GAIN,EQ HM.FREQ,EQ HM.Q,EQ HI.GAIN,EQ HI.CUT,LO DAMP,LO DAMP F,HI DAMP,HI DAMP F,"
        "DUCK SENS,DUCK PreDepth,DUCK PostDepth,EFFECT PAN,DIRECT PAN,TERA RESO,TERA EQ SW,SLOW TRG,"
        "SLOW SENS,SLOW RISE TIME,SLOW CURVE,FILTER MODE,LFO TYPE,LFO RATE,LFO DEPTH,FILTER TYPE,CUTOFF,"
        "RESONANCE,FILTER POS,TOUCH POLARITY,TOUCH SENS,TOUCH PEAK,TOUCH FREQ,TOUCH DECAY,SHIMMER TYPE,"
        "PITCH MODE,PS CHAR,PITCH SHIFT,PITCH FINE,PITCH2 SHIFT,PITCH2 FINE,PITCH BAL,DIRECT FB,PITCH FB,"
        "PITCH2 FB,PITCH RISE,OVERTONE UPR,OVERTONE LWR,OVERTONE DIR,SFX TYPE,SFX LOFI BIT,SFX LOFI RATE,"
        "SFX LOFI BAL,SFX TREM WAVE,SFX TREM RATE,SFX TREM DEPTH,SFX TREM POS,SFX PHSR RATE,SFX PHSR DEPTH,"
        "SFX PHSR RESO,SFX PHSR MANU,PATTERN NOTE,PATTERN TYPE,PATTERN"
    )
    targets += tuple(
        f"DELAY{index} {name}" for index in range(1, 17) for name in ("TIME", "LEVEL", "PAN")
    )
    targets += ("PATTERN STEP",) + tuple(
        f"STEP{index} {name}" for index in range(1, 25) for name in ("LEN", "LEVEL")
    )
    targets += _labels(
        "DUAL MODE,D1 TYPE,D1 E.LEVEL,DUAL LINK,D2 TYPE,D2 TIME,D2 FEEDBACK,D2 TIME LINK,D2 FB LINK,D2 E.LEVEL,"
        "V. DIGI TYPE,FILTER,TIMEx2,DELAY PHASE,FEEDBACK PHASE,TAPE TYPE,TAPE WOW&FLUTR,TAPE HEAD,"
        "EchoR HEAD,EchoR SELECTOR,TAPE MOD RATE,STAGE,FEEDBACK LP,TAP/CTL LED"
    )
    return targets


def _assignments(device_name: str) -> tuple[Parameter, ...]:
    dd = device_name == "DD-500"
    targets = _assign_targets(device_name)
    stride = 24 if dd else 23
    start = 0x46 if dd else _address(1, 0x2D)
    fields = []
    for index in range(8):
        address = start + index * stride
        prefix, group = f"assign_{index + 1}", f"ASSIGN {index + 1}"
        enabled = ((address, (1,)),)
        target_width = 2 if dd else 1
        limits = address + 4 + target_width
        fields.extend((
            Parameter(f"{prefix}_switch", "Enabled", group, address, 1, choices=ON_OFF),
            Parameter(f"{prefix}_source", "Source", group, address + 1, 69, choices=SOURCES, when=enabled),
            Parameter(f"{prefix}_mode", "Source mode", group, address + 2, 1,
                      choices=PEDAL_MODES, when=enabled),
            Parameter(f"{prefix}_target", "Target", group, address + 3, len(targets) - 1,
                      width=target_width, choices=targets, when=enabled),
            Parameter(f"{prefix}_min", "Target minimum (target units)", group, limits - 1,
                      2400000 if dd else 2400100, width=6, offset=0 if dd else 100, when=enabled),
            Parameter(f"{prefix}_max", "Target maximum (target units)", group, limits + 5,
                      2400000 if dd else 2400100, width=6, offset=0 if dd else 100, when=enabled),
            Parameter(f"{prefix}_active_low", "Active range low", group, limits + 11, 126, when=enabled),
            Parameter(f"{prefix}_active_high", "Active range high", group, limits + 12, 127,
                      minimum=1, when=enabled),
            Parameter(f"{prefix}_wave_rate", "Wave rate", group, limits + 13, 113, choices=RATES,
                      when=enabled + ((address + 1, (5,)),)),
            Parameter(f"{prefix}_wave_form", "Wave shape", group, limits + 14, 2,
                      choices=("Saw", "Triangle", "Sine"), when=enabled + ((address + 1, (5,)),)),
            Parameter(f"{prefix}_trigger", "Internal pedal trigger", group, limits + 15, 68,
                      choices=TRIGGERS, when=enabled + ((address + 1, (4,)),)),
            Parameter(f"{prefix}_time", "Internal pedal time", group, limits + 16, 100,
                      when=enabled + ((address + 1, (4,)),)),
            Parameter(f"{prefix}_curve", "Internal pedal curve", group, limits + 17, 2,
                      choices=("Linear", "Slow", "Fast"), when=enabled + ((address + 1, (4,)),)),
        ))
    return tuple(fields)


for _model, _advanced in (("DD-500", _dd_advanced()), ("RV-500", _rv_advanced())):
    PARAMETERS[_model] += _advanced + _controls(_model) + _assignments(_model)


def update_patch(device_name: str, patch: bytes, changes: dict[str, str]) -> bytes:
    fields = {field.key: field for field in PARAMETERS[device_name]}
    result = bytearray(patch)
    for key, text in changes.items():
        if key not in fields:
            raise ValueError(f"Unknown parameter: {key}.")
        field = fields[key]
        field.read(patch, validate=False)
        result[field.address:field.address + field.width] = field.encode(text)
    updated = bytes(result)
    for key in changes:
        if not fields[key].active(updated):
            raise ValueError(f"{fields[key].label}: this control is inactive for the selected algorithm/settings.")
    for field in fields.values():
        if field.active(updated):
            field.read(updated)
    return updated
