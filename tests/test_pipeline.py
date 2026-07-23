from __future__ import annotations

import tempfile
import unittest
import zipfile
from collections import Counter
from pathlib import Path

from arrangai.analyze import analyze_voices, role_counts
from arrangai.arrange import arrange_for_guitars
from arrangai.commands import apply_command, parse_command
from arrangai.model import Role
from arrangai.musicxml import load_score, write_musicxml
from arrangai.report import arrangement_report


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples" / "simple_piano.musicxml"


class PipelineTests(unittest.TestCase):
    def test_parse_musicxml_time_grid_and_metadata(self) -> None:
        score = load_score(FIXTURE)

        self.assertEqual(score.title, "Simple Piano Sketch")
        self.assertEqual(score.composer, "ArrangAI Fixture")
        self.assertEqual(len(score.measures), 2)
        self.assertEqual(str(score.duration), "8")
        self.assertEqual(len(score.notes), 24)
        self.assertEqual(min(note.midi for note in score.notes), 36)

    def test_compressed_musicxml(self) -> None:
        container = """<?xml version="1.0"?>
<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="score.musicxml"
      media-type="application/vnd.recordare.musicxml+xml"/>
  </rootfiles>
</container>
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            mxl = Path(temp_dir) / "fixture.mxl"
            with zipfile.ZipFile(mxl, "w") as archive:
                archive.writestr("META-INF/container.xml", container)
                archive.write(FIXTURE, "score.musicxml")
            score = load_score(mxl)

        self.assertEqual(score.title, "Simple Piano Sketch")
        self.assertEqual(len(score.notes), 24)

    def test_role_analysis_uses_track_continuity(self) -> None:
        analyzed = analyze_voices(load_score(FIXTURE))
        counts = role_counts(analyzed)

        self.assertEqual(counts[Role.MELODY.value], 7)
        self.assertEqual(counts[Role.BASS.value], 3)
        self.assertEqual(counts[Role.HARMONY.value], 14)
        self.assertEqual(counts[Role.INNER.value], 0)
        self.assertEqual(
            analyzed.metadata["analysis"]["melody_track"], "P1:1:1"
        )
        self.assertEqual(
            analyzed.metadata["analysis"]["bass_track"], "P1:2:2"
        )

    def test_quartet_assignment_and_range_correction(self) -> None:
        arrangement = arrange_for_guitars(
            analyze_voices(load_score(FIXTURE)),
            guitar_count=4,
        )
        counts = Counter(note.assigned_guitar for note in arrangement.notes)

        self.assertEqual(counts, Counter({1: 7, 2: 7, 3: 7, 4: 3}))
        self.assertTrue(all(40 <= note.midi <= 83 for note in arrangement.notes))
        self.assertTrue(
            any("Range correction applied" in warning for warning in arrangement.warnings)
        )

    def test_natural_language_doubling_and_roundtrip(self) -> None:
        arrangement = arrange_for_guitars(
            analyze_voices(load_score(FIXTURE)),
            guitar_count=4,
        )
        command = (
            "First guitar의 melody를 second guitar에서 3도 doubling"
        )
        doubled = apply_command(arrangement, command)

        clones = [note for note in doubled.notes if note.original_id]
        self.assertEqual(len(clones), 7)
        self.assertTrue(all(note.assigned_guitar == 2 for note in clones))
        self.assertTrue(
            all("diatonic:3" in (note.transformation or "") for note in clones)
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "quartet.musicxml"
            write_musicxml(doubled, output)
            reparsed = load_score(output)

        self.assertEqual(len(reparsed.notes), len(doubled.notes))
        self.assertEqual(
            sorted(note.midi for note in reparsed.notes),
            sorted(note.midi for note in doubled.notes),
        )

    def test_korean_and_structured_commands(self) -> None:
        korean = parse_command(
            "기타 1의 멜로디를 기타 2에 장3도 위로 더블링"
        )
        self.assertEqual(korean.source, 1)
        self.assertEqual(korean.destination, 2)
        self.assertEqual(korean.role, Role.MELODY)
        self.assertEqual(korean.semitones, 4)

        structured = parse_command(
            "double role=bass from=4 to=3 interval=chromatic:12:up"
        )
        self.assertEqual(structured.source, 4)
        self.assertEqual(structured.destination, 3)
        self.assertEqual(structured.semitones, 12)

    def test_report_is_traceable(self) -> None:
        arrangement = arrange_for_guitars(
            analyze_voices(load_score(FIXTURE)),
            guitar_count=3,
        )
        report = arrangement_report(arrangement)

        self.assertEqual(report["guitar_count"], 3)
        self.assertEqual(len(report["notes"]), 24)
        first_note = report["notes"][0]
        self.assertIn("source_track", first_note)
        self.assertIn("confidence", first_note)
        self.assertIn("assigned_guitar", first_note)


if __name__ == "__main__":
    unittest.main()
