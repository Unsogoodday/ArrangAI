from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from fractions import Fraction
from statistics import mean

from .model import NoteEvent, Role, Score, VoiceStream


@dataclass(frozen=True, slots=True)
class TrackFeatures:
    track_id: str
    note_count: int
    average_pitch: float
    top_ratio: float
    bottom_ratio: float
    chordal_ratio: float
    melody_score: float
    bass_score: float


def _normalize(value: float, minimum: float, maximum: float) -> float:
    if maximum == minimum:
        return 0.5
    return (value - minimum) / (maximum - minimum)


def _track_features(notes: list[NoteEvent]) -> dict[str, TrackFeatures]:
    by_onset: dict[Fraction, list[NoteEvent]] = defaultdict(list)
    by_track_onset: dict[tuple[str, Fraction], list[NoteEvent]] = defaultdict(list)
    by_track: dict[str, list[NoteEvent]] = defaultdict(list)
    for note in notes:
        by_onset[note.onset].append(note)
        by_track_onset[(note.track_id, note.onset)].append(note)
        by_track[note.track_id].append(note)

    averages = {
        track_id: mean(note.midi for note in track_notes)
        for track_id, track_notes in by_track.items()
    }
    minimum_average = min(averages.values(), default=0)
    maximum_average = max(averages.values(), default=0)

    result: dict[str, TrackFeatures] = {}
    for track_id, track_notes in by_track.items():
        top_count = sum(
            note.midi == max(event.midi for event in by_onset[note.onset])
            for note in track_notes
        )
        bottom_count = sum(
            note.midi == min(event.midi for event in by_onset[note.onset])
            for note in track_notes
        )
        chordal_count = sum(
            len(by_track_onset[(track_id, note.onset)]) > 1
            for note in track_notes
        )
        count = len(track_notes)
        average = averages[track_id]
        pitch_height = _normalize(average, minimum_average, maximum_average)
        top_ratio = top_count / count
        bottom_ratio = bottom_count / count
        chordal_ratio = chordal_count / count
        melody_score = 0.62 * top_ratio + 0.28 * pitch_height + 0.10 * (
            1 - chordal_ratio
        )
        bass_score = 0.62 * bottom_ratio + 0.28 * (
            1 - pitch_height
        ) + 0.10 * (1 - chordal_ratio)
        result[track_id] = TrackFeatures(
            track_id=track_id,
            note_count=count,
            average_pitch=average,
            top_ratio=top_ratio,
            bottom_ratio=bottom_ratio,
            chordal_ratio=chordal_ratio,
            melody_score=melody_score,
            bass_score=bass_score,
        )
    return result


def _probabilities(primary: Role, confidence: float) -> dict[str, float]:
    alternatives = {
        Role.MELODY: (Role.INNER, Role.HARMONY),
        Role.BASS: (Role.INNER, Role.HARMONY),
        Role.INNER: (Role.HARMONY, Role.MELODY),
        Role.HARMONY: (Role.INNER, Role.MELODY),
        Role.UNKNOWN: (Role.INNER, Role.HARMONY),
    }
    remaining = max(0.0, 1.0 - confidence)
    first, second = alternatives[primary]
    return {
        primary.value: confidence,
        first.value: round(remaining * 0.68, 6),
        second.value: round(remaining * 0.32, 6),
    }


def _initial_role_candidates(
    notes: list[NoteEvent],
    features: dict[str, TrackFeatures],
    melody_track: str,
    bass_track: str,
) -> dict[str, dict[str, float]]:
    by_onset: dict[Fraction, list[NoteEvent]] = defaultdict(list)
    by_track_onset: dict[tuple[str, Fraction], list[NoteEvent]] = defaultdict(list)
    for note in notes:
        by_onset[note.onset].append(note)
        by_track_onset[(note.track_id, note.onset)].append(note)

    candidates: dict[str, dict[str, float]] = {}
    for onset, simultaneous in by_onset.items():
        if len(simultaneous) == 1:
            note = simultaneous[0]
            if note.track_id == melody_track:
                candidates[note.id] = _probabilities(Role.MELODY, 0.80)
            elif note.track_id == bass_track:
                candidates[note.id] = _probabilities(Role.BASS, 0.80)
            elif features[note.track_id].chordal_ratio >= 0.45:
                candidates[note.id] = _probabilities(Role.HARMONY, 0.60)
            else:
                candidates[note.id] = _probabilities(Role.INNER, 0.60)
            continue

        melody_track_notes = [
            note for note in simultaneous if note.track_id == melody_track
        ]
        bass_track_notes = [
            note for note in simultaneous if note.track_id == bass_track
        ]
        melody_pool = melody_track_notes or simultaneous
        melody_note = max(
            melody_pool,
            key=lambda note: (
                note.midi,
                note.track_id == melody_track,
                note.duration,
                note.id,
            ),
        )
        candidates[melody_note.id] = _probabilities(
            Role.MELODY,
            0.96 if melody_note.track_id == melody_track else 0.84,
        )

        bass_note: NoteEvent | None = None
        if bass_track_notes:
            bass_note = min(
                bass_track_notes,
                key=lambda note: (note.midi, -note.duration, note.id),
            )
        elif melody_track == bass_track:
            bass_note = min(
                simultaneous,
                key=lambda note: (note.midi, -note.duration, note.id),
            )
        if bass_note is not None and bass_note.id != melody_note.id:
            candidates[bass_note.id] = _probabilities(
                Role.BASS,
                0.96 if bass_note.track_id == bass_track else 0.84,
            )

        for note in simultaneous:
            if note.id in candidates:
                continue
            chordal = (
                len(by_track_onset[(note.track_id, onset)]) > 1
                or features[note.track_id].chordal_ratio >= 0.45
            )
            candidates[note.id] = _probabilities(
                Role.HARMONY if chordal else Role.INNER,
                0.76 if chordal else 0.68,
            )
    return candidates


def _primary_role(probabilities: dict[str, float]) -> Role:
    return Role(
        max(
            probabilities.items(),
            key=lambda item: (item[1], item[0]),
        )[0]
    )


def _stream_match_cost(
    stream_notes: list[NoteEvent],
    note: NoteEvent,
    initial_candidates: dict[str, dict[str, float]],
) -> float | None:
    previous = stream_notes[-1]
    if note.onset < previous.end:
        return None
    gap = note.onset - previous.end
    if gap > 16:
        return None

    pitch_cost = min(abs(note.midi - previous.midi), 36) * 0.24
    gap_cost = min(float(gap), 8.0) * 0.55
    source_cost = 0.0
    if note.source_part != previous.source_part:
        source_cost += 4.0
    if note.staff != previous.staff:
        source_cost += 2.0
    if note.voice != previous.voice:
        source_cost += 1.0
    if note.track_id == previous.track_id:
        source_cost -= 1.5

    previous_role = _primary_role(initial_candidates[previous.id])
    current_role = _primary_role(initial_candidates[note.id])
    if previous_role == current_role:
        role_cost = -1.5
    elif {previous_role, current_role} == {Role.MELODY, Role.BASS}:
        role_cost = 6.0
    elif Role.MELODY in {previous_role, current_role}:
        role_cost = 3.5
    elif Role.BASS in {previous_role, current_role}:
        role_cost = 3.0
    else:
        role_cost = 0.8

    tie_bonus = (
        -5.0
        if note.tie_stop
        and previous.tie_start
        and note.midi == previous.midi
        else 0.0
    )
    reentry_cost = 1.5 if gap >= 4 else 0.0
    return pitch_cost + gap_cost + source_cost + role_cost + tie_bonus + reentry_cost


def _trace_streams(
    notes: list[NoteEvent],
    initial_candidates: dict[str, dict[str, float]],
) -> list[list[NoteEvent]]:
    by_onset: dict[Fraction, list[NoteEvent]] = defaultdict(list)
    for note in notes:
        by_onset[note.onset].append(note)

    streams: list[list[NoteEvent]] = []
    for onset in sorted(by_onset):
        current = sorted(
            by_onset[onset],
            key=lambda note: (
                -initial_candidates[note.id].get(Role.MELODY.value, 0.0),
                -note.midi,
                note.track_id,
                note.id,
            ),
        )
        candidates: list[tuple[float, int, str, NoteEvent]] = []
        for stream_index, stream_notes in enumerate(streams):
            for note in current:
                cost = _stream_match_cost(
                    stream_notes, note, initial_candidates
                )
                if cost is not None and cost <= 9.0:
                    candidates.append((cost, stream_index, note.id, note))

        used_streams: set[int] = set()
        used_notes: set[str] = set()
        for _cost, stream_index, note_id, note in sorted(candidates):
            if stream_index in used_streams or note_id in used_notes:
                continue
            streams[stream_index].append(note)
            used_streams.add(stream_index)
            used_notes.add(note_id)

        for note in current:
            if note.id not in used_notes:
                streams.append([note])
    return streams


def _aggregate_candidates(
    stream_notes: list[NoteEvent],
    initial_candidates: dict[str, dict[str, float]],
) -> dict[str, float]:
    totals: dict[str, float] = defaultdict(float)
    duration_total = sum(
        (float(note.duration) for note in stream_notes), start=0.0
    )
    if duration_total <= 0:
        duration_total = float(len(stream_notes))
    for note in stream_notes:
        weight = max(float(note.duration), 0.125)
        for role, probability in initial_candidates[note.id].items():
            totals[role] += probability * weight
    normalized = {
        role: value / sum(totals.values()) for role, value in totals.items()
    }
    return dict(
        sorted(
            ((role, round(value, 6)) for role, value in normalized.items()),
            key=lambda item: (-item[1], item[0]),
        )
    )


def _dominant(values: list[str]) -> str:
    counts = Counter(values)
    return min(
        (value for value, count in counts.items() if count == max(counts.values())),
        default="1",
    )


def analyze_voices(score: Score) -> Score:
    """Trace continuous streams, then assign one stable role per stream."""

    if not score.notes:
        return replace(score, notes=[], voice_streams=[])
    features = _track_features(score.notes)
    melody_track = max(
        features.values(), key=lambda feature: feature.melody_score
    ).track_id
    bass_track = max(
        features.values(), key=lambda feature: feature.bass_score
    ).track_id
    initial_candidates = _initial_role_candidates(
        score.notes, features, melody_track, bass_track
    )
    traced = _trace_streams(score.notes, initial_candidates)

    note_updates: dict[str, tuple[str, Role, float, dict[str, float]]] = {}
    voice_streams: list[VoiceStream] = []
    for index, stream_notes in enumerate(traced, start=1):
        stream_id = f"voice_{index:02d}"
        probabilities = _aggregate_candidates(stream_notes, initial_candidates)
        role = _primary_role(probabilities)
        confidence = probabilities[role.value]
        ordered = sorted(stream_notes, key=lambda note: (note.onset, note.id))
        reasons: list[str] = []
        if len({note.staff for note in ordered}) > 1:
            reasons.append("staff_transfer")
        if any(
            current.onset - previous.end >= 4
            for previous, current in zip(ordered, ordered[1:])
        ):
            reasons.append("long_rest_reentry")
        for note in ordered:
            note_updates[note.id] = (
                stream_id,
                role,
                confidence,
                probabilities,
            )
        voice_streams.append(
            VoiceStream(
                voice_stream_id=stream_id,
                role=role,
                staff=_dominant([note.staff for note in ordered]),
                source_voice=_dominant([note.voice for note in ordered]),
                source_parts=tuple(
                    sorted({note.source_part for note in ordered})
                ),
                start_measure=ordered[0].measure_number,
                end_measure=ordered[-1].measure_number,
                note_ids=tuple(note.id for note in ordered),
                confidence=round(confidence, 6),
                role_candidates=probabilities,
                average_pitch=round(
                    mean(note.midi for note in ordered), 3
                ),
                boundary_reasons=tuple(reasons),
            )
        )

    analyzed_notes = []
    for note in score.notes:
        stream_id, role, confidence, probabilities = note_updates[note.id]
        analyzed_notes.append(
            note.clone(
                voice_stream_id=stream_id,
                role=role,
                confidence=confidence,
                role_candidates=dict(probabilities),
            )
        )
    metadata = dict(score.metadata)
    metadata["analysis"] = {
        "melody_track": melody_track,
        "bass_track": bass_track,
        "voice_stream_count": len(voice_streams),
        "tracks": {
            track_id: {
                "note_count": feature.note_count,
                "average_pitch": round(feature.average_pitch, 3),
                "top_ratio": round(feature.top_ratio, 3),
                "bottom_ratio": round(feature.bottom_ratio, 3),
                "chordal_ratio": round(feature.chordal_ratio, 3),
                "melody_score": round(feature.melody_score, 3),
                "bass_score": round(feature.bass_score, 3),
            }
            for track_id, feature in features.items()
        },
    }
    return replace(
        score,
        notes=analyzed_notes,
        voice_streams=voice_streams,
        metadata=metadata,
    )


def role_counts(score: Score) -> dict[str, int]:
    counts = Counter(note.role.value for note in score.notes)
    return {role.value: counts.get(role.value, 0) for role in Role}
