from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from arrangai.analyze import analyze_voices
from arrangai.arrange import arrange_for_guitars
from arrangai.commands import (
    CommandError,
    MoveCommand,
    TransposeCommand,
    apply_command,
    parse_command,
)
from arrangai.cli import main
from arrangai.ir import arrangement_ir, ir_dict
from arrangai.model import Arrangement, Role
from arrangai.musicxml import load_score
from arrangai.report import arrangement_report, write_analysis
from arrangai.validation import validate_arrangement


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples" / "voice_streams.musicxml"
RANGE_FIXTURE = ROOT / "examples" / "range_extremes.musicxml"


class PhaseOneTests(unittest.TestCase):
    def setUp(self) -> None:
        self.score = analyze_voices(load_score(FIXTURE))
        self.arrangement = arrange_for_guitars(self.score, guitar_count=3)

    def test_stable_source_ids_and_deterministic_streams(self) -> None:
        second = analyze_voices(load_score(FIXTURE))

        self.assertEqual(
            [note.id for note in self.score.notes],
            [note.id for note in second.notes],
        )
        self.assertEqual(
            [note.voice_stream_id for note in self.score.notes],
            [note.voice_stream_id for note in second.notes],
        )
        self.assertTrue(
            all(note.id.startswith("P1-M") for note in self.score.notes)
        )
        self.assertEqual(len(self.score.voice_streams), 3)

    def test_melody_stream_moves_between_staves_without_role_change(self) -> None:
        melody_stream = next(
            stream
            for stream in self.score.voice_streams
            if stream.role == Role.MELODY
        )
        notes = [
            note
            for note in self.score.notes
            if note.voice_stream_id == melody_stream.voice_stream_id
        ]

        self.assertEqual({note.staff for note in notes}, {"1", "2"})
        self.assertEqual({note.role for note in notes}, {Role.MELODY})
        self.assertIn("staff_transfer", melody_stream.boundary_reasons)
        self.assertEqual(len(notes), 16)

    def test_ir_preserves_rational_grid_and_provenance(self) -> None:
        data = ir_dict(arrangement_ir(self.arrangement))
        first_event = data["measures"][0]["events"][0]

        self.assertEqual(data["schema_version"], "1.0")
        self.assertEqual(first_event["onset"], "0")
        self.assertEqual(first_event["duration"], "1")
        self.assertTrue(first_event["source_note_ids"])
        self.assertIsNotNone(first_event["voice_stream_id"])
        self.assertTrue(first_event["assignment_reason"])

    def test_measure_scoped_doubling_and_idempotency(self) -> None:
        text = (
            "double role=melody from=1 to=2 "
            "interval=diatonic:3:up measures=3-3"
        )
        once = apply_command(self.arrangement, parse_command(text))
        twice = apply_command(once, parse_command(text))
        generated_once = [note for note in once.notes if note.generated]
        generated_twice = [note for note in twice.notes if note.generated]

        self.assertEqual(len(generated_once), 4)
        self.assertEqual(len(generated_twice), 4)
        self.assertEqual(
            {note.measure_index + 1 for note in generated_once}, {3}
        )
        self.assertTrue(
            all(
                note.original_onset == next(
                    source.onset
                    for source in self.arrangement.notes
                    if source.id == note.original_id
                )
                for note in generated_once
            )
        )
        self.assertEqual(twice.command_history[-1].affected_event_count, 0)
        self.assertIn(
            "duplicate_command_skipped",
            twice.command_history[-1].warnings,
        )

    def test_voice_stream_direct_move_only_changes_selected_measures(self) -> None:
        stream_id = next(
            stream.voice_stream_id
            for stream in self.score.voice_streams
            if stream.role == Role.MELODY
        )
        command = parse_command(
            f"move voice_stream={stream_id} from=1 to=2 measures=3-4"
        )
        self.assertIsInstance(command, MoveCommand)
        moved = apply_command(self.arrangement, command)
        melody = [
            note for note in moved.notes if note.voice_stream_id == stream_id
        ]

        self.assertTrue(
            all(
                note.assigned_guitar == (2 if note.measure_index >= 2 else 1)
                for note in melody
            )
        )
        self.assertEqual(moved.command_history[-1].affected_event_count, 8)
        self.assertTrue(
            all(
                note.onset == note.original_onset
                and note.duration == note.original_duration
                for note in melody
            )
        )

    def test_transpose_scope_and_structured_history(self) -> None:
        command = parse_command(
            "transpose guitar=3 interval=chromatic:12:up measures=2-2"
        )
        self.assertIsInstance(command, TransposeCommand)
        transposed = apply_command(self.arrangement, command)
        changed = transposed.command_history[-1].changes

        self.assertEqual(len(changed), 1)
        changed_note = next(
            note for note in transposed.notes if note.id == changed[0].event_id
        )
        original = next(
            note for note in self.arrangement.notes if note.id == changed_note.id
        )
        self.assertEqual(changed_note.midi, original.midi + 12)
        self.assertEqual(changed_note.onset, original.onset)
        self.assertEqual(changed_note.duration, original.duration)

    def test_validation_detects_timing_tampering(self) -> None:
        valid = validate_arrangement(self.arrangement)
        self.assertTrue(valid.valid)

        notes = list(self.arrangement.notes)
        notes[0] = notes[0].clone(onset=notes[0].onset + 1)
        tampered = Arrangement(
            source=self.arrangement.source,
            guitar_count=self.arrangement.guitar_count,
            notes=notes,
        )
        invalid = validate_arrangement(tampered)
        self.assertFalse(invalid.valid)
        self.assertIn(
            "source_timing_changed",
            {issue.code for issue in invalid.issues},
        )

    def test_high_and_low_range_corrections_have_history(self) -> None:
        arrangement = arrange_for_guitars(
            analyze_voices(load_score(RANGE_FIXTURE)),
            guitar_count=3,
        )
        shifted = [
            note
            for note in arrangement.notes
            if any(
                transformation.type == "octave_shift"
                for transformation in note.transformations
            )
        ]

        self.assertEqual(len(shifted), 2)
        self.assertTrue(all(40 <= note.midi <= 83 for note in shifted))
        self.assertEqual(
            {
                transformation.semitones
                for note in shifted
                for transformation in note.transformations
                if transformation.type == "octave_shift"
            },
            {-24, 12},
        )

    def test_analysis_json_is_deterministic(self) -> None:
        first = arrangement_report(self.arrangement)
        second = arrangement_report(
            arrange_for_guitars(
                analyze_voices(load_score(FIXTURE)), guitar_count=3
            )
        )
        self.assertEqual(first, second)

        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "analysis.json"
            write_analysis(self.score, output)
            data = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(len(data["voice_streams"]), 3)
        self.assertIsNone(data["arrangement_ir"]["guitar_count"])

    def test_command_file_cli_and_musicxml_are_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            command_file = temp / "commands.txt"
            command_file.write_text(
                "move role=melody from=1 to=2 measures=3-4\n"
                "transpose guitar=3 interval=chromatic:12:up measures=2\n",
                encoding="utf-8",
            )
            first = temp / "first.musicxml"
            second = temp / "second.musicxml"
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                first_result = main(
                    [
                        "arrange",
                        str(FIXTURE),
                        str(first),
                        "--guitars",
                        "3",
                        "--command-file",
                        str(command_file),
                    ]
                )
                second_result = main(
                    [
                        "arrange",
                        str(FIXTURE),
                        str(second),
                        "--guitars",
                        "3",
                        "--command-file",
                        str(command_file),
                    ]
                )
            report = json.loads(
                first.with_suffix(".analysis.json").read_text(encoding="utf-8")
            )

            self.assertEqual(first_result, 0)
            self.assertEqual(second_result, 0)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            self.assertEqual(len(report["command_history"]), 2)
            self.assertTrue(report["validation"]["valid"])

    def test_ambiguous_or_phase_two_commands_fail_explicitly(self) -> None:
        move = parse_command(
            "voice_03을 9–20마디에서 Guitar 2로 이동"
        )
        self.assertIsInstance(move, MoveCommand)
        self.assertEqual(move.voice_stream_id, "voice_03")
        self.assertEqual(move.scope.start_measure, 9)
        self.assertEqual(move.scope.end_measure, 20)

        with self.assertRaises(CommandError):
            parse_command("후반부에서 멜로디를 Guitar 2로 이동")
        with self.assertRaises(CommandError):
            parse_command("모든 마디에서 Guitar 3에 근음을 추가해")


if __name__ == "__main__":
    unittest.main()
