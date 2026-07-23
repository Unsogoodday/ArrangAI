from __future__ import annotations

import re
from dataclasses import dataclass

from .model import Arrangement, NoteEvent, Role
from .pitch import (
    fold_into_range,
    pitch_from_midi,
    transpose_diatonic,
)


class CommandError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class DoublingCommand:
    role: Role
    destination: int
    source: int | None = None
    degree: int | None = None
    semitones: int | None = None
    direction: int = 1


ORDINALS = {
    "first": 1,
    "1st": 1,
    "second": 2,
    "2nd": 2,
    "third": 3,
    "3rd": 3,
    "fourth": 4,
    "4th": 4,
    "fifth": 5,
    "5th": 5,
    "sixth": 6,
    "6th": 6,
    "seventh": 7,
    "7th": 7,
    "eighth": 8,
    "8th": 8,
}

ROLE_TERMS = {
    Role.MELODY: ("melody", "선율", "멜로디"),
    Role.BASS: ("bass", "베이스", "저음"),
    Role.INNER: ("inner", "inner voice", "내성"),
    Role.HARMONY: ("harmony", "chord", "화음", "코드"),
}


def _part_mentions(text: str) -> list[int]:
    pattern = re.compile(
        r"(?:(first|second|third|fourth|fifth|sixth|seventh|eighth|"
        r"[1-8](?:st|nd|rd|th))\s+guitar)"
        r"|(?:guitar\s*([1-8]))"
        r"|(?:기타\s*([1-8]))"
        r"|(?:제?\s*([1-8])\s*기타)",
        re.IGNORECASE,
    )
    mentions: list[int] = []
    for match in pattern.finditer(text):
        ordinal, *digits = match.groups()
        if ordinal:
            mentions.append(ORDINALS[ordinal.lower()])
        else:
            mentions.append(int(next(digit for digit in digits if digit)))
    return mentions


def _parse_structured(text: str) -> DoublingCommand | None:
    if not text.strip().lower().startswith("double "):
        return None
    values = dict(
        (key.lower(), value.lower())
        for key, value in re.findall(r"(\w+)=([^\s]+)", text)
    )
    if not values:
        return None
    try:
        role = Role(values["role"])
        destination = int(values["to"])
        source = int(values["from"]) if "from" in values else None
    except (KeyError, ValueError) as exc:
        raise CommandError(
            "Structured doubling needs role=<role> and to=<guitar>."
        ) from exc
    interval = values.get("interval", "unison")
    direction = -1 if interval.endswith(":down") else 1
    if interval == "unison":
        return DoublingCommand(role, destination, source, semitones=0)
    parts = interval.split(":")
    if len(parts) < 2 or parts[0] not in {"diatonic", "chromatic"}:
        raise CommandError(
            "interval must be unison, diatonic:<degree>[:up|down], or "
            "chromatic:<semitones>[:up|down]"
        )
    try:
        amount = int(parts[1])
    except ValueError as exc:
        raise CommandError(f"Invalid interval: {interval}") from exc
    if parts[0] == "diatonic":
        return DoublingCommand(
            role, destination, source, degree=amount, direction=direction
        )
    return DoublingCommand(
        role, destination, source, semitones=amount, direction=direction
    )


def parse_command(text: str) -> DoublingCommand:
    structured = _parse_structured(text)
    if structured:
        return structured

    lowered = text.lower()
    if not any(
        term in lowered
        for term in ("double", "doubling", "더블", "겹", "복제")
    ):
        raise CommandError("Only doubling commands are supported in this MVP")

    role = next(
        (
            candidate
            for candidate, terms in ROLE_TERMS.items()
            if any(term in lowered for term in terms)
        ),
        None,
    )
    if role is None:
        raise CommandError("Name a role: melody, bass, inner, or harmony")

    mentions = _part_mentions(lowered)
    if not mentions:
        raise CommandError("Name the destination guitar")
    source = mentions[0] if len(mentions) >= 2 else None
    destination = mentions[-1]

    direction = (
        -1
        if any(term in lowered for term in ("below", "down", "아래", "낮게"))
        else 1
    )
    chromatic_intervals = (
        (("minor third", "단3도"), 3),
        (("major third", "장3도"), 4),
        (("perfect fifth", "완전5도"), 7),
        (("octave", "옥타브", "8도"), 12),
    )
    for terms, semitones in chromatic_intervals:
        if any(term in lowered for term in terms):
            return DoublingCommand(
                role=role,
                source=source,
                destination=destination,
                semitones=semitones,
                direction=direction,
            )

    degree_match = re.search(r"([2-7])\s*도", lowered)
    if degree_match:
        degree = int(degree_match.group(1))
    elif "third" in lowered:
        degree = 3
    elif "sixth" in lowered:
        degree = 6
    else:
        degree = 1
    return DoublingCommand(
        role=role,
        source=source,
        destination=destination,
        degree=degree,
        direction=direction,
    )


def _transpose(
    note: NoteEvent,
    command: DoublingCommand,
    key_fifths: int,
) -> tuple[int, str, int, int, int]:
    if command.semitones is not None:
        displacement = command.semitones * command.direction
        pitch = pitch_from_midi(
            note.midi + displacement, prefer_flats=key_fifths < 0
        )
        return pitch.midi, pitch.step, pitch.alter, pitch.octave, displacement

    degree = command.degree or 1
    pitch = transpose_diatonic(
        note.step,
        note.octave,
        degree,
        command.direction,
        key_fifths,
    )
    return (
        pitch.midi,
        pitch.step,
        pitch.alter,
        pitch.octave,
        pitch.midi - note.midi,
    )


def apply_command(arrangement: Arrangement, text: str) -> Arrangement:
    command = parse_command(text)
    if not 1 <= command.destination <= arrangement.guitar_count:
        raise CommandError(
            f"Destination Guitar {command.destination} does not exist"
        )
    if command.source is not None and not (
        1 <= command.source <= arrangement.guitar_count
    ):
        raise CommandError(f"Source Guitar {command.source} does not exist")

    selected = [
        note
        for note in arrangement.notes
        if note.original_id is None
        and note.role == command.role
        and (
            command.source is None
            or note.assigned_guitar == command.source
        )
    ]
    if not selected:
        raise CommandError(
            f"No {command.role.value} notes matched the requested source"
        )

    measure_by_index = {
        measure.index: measure for measure in arrangement.source.measures
    }
    clones: list[NoteEvent] = []
    range_folds = 0
    for index, note in enumerate(selected, start=1):
        key_fifths = measure_by_index[note.measure_index].key_fifths
        midi, step, alter, octave, interval = _transpose(
            note, command, key_fifths
        )
        folded_midi, fold = fold_into_range(midi, 40, 83)
        if fold:
            range_folds += 1
            octave += fold // 12
        interval_kind = (
            f"chromatic:{command.semitones}"
            if command.semitones is not None
            else f"diatonic:{command.degree}"
        )
        clones.append(
            note.clone(
                id=f"d{len(arrangement.notes) + index:06d}",
                midi=folded_midi,
                step=step,
                alter=alter,
                octave=octave,
                assigned_guitar=command.destination,
                original_id=note.id,
                transformation=(
                    f"double:{interval_kind}:"
                    f"{'up' if command.direction > 0 else 'down'}"
                    f":actual-semitones={interval:+d}"
                ),
            )
        )

    warnings = list(arrangement.warnings)
    if range_folds:
        warnings.append(
            f"Doubling command octave-folded {range_folds} note(s) into range."
        )
    return Arrangement(
        source=arrangement.source,
        guitar_count=arrangement.guitar_count,
        notes=[*arrangement.notes, *clones],
        warnings=warnings,
        commands_applied=[*arrangement.commands_applied, text],
    )
