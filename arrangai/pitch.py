from __future__ import annotations

from dataclasses import dataclass


STEP_TO_PC = {
    "C": 0,
    "D": 2,
    "E": 4,
    "F": 5,
    "G": 7,
    "A": 9,
    "B": 11,
}
STEPS = ("C", "D", "E", "F", "G", "A", "B")

# Order of sharps and flats in a key signature.
SHARP_ORDER = ("F", "C", "G", "D", "A", "E", "B")
FLAT_ORDER = ("B", "E", "A", "D", "G", "C", "F")


@dataclass(frozen=True, slots=True)
class SpelledPitch:
    midi: int
    step: str
    alter: int
    octave: int


def midi_from_pitch(step: str, alter: int, octave: int) -> int:
    return 12 * (octave + 1) + STEP_TO_PC[step] + alter


def pitch_from_midi(midi: int, *, prefer_flats: bool = False) -> SpelledPitch:
    spellings_sharp = (
        ("C", 0),
        ("C", 1),
        ("D", 0),
        ("D", 1),
        ("E", 0),
        ("F", 0),
        ("F", 1),
        ("G", 0),
        ("G", 1),
        ("A", 0),
        ("A", 1),
        ("B", 0),
    )
    spellings_flat = (
        ("C", 0),
        ("D", -1),
        ("D", 0),
        ("E", -1),
        ("E", 0),
        ("F", 0),
        ("G", -1),
        ("G", 0),
        ("A", -1),
        ("A", 0),
        ("B", -1),
        ("B", 0),
    )
    step, alter = (spellings_flat if prefer_flats else spellings_sharp)[midi % 12]
    octave = midi // 12 - 1
    return SpelledPitch(midi=midi, step=step, alter=alter, octave=octave)


def key_alter(step: str, fifths: int) -> int:
    if fifths > 0 and step in SHARP_ORDER[:fifths]:
        return 1
    if fifths < 0 and step in FLAT_ORDER[: -fifths]:
        return -1
    return 0


def transpose_diatonic(
    step: str,
    octave: int,
    degree: int,
    direction: int,
    key_fifths: int,
) -> SpelledPitch:
    """Transpose by a scale-aware generic interval.

    A bare "third" means two staff steps within the current key signature.
    Explicit major/minor intervals are handled chromatically elsewhere.
    """

    source_index = STEPS.index(step)
    steps_to_move = (degree - 1) * direction
    absolute_index = octave * 7 + source_index + steps_to_move
    new_octave, new_index = divmod(absolute_index, 7)
    new_step = STEPS[new_index]
    alter = key_alter(new_step, key_fifths)
    midi = midi_from_pitch(new_step, alter, new_octave)
    return SpelledPitch(midi=midi, step=new_step, alter=alter, octave=new_octave)


def fold_into_range(midi: int, low: int, high: int) -> tuple[int, int]:
    """Return (range-safe MIDI pitch, octave displacement in semitones)."""

    folded = midi
    displacement = 0
    while folded < low:
        folded += 12
        displacement += 12
    while folded > high:
        folded -= 12
        displacement -= 12
    if not low <= folded <= high:
        raise ValueError(f"Cannot octave-fold MIDI {midi} into {low}..{high}")
    return folded, displacement
