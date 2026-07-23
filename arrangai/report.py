from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from .analyze import role_counts
from .ir import build_ir, ir_dict, transformation_dict
from .model import Arrangement, CommandChange, CommandDiff, Score, VoiceStream
from .validation import validate_arrangement, validation_dict


def _voice_stream_dict(stream: VoiceStream) -> dict[str, object]:
    return {
        "voice_stream_id": stream.voice_stream_id,
        "role": stream.role.value,
        "staff": stream.staff,
        "source_voice": stream.source_voice,
        "source_parts": list(stream.source_parts),
        "start_measure": stream.start_measure,
        "end_measure": stream.end_measure,
        "notes": list(stream.note_ids),
        "note_count": len(stream.note_ids),
        "confidence": round(stream.confidence, 6),
        "role_candidates": stream.role_candidates,
        "average_pitch_midi": stream.average_pitch,
        "boundary_reasons": list(stream.boundary_reasons),
    }


def score_report(score: Score) -> dict[str, object]:
    return {
        "title": score.title,
        "composer": score.composer,
        "source": score.source_path,
        "measure_count": len(score.measures),
        "note_count": len(score.notes),
        "duration_quarters": str(score.duration),
        "role_counts": role_counts(score),
        "voice_streams": [
            _voice_stream_dict(stream) for stream in score.voice_streams
        ],
        "analysis": score.metadata.get("analysis", {}),
    }


def analysis_report(score: Score) -> dict[str, object]:
    report = score_report(score)
    report["arrangement_ir"] = ir_dict(build_ir(score))
    return report


def _change_dict(change: CommandChange) -> dict[str, object]:
    result: dict[str, object] = {
        "event_id": change.event_id,
        "change_type": change.change_type,
    }
    optional = {
        "before_guitar": change.before_guitar,
        "after_guitar": change.after_guitar,
        "before_pitch": change.before_pitch,
        "after_pitch": change.after_pitch,
    }
    result.update({key: value for key, value in optional.items() if value is not None})
    return result


def _command_diff_dict(diff: CommandDiff) -> dict[str, object]:
    return {
        "command_id": diff.command_id,
        "original_text": diff.original_text,
        "parsed_command": diff.parsed_command,
        "affected_event_count": diff.affected_event_count,
        "warnings": list(diff.warnings),
        "changes": [_change_dict(change) for change in diff.changes],
    }


def arrangement_report(arrangement: Arrangement) -> dict[str, object]:
    assignment_counts = Counter(
        note.assigned_guitar for note in arrangement.notes
    )
    validation = validate_arrangement(arrangement)
    return {
        "schema_version": "1.0",
        "source": score_report(arrangement.source),
        "guitar_count": arrangement.guitar_count,
        "assignment_counts": {
            f"guitar_{guitar}": assignment_counts[guitar]
            for guitar in range(1, arrangement.guitar_count + 1)
        },
        "commands_applied": arrangement.commands_applied,
        "command_history": [
            _command_diff_dict(diff) for diff in arrangement.command_history
        ],
        "warnings": arrangement.warnings,
        "validation": validation_dict(validation),
        "arrangement_ir": ir_dict(
            build_ir(
                arrangement.source,
                arrangement.notes,
                guitar_count=arrangement.guitar_count,
            )
        ),
        # Retained for consumers of the original MVP report schema.
        "notes": [
            {
                "id": note.id,
                "source_note_id": note.source_note_id,
                "source_event_ids": list(note.source_event_ids),
                "original_id": note.original_id,
                "measure": note.measure_number,
                "onset_quarters": str(note.onset),
                "duration_quarters": str(note.duration),
                "midi_concert": note.midi,
                "pitch_concert": note.pitch_name,
                "source_track": note.track_id,
                "voice_stream_id": note.voice_stream_id,
                "role": note.role.value,
                "role_candidates": note.role_candidates,
                "confidence": round(note.confidence, 3),
                "assigned_guitar": note.assigned_guitar,
                "assignment_reason": list(note.assignment_reason),
                "assignment_score": round(note.assignment_score, 6),
                "generated": note.generated,
                "generation_type": note.generation_type,
                "transformation": note.transformation,
                "transformations": [
                    transformation_dict(transformation)
                    for transformation in note.transformations
                ],
            }
            for note in sorted(
                arrangement.notes,
                key=lambda event: (
                    event.onset,
                    event.assigned_guitar or 0,
                    -event.midi,
                    event.id,
                ),
            )
        ],
    }


def _write_json(data: dict[str, object], path: str | Path) -> Path:
    output = Path(path).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return output


def write_report(arrangement: Arrangement, path: str | Path) -> Path:
    return _write_json(arrangement_report(arrangement), path)


def write_analysis(score: Score, path: str | Path) -> Path:
    return _write_json(analysis_report(score), path)
