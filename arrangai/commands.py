from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TypeAlias

from .model import (
    Arrangement,
    CommandChange,
    CommandDiff,
    NoteEvent,
    Role,
    Transformation,
)
from .pitch import fold_into_range, pitch_from_midi, transpose_diatonic


class CommandError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class CommandScope:
    start_measure: int | None = None
    end_measure: int | None = None
    guitars: tuple[int, ...] = ()
    roles: tuple[Role, ...] = ()
    voice_streams: tuple[str, ...] = ()

    def contains(self, note: NoteEvent) -> bool:
        measure = note.measure_index + 1
        if self.start_measure is not None and measure < self.start_measure:
            return False
        if self.end_measure is not None and measure > self.end_measure:
            return False
        if self.guitars and note.assigned_guitar not in self.guitars:
            return False
        if self.roles and note.role not in self.roles:
            return False
        if self.voice_streams and note.voice_stream_id not in self.voice_streams:
            return False
        return True


@dataclass(frozen=True, slots=True)
class AssignCommand:
    destination: int
    role: Role | None = None
    voice_stream_id: str | None = None
    scope: CommandScope = CommandScope()
    original_text: str = ""


@dataclass(frozen=True, slots=True)
class MoveCommand:
    destination: int
    source: int | None = None
    role: Role | None = None
    voice_stream_id: str | None = None
    scope: CommandScope = CommandScope()
    original_text: str = ""


@dataclass(frozen=True, slots=True)
class DoubleCommand:
    role: Role | None
    destination: int
    source: int | None = None
    voice_stream_id: str | None = None
    degree: int | None = None
    semitones: int | None = None
    direction: int = 1
    scope: CommandScope = CommandScope()
    original_text: str = ""


@dataclass(frozen=True, slots=True)
class TransposeCommand:
    guitar: int
    degree: int | None = None
    semitones: int | None = None
    direction: int = 1
    role: Role | None = None
    voice_stream_id: str | None = None
    scope: CommandScope = CommandScope()
    original_text: str = ""


Command: TypeAlias = AssignCommand | MoveCommand | DoubleCommand | TransposeCommand
# Backwards-compatible public name from the initial MVP.
DoublingCommand = DoubleCommand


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
    Role.INNER: ("inner voice", "inner", "내성"),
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


def _role_in_text(text: str) -> Role | None:
    return next(
        (
            candidate
            for candidate, terms in ROLE_TERMS.items()
            if any(term in text for term in terms)
        ),
        None,
    )


def _measure_scope(value: str | None) -> CommandScope:
    if value is None or value.lower() in {"all", "entire", "전체"}:
        return CommandScope()
    match = re.fullmatch(r"(\d+)(?:\s*[-–—:]\s*(\d+))?", value)
    if not match:
        raise CommandError(
            "measures must be all, a number, or a range such as 17-24"
        )
    start = int(match.group(1))
    end = int(match.group(2) or start)
    if start < 1 or end < start:
        raise CommandError(f"Invalid measure range: {value}")
    return CommandScope(start_measure=start, end_measure=end)


def _natural_measure_scope(text: str) -> CommandScope:
    range_patterns = (
        r"(\d+)\s*[–—-]\s*(\d+)\s*마디",
        r"(\d+)\s*마디부터\s*(\d+)\s*마디까지",
        r"measures?\s*(\d+)\s*(?:to|[-–—])\s*(\d+)",
    )
    for pattern in range_patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return _measure_scope(f"{match.group(1)}-{match.group(2)}")
    single = re.search(r"(\d+)\s*마디", text)
    if single:
        return _measure_scope(single.group(1))
    if any(
        term in text.lower()
        for term in ("전체 곡", "모든 마디", "entire piece", "all measures")
    ):
        return CommandScope()
    if "후반부" in text or "전반부" in text:
        raise CommandError(
            "전반부/후반부는 경계가 모호합니다. measures=17-32처럼 "
            "마디 범위를 명시하세요."
        )
    return CommandScope()


def _parse_interval(value: str) -> tuple[int | None, int | None, int]:
    lowered = value.lower()
    if lowered == "unison":
        return None, 0, 1
    parts = lowered.split(":")
    if (
        len(parts) < 2
        or len(parts) > 3
        or parts[0] not in {"diatonic", "chromatic"}
    ):
        raise CommandError(
            "interval must be unison, diatonic:<degree>[:up|down], or "
            "chromatic:<semitones>[:up|down]"
        )
    try:
        amount = int(parts[1])
    except ValueError as exc:
        raise CommandError(f"Invalid interval: {value}") from exc
    if len(parts) >= 3 and parts[2] not in {"up", "down"}:
        raise CommandError(f"Invalid interval direction: {parts[2]}")
    direction = -1 if len(parts) >= 3 and parts[2] == "down" else 1
    if parts[0] == "diatonic":
        return amount, None, direction
    return None, amount, direction


def _natural_interval(text: str) -> tuple[int | None, int | None, int]:
    lowered = text.lower()
    direction = (
        -1
        if any(term in lowered for term in ("below", "down", "아래", "내려", "낮게"))
        else 1
    )
    intervals = (
        (("minor third", "단3도"), (None, 3)),
        (("major third", "장3도"), (None, 4)),
        (("perfect fifth", "완전5도"), (None, 7)),
        (("octave", "옥타브", "8도"), (None, 12)),
    )
    for terms, (degree, semitones) in intervals:
        if any(term in lowered for term in terms):
            return degree, semitones, direction
    degree_match = re.search(r"([2-7])\s*도", lowered)
    if degree_match:
        return int(degree_match.group(1)), None, direction
    if "third" in lowered:
        return 3, None, direction
    if "sixth" in lowered:
        return 6, None, direction
    return 1, None, direction


def _structured_values(text: str) -> tuple[str, dict[str, str]]:
    stripped = text.strip()
    action_match = re.match(r"([A-Za-z]+)\b", stripped)
    if not action_match:
        raise CommandError("A structured command must start with an action")
    action = action_match.group(1).lower()
    values = {
        key.lower(): value
        for key, value in re.findall(r"(\w+)=([^\s]+)", stripped)
    }
    return action, values


def _selector(values: dict[str, str]) -> tuple[Role | None, str | None]:
    role: Role | None = None
    if "role" in values:
        try:
            role = Role(values["role"].lower())
        except ValueError as exc:
            raise CommandError(f"Unknown role: {values['role']}") from exc
    voice_stream = values.get("voice_stream") or values.get("stream")
    if role is None and voice_stream is None:
        raise CommandError("Specify role=<role> or voice_stream=<id>")
    return role, voice_stream


def _parse_structured(text: str) -> Command | None:
    action_match = re.match(r"\s*([A-Za-z]+)\b", text)
    if action_match is None or "=" not in text:
        return None
    action, values = _structured_values(text)
    if not values:
        return None
    if action == "alternate":
        raise CommandError("alternate is reserved for Phase 2")
    if action not in {"assign", "move", "double", "transpose"}:
        return None

    scope = _measure_scope(values.get("measures"))
    if action == "transpose":
        try:
            guitar = int(values["guitar"])
        except (KeyError, ValueError) as exc:
            raise CommandError("transpose needs guitar=<number>") from exc
        degree, semitones, direction = _parse_interval(
            values.get("interval", "unison")
        )
        try:
            role = Role(values["role"]) if "role" in values else None
        except ValueError as exc:
            raise CommandError(f"Unknown role: {values['role']}") from exc
        return TransposeCommand(
            guitar=guitar,
            degree=degree,
            semitones=semitones,
            direction=direction,
            role=role,
            voice_stream_id=values.get("voice_stream") or values.get("stream"),
            scope=scope,
            original_text=text,
        )

    role, voice_stream = _selector(values)
    try:
        destination = int(values["to"])
    except (KeyError, ValueError) as exc:
        raise CommandError(f"{action} needs to=<guitar>") from exc
    try:
        source = int(values["from"]) if "from" in values else None
    except ValueError as exc:
        raise CommandError(f"Invalid source guitar: {values['from']}") from exc
    if action == "assign":
        return AssignCommand(
            destination=destination,
            role=role,
            voice_stream_id=voice_stream,
            scope=scope,
            original_text=text,
        )
    if action == "move":
        return MoveCommand(
            destination=destination,
            source=source,
            role=role,
            voice_stream_id=voice_stream,
            scope=scope,
            original_text=text,
        )
    degree, semitones, direction = _parse_interval(
        values.get("interval", "unison")
    )
    return DoubleCommand(
        role=role,
        destination=destination,
        source=source,
        voice_stream_id=voice_stream,
        degree=degree,
        semitones=semitones,
        direction=direction,
        scope=scope,
        original_text=text,
    )


def parse_command(text: str) -> Command:
    """Parse strict structured syntax first, then conservative natural language."""

    structured = _parse_structured(text)
    if structured is not None:
        return structured

    lowered = text.lower()
    if any(term in lowered for term in ("근음", "root reinforcement", "root note")):
        raise CommandError("root reinforcement is reserved for Phase 2")
    if any(term in lowered for term in ("번갈아", "교대로", "alternate")):
        raise CommandError("alternation is reserved for Phase 2")

    scope = _natural_measure_scope(text)
    role = _role_in_text(lowered)
    stream_match = re.search(
        r"(?<![A-Za-z0-9_])(voice_\d+)(?![A-Za-z0-9_])",
        lowered,
    )
    voice_stream = stream_match.group(0) if stream_match else None
    mentions = _part_mentions(lowered)

    if any(
        term in lowered
        for term in ("double", "doubling", "더블", "겹", "복제")
    ):
        if role is None and voice_stream is None:
            raise CommandError("Name a role or voice stream to double")
        if not mentions:
            raise CommandError("Name the destination guitar")
        degree, semitones, direction = _natural_interval(lowered)
        return DoubleCommand(
            role=role,
            source=mentions[0] if len(mentions) >= 2 else None,
            destination=mentions[-1],
            voice_stream_id=voice_stream,
            degree=degree,
            semitones=semitones,
            direction=direction,
            scope=scope,
            original_text=text,
        )

    if any(
        term in lowered
        for term in ("move", "transfer", "넘겨", "이동", "옮겨")
    ):
        if role is None and voice_stream is None:
            raise CommandError("Name a role or voice stream to move")
        if not mentions:
            raise CommandError("Name the destination guitar")
        return MoveCommand(
            destination=mentions[-1],
            source=mentions[0] if len(mentions) >= 2 else None,
            role=role,
            voice_stream_id=voice_stream,
            scope=scope,
            original_text=text,
        )

    if any(
        term in lowered
        for term in ("transpose", "octave", "옥타브", "내려", "올려")
    ):
        if not mentions:
            raise CommandError("Name the guitar to transpose")
        degree, semitones, direction = _natural_interval(lowered)
        return TransposeCommand(
            guitar=mentions[0],
            degree=degree,
            semitones=semitones,
            direction=direction,
            role=role,
            voice_stream_id=voice_stream,
            scope=scope,
            original_text=text,
        )

    if any(term in lowered for term in ("assign", "배정")):
        if role is None and voice_stream is None:
            raise CommandError("Name a role or voice stream to assign")
        if not mentions:
            raise CommandError("Name the destination guitar")
        return AssignCommand(
            destination=mentions[-1],
            role=role,
            voice_stream_id=voice_stream,
            scope=scope,
            original_text=text,
        )
    raise CommandError(
        "Could not interpret the command. Use assign, move, double, or transpose "
        "structured syntax."
    )


def command_dict(command: Command) -> dict[str, object]:
    if isinstance(command, AssignCommand):
        result: dict[str, object] = {
            "action": "assign",
            "to": command.destination,
        }
    elif isinstance(command, MoveCommand):
        result = {
            "action": "move",
            "from": command.source,
            "to": command.destination,
        }
    elif isinstance(command, DoubleCommand):
        result = {
            "action": "double",
            "from": command.source,
            "to": command.destination,
            "interval": (
                f"chromatic:{command.semitones}"
                if command.semitones is not None
                else f"diatonic:{command.degree or 1}"
            ),
            "direction": "up" if command.direction > 0 else "down",
        }
    else:
        result = {
            "action": "transpose",
            "guitar": command.guitar,
            "interval": (
                f"chromatic:{command.semitones}"
                if command.semitones is not None
                else f"diatonic:{command.degree or 1}"
            ),
            "direction": "up" if command.direction > 0 else "down",
        }
    role = command.role
    stream = command.voice_stream_id
    if role is not None:
        result["role"] = role.value
    if stream is not None:
        result["voice_stream_id"] = stream
    effective_guitars = list(command.scope.guitars)
    if isinstance(command, TransposeCommand):
        effective_guitars.append(command.guitar)
    else:
        if getattr(command, "source", None) is not None:
            effective_guitars.append(getattr(command, "source"))
        effective_guitars.append(command.destination)
    effective_roles = [role.value for role in command.scope.roles]
    if command.role is not None:
        effective_roles.append(command.role.value)
    effective_streams = list(command.scope.voice_streams)
    if command.voice_stream_id is not None:
        effective_streams.append(command.voice_stream_id)
    result["scope"] = {
        "measures": (
            [command.scope.start_measure, command.scope.end_measure]
            if command.scope.start_measure is not None
            else "all"
        ),
        "guitars": sorted(set(effective_guitars)),
        "roles": sorted(set(effective_roles)),
        "voice_streams": sorted(set(effective_streams)),
    }
    return result


def _matches_selector(
    note: NoteEvent,
    command: Command,
    *,
    include_generated: bool = True,
) -> bool:
    if not include_generated and note.generated:
        return False
    if not command.scope.contains(note):
        return False
    if command.role is not None and note.role != command.role:
        return False
    if (
        command.voice_stream_id is not None
        and note.voice_stream_id != command.voice_stream_id
    ):
        return False
    return True


def _transpose(
    note: NoteEvent,
    degree: int | None,
    semitones: int | None,
    direction: int,
    key_fifths: int,
) -> tuple[int, str, int, int, int]:
    if semitones is not None:
        displacement = semitones * direction
        pitch = pitch_from_midi(
            note.midi + displacement, prefer_flats=key_fifths < 0
        )
        return pitch.midi, pitch.step, pitch.alter, pitch.octave, displacement
    generic_interval = degree or 1
    pitch = transpose_diatonic(
        note.step,
        note.octave,
        generic_interval,
        direction,
        key_fifths,
    )
    return (
        pitch.midi,
        pitch.step,
        pitch.alter,
        pitch.octave,
        pitch.midi - note.midi,
    )


def _validate_guitar(guitar: int | None, arrangement: Arrangement) -> None:
    if guitar is not None and not 1 <= guitar <= arrangement.guitar_count:
        raise CommandError(f"Guitar {guitar} does not exist")


def _history_result(
    arrangement: Arrangement,
    command: Command,
    command_id: str,
    notes: list[NoteEvent],
    changes: list[CommandChange],
    warnings: list[str],
) -> Arrangement:
    text = command.original_text or str(command_dict(command))
    return Arrangement(
        source=arrangement.source,
        guitar_count=arrangement.guitar_count,
        notes=notes,
        warnings=[*arrangement.warnings, *warnings],
        commands_applied=[*arrangement.commands_applied, text],
        command_history=[
            *arrangement.command_history,
            CommandDiff(
                command_id=command_id,
                original_text=text,
                parsed_command=command_dict(command),
                affected_event_count=len(changes),
                warnings=tuple(warnings),
                changes=tuple(changes),
            ),
        ],
    )


def apply_command(
    arrangement: Arrangement,
    command: Command | str,
) -> Arrangement:
    """Apply one immutable command without changing source onset or duration."""

    parsed = parse_command(command) if isinstance(command, str) else command
    command_id = f"cmd_{len(arrangement.command_history) + 1:04d}"
    parsed_dict = command_dict(parsed)
    duplicate = any(
        history.parsed_command == parsed_dict
        for history in arrangement.command_history
    )
    if duplicate:
        return _history_result(
            arrangement,
            parsed,
            command_id,
            list(arrangement.notes),
            [],
            ["duplicate_command_skipped"],
        )

    if isinstance(parsed, TransposeCommand):
        _validate_guitar(parsed.guitar, arrangement)
    else:
        _validate_guitar(parsed.destination, arrangement)
        _validate_guitar(getattr(parsed, "source", None), arrangement)

    measure_by_index = {
        measure.index: measure for measure in arrangement.source.measures
    }
    changes: list[CommandChange] = []
    warnings: list[str] = []

    if isinstance(parsed, (AssignCommand, MoveCommand)):
        updated: list[NoteEvent] = []
        for note in arrangement.notes:
            matches = _matches_selector(note, parsed)
            if isinstance(parsed, MoveCommand) and parsed.source is not None:
                matches = matches and note.assigned_guitar == parsed.source
            if not matches or note.assigned_guitar == parsed.destination:
                updated.append(note)
                continue
            change_type = (
                "manual_move"
                if isinstance(parsed, MoveCommand)
                else "manual_assign"
            )
            transformation = Transformation(
                type=change_type,
                reason="user_command",
                command_id=command_id,
                from_guitar=note.assigned_guitar,
                to_guitar=parsed.destination,
            )
            changes.append(
                CommandChange(
                    event_id=note.id,
                    change_type=change_type,
                    before_guitar=note.assigned_guitar,
                    after_guitar=parsed.destination,
                )
            )
            updated.append(
                note.clone(
                    assigned_guitar=parsed.destination,
                    assignment_reason=("user_command",),
                    assignment_score=1.0,
                    transformation=change_type,
                    transformations=(*note.transformations, transformation),
                )
            )
        if not changes:
            raise CommandError("No events matched the command scope")
        return _history_result(
            arrangement, parsed, command_id, updated, changes, warnings
        )

    if isinstance(parsed, DoubleCommand):
        selected = [
            note
            for note in arrangement.notes
            if _matches_selector(note, parsed, include_generated=False)
            and (parsed.source is None or note.assigned_guitar == parsed.source)
        ]
        if not selected:
            raise CommandError("No events matched the doubling scope")
        clones: list[NoteEvent] = []
        for index, note in enumerate(selected, start=1):
            key_fifths = measure_by_index[note.measure_index].key_fifths
            midi, step, alter, octave, interval = _transpose(
                note,
                parsed.degree,
                parsed.semitones,
                parsed.direction,
                key_fifths,
            )
            folded_midi, fold = fold_into_range(midi, 40, 83)
            if fold:
                octave += fold // 12
                warnings.append(
                    f"{note.id}: doubled pitch octave-folded {fold:+d}"
                )
            generated_id = f"gen-{command_id}-{index:04d}"
            interval_kind = (
                f"chromatic:{parsed.semitones}"
                if parsed.semitones is not None
                else f"diatonic:{parsed.degree or 1}"
            )
            transformation = Transformation(
                type="doubling",
                reason="user_command",
                command_id=command_id,
                semitones=interval + fold,
                from_guitar=note.assigned_guitar,
                to_guitar=parsed.destination,
                before_pitch=note.pitch_name,
                after_pitch=note.clone(
                    step=step,
                    alter=alter,
                    octave=octave,
                    midi=folded_midi,
                ).pitch_name,
            )
            clone = note.clone(
                id=generated_id,
                midi=folded_midi,
                step=step,
                alter=alter,
                octave=octave,
                assigned_guitar=parsed.destination,
                assignment_reason=("user_command_doubling",),
                assignment_score=1.0,
                original_id=note.id,
                source_note_id=None,
                source_event_ids=(note.id,),
                original_midi=note.midi,
                generated=True,
                generation_type="doubling",
                voice_stream_id=(
                    f"{note.voice_stream_id}_double_g{parsed.destination}"
                    if note.voice_stream_id
                    else None
                ),
                transformation=(
                    f"double:{interval_kind}:"
                    f"{'up' if parsed.direction > 0 else 'down'}"
                    f":actual-semitones={interval + fold:+d}"
                ),
                transformations=(*note.transformations, transformation),
            )
            clones.append(clone)
            changes.append(
                CommandChange(
                    event_id=generated_id,
                    change_type="generated_doubling",
                    before_guitar=note.assigned_guitar,
                    after_guitar=parsed.destination,
                    before_pitch=note.pitch_name,
                    after_pitch=clone.pitch_name,
                )
            )
        return _history_result(
            arrangement,
            parsed,
            command_id,
            [*arrangement.notes, *clones],
            changes,
            warnings,
        )

    updated = []
    for note in arrangement.notes:
        if (
            note.assigned_guitar != parsed.guitar
            or not _matches_selector(note, parsed)
        ):
            updated.append(note)
            continue
        key_fifths = measure_by_index[note.measure_index].key_fifths
        midi, step, alter, octave, interval = _transpose(
            note,
            parsed.degree,
            parsed.semitones,
            parsed.direction,
            key_fifths,
        )
        transformed = note.clone(
            midi=midi,
            step=step,
            alter=alter,
            octave=octave,
        )
        transformation = Transformation(
            type="manual_transpose",
            reason="user_command",
            command_id=command_id,
            semitones=interval,
            from_guitar=note.assigned_guitar,
            to_guitar=note.assigned_guitar,
            before_pitch=note.pitch_name,
            after_pitch=transformed.pitch_name,
        )
        changes.append(
            CommandChange(
                event_id=note.id,
                change_type="manual_transpose",
                before_guitar=note.assigned_guitar,
                after_guitar=note.assigned_guitar,
                before_pitch=note.pitch_name,
                after_pitch=transformed.pitch_name,
            )
        )
        if not 40 <= midi <= 83:
            warnings.append(
                f"{note.id}: explicit transpose produced out-of-range "
                f"{transformed.pitch_name}"
            )
        updated.append(
            transformed.clone(
                transformation=f"transpose:{interval:+d}",
                transformations=(*note.transformations, transformation),
            )
        )
    if not changes:
        raise CommandError("No events matched the transpose scope")
    return _history_result(
        arrangement, parsed, command_id, updated, changes, warnings
    )
