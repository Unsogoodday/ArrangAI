from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .analyze import analyze_voices
from .arrange import ArrangementError, arrange_for_guitars
from .commands import CommandError, apply_command
from .musicxml import ScoreFormatError, load_score, write_musicxml
from .report import arrangement_report, score_report, write_report


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="arrangai",
        description=(
            "Identify musical roles in MusicXML and distribute them across "
            "a classical-guitar ensemble."
        ),
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    inspect_parser = subparsers.add_parser(
        "inspect", help="analyze roles without writing a new score"
    )
    inspect_parser.add_argument("input", help="MusicXML, MXL, MSCZ, or MSCX")
    inspect_parser.add_argument(
        "--musescore", help="path/name of the MuseScore executable"
    )
    inspect_parser.add_argument(
        "--json", action="store_true", help="print the complete JSON analysis"
    )

    arrange_parser = subparsers.add_parser(
        "arrange", help="analyze and create a guitar-ensemble MusicXML score"
    )
    arrange_parser.add_argument("input", help="MusicXML, MXL, MSCZ, or MSCX")
    arrange_parser.add_argument(
        "output",
        nargs="?",
        help="output .musicxml path (default: <input>.guitars.musicxml)",
    )
    arrange_parser.add_argument(
        "-g",
        "--guitars",
        type=int,
        default=4,
        help="number of guitar parts, 2..8 (default: 4)",
    )
    arrange_parser.add_argument(
        "--range-policy",
        choices=("octave-fold", "error"),
        default="octave-fold",
        help="handling of notes outside sounding E2..B5",
    )
    arrange_parser.add_argument(
        "--command",
        action="append",
        default=[],
        help=(
            "doubling instruction; repeatable. Example: "
            "'First guitar melody to second guitar third doubling'"
        ),
    )
    arrange_parser.add_argument(
        "--report",
        help="analysis JSON path (default: <output>.analysis.json)",
    )
    arrange_parser.add_argument(
        "--no-report",
        action="store_true",
        help="do not write the analysis sidecar",
    )
    arrange_parser.add_argument(
        "--musescore", help="path/name of the MuseScore executable"
    )
    return parser


def _default_output(input_path: str) -> Path:
    path = Path(input_path)
    return path.with_name(f"{path.stem}.guitars.musicxml")


def _print_summary(report: dict[str, object]) -> None:
    print(f"Title: {report['title']}")
    print(
        f"Measures: {report['measure_count']} | "
        f"Notes: {report['note_count']} | "
        f"Duration: {report['duration_quarters']} quarter notes"
    )
    counts = report["role_counts"]
    assert isinstance(counts, dict)
    print(
        "Roles: "
        + ", ".join(f"{role}={count}" for role, count in counts.items())
    )
    analysis = report.get("analysis")
    if isinstance(analysis, dict):
        if analysis.get("melody_track"):
            print(f"Melody track: {analysis['melody_track']}")
        if analysis.get("bass_track"):
            print(f"Bass track: {analysis['bass_track']}")


def _run_inspect(args: argparse.Namespace) -> int:
    analyzed = analyze_voices(
        load_score(args.input, musescore=args.musescore)
    )
    report = score_report(analyzed)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_summary(report)
    return 0


def _run_arrange(args: argparse.Namespace) -> int:
    analyzed = analyze_voices(
        load_score(args.input, musescore=args.musescore)
    )
    arrangement = arrange_for_guitars(
        analyzed,
        guitar_count=args.guitars,
        range_policy=args.range_policy,
    )
    for command in args.command:
        arrangement = apply_command(arrangement, command)

    output = (
        Path(args.output).expanduser()
        if args.output
        else _default_output(args.input)
    )
    output = write_musicxml(arrangement, output)

    # A successful reparse catches malformed XML and timing serialization bugs
    # before handing the score to MuseScore.
    exported = load_score(output)
    if len(exported.notes) != len(arrangement.notes):
        arrangement.warnings.append(
            "Verification note count differs: "
            f"expected {len(arrangement.notes)}, read {len(exported.notes)}."
        )

    report_path: Path | None = None
    if not args.no_report:
        report_path = (
            Path(args.report).expanduser()
            if args.report
            else output.with_suffix(".analysis.json")
        )
        report_path = write_report(arrangement, report_path)

    print(f"Wrote MusicXML: {output}")
    if report_path:
        print(f"Wrote analysis: {report_path}")
    counts = arrangement_report(arrangement)["assignment_counts"]
    assert isinstance(counts, dict)
    print(
        "Assignments: "
        + ", ".join(f"{part}={count}" for part, count in counts.items())
    )
    for warning in arrangement.warnings:
        print(f"Warning: {warning}", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.subcommand == "inspect":
            return _run_inspect(args)
        if args.subcommand == "arrange":
            return _run_arrange(args)
    except (
        FileNotFoundError,
        ScoreFormatError,
        ArrangementError,
        CommandError,
        OSError,
    ) as exc:
        print(f"arrangai: error: {exc}", file=sys.stderr)
        return 2
    parser.error(f"unknown command: {args.subcommand}")
    return 2
