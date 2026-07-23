from __future__ import annotations

from collections import Counter, defaultdict
from statistics import mean

from .model import Arrangement, NoteEvent, Role, Score, Transformation
from .pitch import fold_into_range


GUITAR_LOW_MIDI = 40  # E2, sounding
GUITAR_HIGH_MIDI = 83  # B5, a conservative ensemble ceiling


class ArrangementError(ValueError):
    pass


def _assign_streams(
    score: Score,
    guitar_count: int,
) -> dict[str, tuple[int, tuple[str, ...], float]]:
    decisions: dict[str, tuple[int, tuple[str, ...], float]] = {}
    middle_guitars = list(range(2, guitar_count))
    by_stream: dict[str, list[NoteEvent]] = defaultdict(list)
    for note in score.notes:
        by_stream[note.voice_stream_id or f"untracked:{note.id}"].append(note)

    supporting = sorted(
        (
            (stream_id, stream_notes)
            for stream_id, stream_notes in by_stream.items()
            if stream_notes[0].role not in {Role.MELODY, Role.BASS}
        ),
        key=lambda item: (
            -mean(note.midi for note in item[1]),
            item[0],
        ),
    )
    support_targets: dict[str, int] = {}
    if middle_guitars:
        for index, (stream_id, _notes) in enumerate(supporting):
            support_targets[stream_id] = middle_guitars[
                index % len(middle_guitars)
            ]
    elif supporting:
        midpoint = mean(
            note.midi for _stream_id, notes in supporting for note in notes
        )
        for stream_id, notes in supporting:
            support_targets[stream_id] = (
                1
                if mean(note.midi for note in notes) >= midpoint
                else guitar_count
            )

    for stream_id, stream_notes in sorted(by_stream.items()):
        role = stream_notes[0].role
        if role == Role.MELODY:
            guitar = 1
            reasons = (
                "preserve_voice_stream_continuity",
                "keep_melody_clear",
            )
            score_value = 0.96
        elif role == Role.BASS:
            guitar = guitar_count
            reasons = (
                "preserve_voice_stream_continuity",
                "keep_bass_clear",
            )
            score_value = 0.96
        else:
            guitar = support_targets[stream_id]
            reasons = (
                "preserve_voice_stream_continuity",
                "fallback_register_distribution",
            )
            score_value = 0.78
        for note in stream_notes:
            decisions[note.id] = (guitar, reasons, score_value)
    return decisions


def _polyphony_warnings(notes: list[NoteEvent], guitar_count: int) -> list[str]:
    warnings: list[str] = []
    for guitar in range(1, guitar_count + 1):
        guitar_notes = [note for note in notes if note.assigned_guitar == guitar]
        boundaries = sorted(
            {boundary for note in guitar_notes for boundary in (note.onset, note.end)}
        )
        peak = 0
        peak_onset = None
        for boundary in boundaries:
            active = sum(
                note.onset <= boundary < note.end for note in guitar_notes
            )
            if active > peak:
                peak = active
                peak_onset = boundary
        if peak > 4:
            warnings.append(
                f"Guitar {guitar} reaches {peak}-note polyphony at quarter "
                f"{peak_onset}; fingering reduction is needed."
            )
    return warnings


def arrange_for_guitars(
    score: Score,
    *,
    guitar_count: int = 4,
    range_policy: str = "octave-fold",
    low_midi: int = GUITAR_LOW_MIDI,
    high_midi: int = GUITAR_HIGH_MIDI,
) -> Arrangement:
    if not 2 <= guitar_count <= 8:
        raise ArrangementError("guitar_count must be between 2 and 8")
    if range_policy not in {"octave-fold", "error"}:
        raise ArrangementError("range_policy must be 'octave-fold' or 'error'")
    if any(note.role == Role.UNKNOWN for note in score.notes):
        raise ArrangementError("Run voice analysis before arranging the score")

    decisions = _assign_streams(score, guitar_count)

    arranged_notes: list[NoteEvent] = []
    displacements: Counter[int] = Counter()
    for note in score.notes:
        midi = note.midi
        displacement = 0
        if not low_midi <= midi <= high_midi:
            if range_policy == "error":
                raise ArrangementError(
                    f"{note.id} (MIDI {midi}) is outside guitar range "
                    f"{low_midi}..{high_midi}"
                )
            midi, displacement = fold_into_range(midi, low_midi, high_midi)
            displacements[displacement] += 1
        guitar, assignment_reason, assignment_score = decisions[note.id]
        transformations = note.transformations
        if displacement:
            transformations = (
                *transformations,
                Transformation(
                    type="octave_shift",
                    semitones=displacement,
                    reason="outside_guitar_range",
                    before_pitch=note.pitch_name,
                    after_pitch=note.clone(
                        midi=midi,
                        octave=note.octave + displacement // 12,
                    ).pitch_name,
                ),
            )
        arranged_notes.append(
            note.clone(
                midi=midi,
                octave=note.octave + displacement // 12,
                assigned_guitar=guitar,
                assignment_reason=assignment_reason,
                assignment_score=assignment_score,
                transformation=(
                    f"octave-fold:{displacement:+d}"
                    if displacement
                    else note.transformation
                ),
                transformations=transformations,
            )
        )

    warnings: list[str] = []
    if displacements:
        details = ", ".join(
            f"{count} note(s) {semitones:+d} semitones"
            for semitones, count in sorted(displacements.items())
        )
        warnings.append(f"Range correction applied: {details}.")
    warnings.extend(_polyphony_warnings(arranged_notes, guitar_count))
    return Arrangement(
        source=score,
        guitar_count=guitar_count,
        notes=arranged_notes,
        warnings=warnings,
    )
