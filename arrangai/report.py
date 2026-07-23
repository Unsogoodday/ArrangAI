from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from .analyze import role_counts
from .model import Arrangement, Score


def score_report(score: Score) -> dict[str, object]:
    return {
        "title": score.title,
        "composer": score.composer,
        "source": score.source_path,
        "measure_count": len(score.measures),
        "note_count": len(score.notes),
        "duration_quarters": str(score.duration),
        "role_counts": role_counts(score),
        "analysis": score.metadata.get("analysis", {}),
    }


def arrangement_report(arrangement: Arrangement) -> dict[str, object]:
    assignment_counts = Counter(
        note.assigned_guitar for note in arrangement.notes
    )
    return {
        "source": score_report(arrangement.source),
        "guitar_count": arrangement.guitar_count,
        "assignment_counts": {
            f"guitar_{guitar}": assignment_counts[guitar]
            for guitar in range(1, arrangement.guitar_count + 1)
        },
        "commands_applied": arrangement.commands_applied,
        "warnings": arrangement.warnings,
        "notes": [
            {
                "id": note.id,
                "original_id": note.original_id,
                "measure": note.measure_number,
                "onset_quarters": str(note.onset),
                "duration_quarters": str(note.duration),
                "midi_concert": note.midi,
                "pitch_concert": (
                    f"{note.step}"
                    f"{'#' if note.alter == 1 else 'b' if note.alter == -1 else ''}"
                    f"{note.octave}"
                ),
                "source_track": note.track_id,
                "role": note.role.value,
                "confidence": round(note.confidence, 3),
                "assigned_guitar": note.assigned_guitar,
                "transformation": note.transformation,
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


def write_report(arrangement: Arrangement, path: str | Path) -> Path:
    output = Path(path).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(
            arrangement_report(arrangement),
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return output

