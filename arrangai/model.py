from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import StrEnum
from fractions import Fraction
from typing import Any


class Role(StrEnum):
    MELODY = "melody"
    BASS = "bass"
    INNER = "inner"
    HARMONY = "harmony"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Transformation:
    type: str
    reason: str
    command_id: str | None = None
    semitones: int | None = None
    from_guitar: int | None = None
    to_guitar: int | None = None
    before_pitch: str | None = None
    after_pitch: str | None = None


@dataclass(frozen=True, slots=True)
class CommandChange:
    event_id: str
    change_type: str
    before_guitar: int | None = None
    after_guitar: int | None = None
    before_pitch: str | None = None
    after_pitch: str | None = None


@dataclass(frozen=True, slots=True)
class CommandDiff:
    command_id: str
    original_text: str
    parsed_command: dict[str, Any]
    affected_event_count: int
    warnings: tuple[str, ...] = ()
    changes: tuple[CommandChange, ...] = ()


@dataclass(slots=True)
class Measure:
    index: int
    number: str
    start: Fraction
    duration: Fraction
    beats: int = 4
    beat_type: int = 4
    key_fifths: int = 0
    implicit: bool = False


@dataclass(slots=True)
class NoteEvent:
    id: str
    measure_index: int
    measure_number: str
    onset: Fraction
    duration: Fraction
    midi: int
    step: str
    alter: int
    octave: int
    source_part: str
    source_part_name: str
    staff: str
    voice: str
    role: Role = Role.UNKNOWN
    confidence: float = 0.0
    role_candidates: dict[str, float] = field(default_factory=dict)
    voice_stream_id: str | None = None
    assigned_guitar: int | None = None
    assignment_reason: tuple[str, ...] = ()
    assignment_score: float = 0.0
    original_id: str | None = None
    transformation: str | None = None
    transformations: tuple[Transformation, ...] = ()
    source_note_id: str | None = None
    source_event_ids: tuple[str, ...] = ()
    original_onset: Fraction | None = None
    original_duration: Fraction | None = None
    original_midi: int | None = None
    generated: bool = False
    generation_type: str | None = None
    tie_start: bool = False
    tie_stop: bool = False

    @property
    def end(self) -> Fraction:
        return self.onset + self.duration

    @property
    def track_id(self) -> str:
        return f"{self.source_part}:{self.staff}:{self.voice}"

    @property
    def pitch_name(self) -> str:
        accidental = "#" * max(0, self.alter) + "b" * max(0, -self.alter)
        return f"{self.step}{accidental}{self.octave}"

    def clone(self, **changes: Any) -> "NoteEvent":
        return replace(self, **changes)


@dataclass(frozen=True, slots=True)
class VoiceStream:
    voice_stream_id: str
    role: Role
    staff: str
    source_voice: str
    source_parts: tuple[str, ...]
    start_measure: str
    end_measure: str
    note_ids: tuple[str, ...]
    confidence: float
    role_candidates: dict[str, float]
    average_pitch: float
    boundary_reasons: tuple[str, ...] = ()


@dataclass(slots=True)
class Score:
    title: str
    composer: str | None
    measures: list[Measure]
    notes: list[NoteEvent]
    voice_streams: list[VoiceStream] = field(default_factory=list)
    source_path: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def duration(self) -> Fraction:
        if not self.measures:
            return Fraction(0)
        last = self.measures[-1]
        return last.start + last.duration


@dataclass(slots=True)
class Arrangement:
    source: Score
    guitar_count: int
    notes: list[NoteEvent]
    warnings: list[str] = field(default_factory=list)
    commands_applied: list[str] = field(default_factory=list)
    command_history: list[CommandDiff] = field(default_factory=list)

    @property
    def events(self) -> list[NoteEvent]:
        """Arrangement IR events; kept as an alias for legacy ``notes`` callers."""

        return self.notes

    def notes_for_guitar(self, guitar: int) -> list[NoteEvent]:
        return sorted(
            (note for note in self.notes if note.assigned_guitar == guitar),
            key=lambda note: (note.onset, -note.midi, note.id),
        )
