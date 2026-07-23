from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .model import Arrangement, NoteEvent, Role, Score, Transformation
from .pitch import pitch_from_midi


@dataclass(frozen=True, slots=True)
class ArrangementEvent:
    event_id: str
    source_note_ids: tuple[str, ...]
    measure_index: int
    measure_number: str
    onset: Fraction
    absolute_onset: Fraction
    duration: Fraction
    pitches: tuple[str, ...]
    original_pitches: tuple[str, ...]
    voice_stream_id: str | None
    role: Role
    role_candidates: dict[str, float]
    source_staff: str
    source_voice: str
    assigned_guitar: int | None
    assignment_reason: tuple[str, ...]
    assignment_score: float
    transformations: tuple[Transformation, ...]
    generated: bool
    generation_type: str | None


@dataclass(frozen=True, slots=True)
class ArrangementMeasure:
    index: int
    number: str
    start: Fraction
    duration: Fraction
    events: tuple[ArrangementEvent, ...]


@dataclass(frozen=True, slots=True)
class ArrangementIR:
    schema_version: str
    title: str
    source_path: str | None
    guitar_count: int | None
    measures: tuple[ArrangementMeasure, ...]


def _original_pitch(note: NoteEvent) -> str:
    if note.original_midi is None:
        return note.pitch_name
    pitch = pitch_from_midi(note.original_midi)
    accidental = "#" * max(0, pitch.alter) + "b" * max(0, -pitch.alter)
    return f"{pitch.step}{accidental}{pitch.octave}"


def build_ir(
    score: Score,
    notes: list[NoteEvent] | None = None,
    *,
    guitar_count: int | None = None,
) -> ArrangementIR:
    """Build a deterministic, JSON-ready view before MusicXML serialization."""

    events = notes if notes is not None else score.notes
    by_measure: dict[int, list[NoteEvent]] = {
        measure.index: [] for measure in score.measures
    }
    for note in events:
        by_measure.setdefault(note.measure_index, []).append(note)

    measures: list[ArrangementMeasure] = []
    for measure in score.measures:
        measure_events = []
        for note in sorted(
            by_measure.get(measure.index, []),
            key=lambda event: (
                event.onset,
                event.assigned_guitar or 0,
                -event.midi,
                event.id,
            ),
        ):
            source_ids = note.source_event_ids or (
                ((note.source_note_id or note.id),)
                if not note.generated
                else ()
            )
            measure_events.append(
                ArrangementEvent(
                    event_id=note.id,
                    source_note_ids=source_ids,
                    measure_index=measure.index,
                    measure_number=measure.number,
                    onset=note.onset - measure.start,
                    absolute_onset=note.onset,
                    duration=note.duration,
                    pitches=(note.pitch_name,),
                    original_pitches=(_original_pitch(note),),
                    voice_stream_id=note.voice_stream_id,
                    role=note.role,
                    role_candidates=dict(note.role_candidates),
                    source_staff=note.staff,
                    source_voice=note.voice,
                    assigned_guitar=note.assigned_guitar,
                    assignment_reason=note.assignment_reason,
                    assignment_score=note.assignment_score,
                    transformations=note.transformations,
                    generated=note.generated,
                    generation_type=note.generation_type,
                )
            )
        measures.append(
            ArrangementMeasure(
                index=measure.index,
                number=measure.number,
                start=measure.start,
                duration=measure.duration,
                events=tuple(measure_events),
            )
        )
    return ArrangementIR(
        schema_version="1.0",
        title=score.title,
        source_path=score.source_path,
        guitar_count=guitar_count,
        measures=tuple(measures),
    )


def arrangement_ir(arrangement: Arrangement) -> ArrangementIR:
    return build_ir(
        arrangement.source,
        arrangement.notes,
        guitar_count=arrangement.guitar_count,
    )


def transformation_dict(transformation: Transformation) -> dict[str, object]:
    result: dict[str, object] = {
        "type": transformation.type,
        "reason": transformation.reason,
    }
    optional = {
        "command_id": transformation.command_id,
        "semitones": transformation.semitones,
        "from_guitar": transformation.from_guitar,
        "to_guitar": transformation.to_guitar,
        "before_pitch": transformation.before_pitch,
        "after_pitch": transformation.after_pitch,
    }
    result.update({key: value for key, value in optional.items() if value is not None})
    return result


def ir_dict(ir: ArrangementIR) -> dict[str, object]:
    return {
        "schema_version": ir.schema_version,
        "title": ir.title,
        "source_path": ir.source_path,
        "guitar_count": ir.guitar_count,
        "measures": [
            {
                "index": measure.index,
                "number": measure.number,
                "start": str(measure.start),
                "duration": str(measure.duration),
                "events": [
                    {
                        "event_id": event.event_id,
                        "source_note_ids": list(event.source_note_ids),
                        "onset": str(event.onset),
                        "absolute_onset": str(event.absolute_onset),
                        "duration": str(event.duration),
                        "pitches": list(event.pitches),
                        "original_pitches": list(event.original_pitches),
                        "voice_stream_id": event.voice_stream_id,
                        "role": event.role.value,
                        "role_candidates": event.role_candidates,
                        "source_staff": event.source_staff,
                        "source_voice": event.source_voice,
                        "assigned_guitar": event.assigned_guitar,
                        "assignment_reason": list(event.assignment_reason),
                        "assignment_score": round(event.assignment_score, 6),
                        "transformations": [
                            transformation_dict(transformation)
                            for transformation in event.transformations
                        ],
                        "generated": event.generated,
                        "generation_type": event.generation_type,
                    }
                    for event in measure.events
                ],
            }
            for measure in ir.measures
        ],
    }
