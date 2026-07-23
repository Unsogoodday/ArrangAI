from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction

from .model import Arrangement, NoteEvent, Role, Score
from .pitch import pitch_from_midi


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    severity: str
    code: str
    message: str
    event_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class GuitarStatistics:
    guitar: int
    primary_role: str
    lowest_pitch: str | None
    highest_pitch: str | None
    note_count: int
    maximum_simultaneity: int
    voice_switches: int
    density_per_quarter: float


@dataclass(frozen=True, slots=True)
class ValidationReport:
    valid: bool
    issues: tuple[ValidationIssue, ...]
    guitar_statistics: tuple[GuitarStatistics, ...]
    voice_crossing_count: int
    rapid_voice_switch_count: int
    preserved_source_event_count: int
    generated_event_count: int


def _pitch_name(midi: int) -> str:
    pitch = pitch_from_midi(midi)
    accidental = "#" * max(0, pitch.alter) + "b" * max(0, -pitch.alter)
    return f"{pitch.step}{accidental}{pitch.octave}"


def _maximum_simultaneity(notes: list[NoteEvent]) -> int:
    boundaries = sorted(
        {boundary for note in notes for boundary in (note.onset, note.end)}
    )
    return max(
        (
            sum(note.onset <= boundary < note.end for note in notes)
            for boundary in boundaries
        ),
        default=0,
    )


def _stream_switches(
    notes: list[NoteEvent],
) -> tuple[dict[int, int], int]:
    by_stream: dict[str, list[NoteEvent]] = defaultdict(list)
    for note in notes:
        if note.voice_stream_id and not note.generated:
            by_stream[note.voice_stream_id].append(note)
    per_guitar: Counter[int] = Counter()
    rapid = 0
    for stream_notes in by_stream.values():
        ordered = sorted(stream_notes, key=lambda note: (note.onset, note.id))
        for previous, current in zip(ordered, ordered[1:]):
            if previous.assigned_guitar == current.assigned_guitar:
                continue
            if previous.assigned_guitar is not None:
                per_guitar[previous.assigned_guitar] += 1
            if current.assigned_guitar is not None:
                per_guitar[current.assigned_guitar] += 1
            if previous.measure_index == current.measure_index:
                rapid += 1
    return dict(per_guitar), rapid


def _voice_crossings(notes: list[NoteEvent]) -> int:
    by_onset_guitar: dict[Fraction, dict[int, list[int]]] = {}
    for onset in sorted({note.onset for note in notes}):
        active: dict[int, list[int]] = defaultdict(list)
        for note in notes:
            if (
                note.assigned_guitar is not None
                and note.onset <= onset < note.end
            ):
                active[note.assigned_guitar].append(note.midi)
        by_onset_guitar[onset] = active
    crossings = 0
    for guitars in by_onset_guitar.values():
        ordered = sorted(guitars)
        for upper, lower in zip(ordered, ordered[1:]):
            if min(guitars[upper]) < max(guitars[lower]):
                crossings += 1
    return crossings


def validate_arrangement(arrangement: Arrangement) -> ValidationReport:
    issues: list[ValidationIssue] = []
    source_by_id = {note.id: note for note in arrangement.source.notes}
    preserved: dict[str, NoteEvent] = {}

    for note in arrangement.notes:
        if note.generated:
            if not note.generation_type or not note.transformations:
                issues.append(
                    ValidationIssue(
                        "error",
                        "unexplained_generated_event",
                        f"{note.id} is generated without provenance",
                        (note.id,),
                    )
                )
            continue
        source_id = note.source_note_id or note.id
        if source_id not in source_by_id:
            issues.append(
                ValidationIssue(
                    "error",
                    "unexpected_source_event",
                    f"{note.id} has no source counterpart",
                    (note.id,),
                )
            )
            continue
        if source_id in preserved:
            issues.append(
                ValidationIssue(
                    "error",
                    "duplicated_source_event",
                    f"{source_id} appears more than once without generation",
                    (preserved[source_id].id, note.id),
                )
            )
            continue
        preserved[source_id] = note
        source_note = source_by_id[source_id]
        if (
            note.onset != source_note.onset
            or note.duration != source_note.duration
        ):
            issues.append(
                ValidationIssue(
                    "error",
                    "source_timing_changed",
                    f"{note.id} changed onset or duration",
                    (note.id,),
                )
            )
        if (
            note.tie_start != source_note.tie_start
            or note.tie_stop != source_note.tie_stop
        ):
            issues.append(
                ValidationIssue(
                    "error",
                    "tie_structure_changed",
                    f"{note.id} changed tie structure",
                    (note.id,),
                )
            )

    missing = sorted(set(source_by_id) - set(preserved))
    if missing:
        issues.append(
            ValidationIssue(
                "error",
                "missing_source_events",
                f"{len(missing)} source event(s) are missing",
                tuple(missing),
            )
        )

    issues.append(
        ValidationIssue(
            "info",
            "explicit_rests_reconstructed",
            (
                "Source note timing preserves silence, but explicit MusicXML "
                "rest spelling is reconstructed during export."
            ),
        )
    )

    switch_counts, rapid_switches = _stream_switches(arrangement.notes)
    statistics: list[GuitarStatistics] = []
    for guitar in range(1, arrangement.guitar_count + 1):
        notes = [
            note
            for note in arrangement.notes
            if note.assigned_guitar == guitar
        ]
        role_counts = Counter(note.role.value for note in notes)
        primary_role = (
            max(role_counts, key=lambda role: (role_counts[role], role))
            if role_counts
            else Role.UNKNOWN.value
        )
        midis = [note.midi for note in notes]
        statistics.append(
            GuitarStatistics(
                guitar=guitar,
                primary_role=primary_role,
                lowest_pitch=_pitch_name(min(midis)) if midis else None,
                highest_pitch=_pitch_name(max(midis)) if midis else None,
                note_count=len(notes),
                maximum_simultaneity=_maximum_simultaneity(notes),
                voice_switches=switch_counts.get(guitar, 0),
                density_per_quarter=round(
                    len(notes) / max(float(arrangement.source.duration), 1.0),
                    4,
                ),
            )
        )
        out_of_range = [
            note.id for note in notes if not 40 <= note.midi <= 83
        ]
        if out_of_range:
            issues.append(
                ValidationIssue(
                    "warning",
                    "guitar_range_exceeded",
                    f"Guitar {guitar} has {len(out_of_range)} out-of-range note(s)",
                    tuple(out_of_range),
                )
            )
        if statistics[-1].maximum_simultaneity > 4:
            issues.append(
                ValidationIssue(
                    "warning",
                    "excessive_simultaneity",
                    f"Guitar {guitar} reaches "
                    f"{statistics[-1].maximum_simultaneity}-note simultaneity",
                )
            )

    crossings = _voice_crossings(arrangement.notes)
    if crossings:
        issues.append(
            ValidationIssue(
                "warning",
                "voice_crossing",
                f"Detected {crossings} adjacent-part range crossing(s)",
            )
        )
    if rapid_switches:
        issues.append(
            ValidationIssue(
                "warning",
                "rapid_voice_switch",
                f"Detected {rapid_switches} within-measure voice switch(es)",
            )
        )
    return ValidationReport(
        valid=not any(issue.severity == "error" for issue in issues),
        issues=tuple(issues),
        guitar_statistics=tuple(statistics),
        voice_crossing_count=crossings,
        rapid_voice_switch_count=rapid_switches,
        preserved_source_event_count=len(preserved),
        generated_event_count=sum(note.generated for note in arrangement.notes),
    )


def validation_dict(report: ValidationReport) -> dict[str, object]:
    return {
        "valid": report.valid,
        "preserved_source_event_count": report.preserved_source_event_count,
        "generated_event_count": report.generated_event_count,
        "voice_crossing_count": report.voice_crossing_count,
        "rapid_voice_switch_count": report.rapid_voice_switch_count,
        "issues": [
            {
                "severity": issue.severity,
                "code": issue.code,
                "message": issue.message,
                "event_ids": list(issue.event_ids),
            }
            for issue in report.issues
        ],
        "guitars": [
            {
                "guitar": stats.guitar,
                "primary_role": stats.primary_role,
                "range": {
                    "lowest": stats.lowest_pitch,
                    "highest": stats.highest_pitch,
                },
                "note_count": stats.note_count,
                "maximum_simultaneity": stats.maximum_simultaneity,
                "voice_switches": stats.voice_switches,
                "density_per_quarter": stats.density_per_quarter,
            }
            for stats in report.guitar_statistics
        ],
    }


def compare_exported_scores(
    arranged: Score,
    source: Score,
) -> dict[str, object]:
    """Validate a serialized score when the provenance sidecar is unavailable."""

    source_grid = Counter(
        (note.onset, note.duration) for note in source.notes
    )
    arranged_grid = Counter(
        (note.onset, note.duration) for note in arranged.notes
    )
    missing_grid = {
        f"{onset}:{duration}": count - arranged_grid[(onset, duration)]
        for (onset, duration), count in source_grid.items()
        if arranged_grid[(onset, duration)] < count
    }
    part_notes: dict[str, list[NoteEvent]] = defaultdict(list)
    for note in arranged.notes:
        part_notes[note.source_part_name].append(note)
    parts = []
    for part_name, notes in sorted(part_notes.items()):
        midis = [note.midi for note in notes]
        parts.append(
            {
                "part": part_name,
                "note_count": len(notes),
                "range": {
                    "lowest": _pitch_name(min(midis)) if midis else None,
                    "highest": _pitch_name(max(midis)) if midis else None,
                },
                "maximum_simultaneity": _maximum_simultaneity(notes),
            }
        )
    issues = []
    if missing_grid:
        issues.append(
            {
                "severity": "error",
                "code": "missing_source_time_grid",
                "message": "The arranged score lacks source onset/duration slots",
                "details": missing_grid,
            }
        )
    issues.append(
        {
            "severity": "warning",
            "code": "provenance_sidecar_required",
            "message": (
                "MusicXML alone cannot prove source-note identity or command "
                "authorization; use the .analysis.json sidecar."
            ),
        }
    )
    return {
        "valid": not any(issue["severity"] == "error" for issue in issues),
        "source_note_count": len(source.notes),
        "arranged_note_count": len(arranged.notes),
        "issues": issues,
        "parts": parts,
    }
