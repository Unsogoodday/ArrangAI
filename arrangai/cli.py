from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .analyze import analyze_voices
from .arrange import ArrangementError, arrange_for_guitars
from .commands import CommandError, apply_command
from .musicxml import ScoreFormatError, load_score, write_musicxml
from .report import (
    arrangement_report,
    score_report,
    write_analysis,
    write_report,
)
from .validation import compare_exported_scores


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
    inspect_parser.add_argument(
        "--voices",
        action="store_true",
        help="print continuous voice-stream tracking results",
    )

    analyze_parser = subparsers.add_parser(
        "analyze", help="write voice analysis and unassigned Arrangement IR"
    )
    analyze_parser.add_argument("input", help="MusicXML, MXL, MSCZ, or MSCX")
    analyze_parser.add_argument("output", help="output analysis .json")
    analyze_parser.add_argument(
        "--musescore", help="path/name of the MuseScore executable"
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
        "--command-file",
        action="append",
        default=[],
        help="UTF-8 file containing one command per line; repeatable",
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

    validate_parser = subparsers.add_parser(
        "validate", help="compare an arranged MusicXML with its source score"
    )
    validate_parser.add_argument("input", help="arranged MusicXML")
    validate_parser.add_argument(
        "--against", required=True, help="original source MusicXML"
    )
    validate_parser.add_argument(
        "--json", action="store_true", help="print validation as JSON"
    )
    validate_parser.add_argument(
        "--musescore", help="path/name of the MuseScore executable"
    )

    explain_parser = subparsers.add_parser(
        "explain", help="explain assignments and transformations in a report"
    )
    explain_parser.add_argument("input", help="ArrangAI .analysis.json")
    explain_parser.add_argument(
        "--measure", type=int, required=True, help="measure number to explain"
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
        if args.voices:
            streams = report["voice_streams"]
            assert isinstance(streams, list)
            for stream in streams:
                assert isinstance(stream, dict)
                print(
                    f"{stream['voice_stream_id']}: role={stream['role']} | "
                    f"measures={stream['start_measure']}-{stream['end_measure']} | "
                    f"notes={stream['note_count']} | "
                    f"confidence={stream['confidence']}"
                )
    return 0


def _run_analyze(args: argparse.Namespace) -> int:
    analyzed = analyze_voices(
        load_score(args.input, musescore=args.musescore)
    )
    output = write_analysis(analyzed, args.output)
    print(f"Wrote analysis IR: {output}")
    print(
        f"Voice streams: {len(analyzed.voice_streams)} | "
        f"Source notes: {len(analyzed.notes)}"
    )
    return 0


def _commands_from_files(paths: list[str]) -> list[str]:
    commands: list[str] = []
    for path_text in paths:
        path = Path(path_text).expanduser().resolve()
        for line_number, line in enumerate(
            path.read_text(encoding="utf-8-sig").splitlines(), start=1
        ):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped.startswith("//"):
                continue
            commands.append(stripped)
    return commands


def _run_arrange(args: argparse.Namespace) -> int:
    analyzed = analyze_voices(
        load_score(args.input, musescore=args.musescore)
    )
    arrangement = arrange_for_guitars(
        analyzed,
        guitar_count=args.guitars,
        range_policy=args.range_policy,
    )
    commands = [
        *_commands_from_files(args.command_file),
        *args.command,
    ]
    for command in commands:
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
    validation = arrangement_report(arrangement)["validation"]
    assert isinstance(validation, dict)
    guitars = validation["guitars"]
    assert isinstance(guitars, list)
    for stats in guitars:
        assert isinstance(stats, dict)
        range_data = stats["range"]
        assert isinstance(range_data, dict)
        print(
            f"Guitar {stats['guitar']}: primary={stats['primary_role']} | "
            f"range={range_data['lowest']}-{range_data['highest']} | "
            f"notes={stats['note_count']} | "
            f"max_simultaneity={stats['maximum_simultaneity']} | "
            f"voice_switches={stats['voice_switches']}"
        )
    return 0


def _run_validate(args: argparse.Namespace) -> int:
    arranged = load_score(args.input, musescore=args.musescore)
    source = load_score(args.against, musescore=args.musescore)
    result = compare_exported_scores(arranged, source)

    sidecar = Path(args.input).expanduser().resolve().with_suffix(
        ".analysis.json"
    )
    if sidecar.is_file():
        try:
            sidecar_data = json.loads(sidecar.read_text(encoding="utf-8"))
            result["provenance_sidecar"] = str(sidecar)
            internal_validation = sidecar_data.get("validation")
            result["internal_validation"] = internal_validation
            result["issues"] = [
                issue
                for issue in result["issues"]
                if issue.get("code") != "provenance_sidecar_required"
            ]
            if isinstance(internal_validation, dict):
                result["valid"] = bool(result["valid"]) and bool(
                    internal_validation.get("valid")
                )
            sidecar_source = sidecar_data.get("source", {})
            recorded_source = (
                sidecar_source.get("source")
                if isinstance(sidecar_source, dict)
                else None
            )
            expected_source = str(
                Path(args.against).expanduser().resolve()
            )
            if recorded_source and recorded_source != expected_source:
                result["issues"].append(
                    {
                        "severity": "warning",
                        "code": "sidecar_source_path_mismatch",
                        "message": (
                            "The sidecar was created from a different source "
                            "path; verify that the files are equivalent."
                        ),
                    }
                )
        except (json.JSONDecodeError, OSError) as exc:
            result["sidecar_warning"] = str(exc)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"Valid time grid: {result['valid']}")
        print(
            f"Notes: source={result['source_note_count']} | "
            f"arranged={result['arranged_note_count']}"
        )
        for part in result["parts"]:
            assert isinstance(part, dict)
            part_range = part["range"]
            assert isinstance(part_range, dict)
            print(
                f"{part['part']}: range={part_range['lowest']}-"
                f"{part_range['highest']} | notes={part['note_count']} | "
                f"max_simultaneity={part['maximum_simultaneity']}"
            )
        for issue in result["issues"]:
            assert isinstance(issue, dict)
            print(
                f"{str(issue['severity']).upper()}: "
                f"{issue['code']} - {issue['message']}"
            )
    return 0 if result["valid"] else 1


def _run_explain(args: argparse.Namespace) -> int:
    path = Path(args.input).expanduser().resolve()
    data = json.loads(path.read_text(encoding="utf-8"))
    ir = data.get("arrangement_ir", {})
    measures = ir.get("measures", []) if isinstance(ir, dict) else []
    measure = next(
        (
            candidate
            for candidate in measures
            if str(candidate.get("number")) == str(args.measure)
            or candidate.get("index") == args.measure - 1
        ),
        None,
    )
    if measure is None:
        raise ValueError(f"Measure {args.measure} is not in {path}")
    print(f"Measure {measure['number']}")
    for event in measure.get("events", []):
        transformations = event.get("transformations", [])
        history = (
            ", ".join(item.get("type", "unknown") for item in transformations)
            if transformations
            else "none"
        )
        print(
            f"- {event['event_id']} | onset={event['onset']} | "
            f"duration={event['duration']} | "
            f"pitch={','.join(event['pitches'])} | "
            f"stream={event['voice_stream_id']} | role={event['role']} | "
            f"Guitar {event['assigned_guitar']} | "
            f"reasons={','.join(event['assignment_reason']) or 'none'} | "
            f"history={history}"
        )
    relevant_history = [
        diff
        for diff in data.get("command_history", [])
        if any(
            change.get("event_id")
            in {event["event_id"] for event in measure.get("events", [])}
            for change in diff.get("changes", [])
        )
    ]
    for diff in relevant_history:
        print(
            f"Command {diff['command_id']}: {diff['original_text']} "
            f"({diff['affected_event_count']} affected)"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.subcommand == "inspect":
            return _run_inspect(args)
        if args.subcommand == "analyze":
            return _run_analyze(args)
        if args.subcommand == "arrange":
            return _run_arrange(args)
        if args.subcommand == "validate":
            return _run_validate(args)
        if args.subcommand == "explain":
            return _run_explain(args)
    except (
        FileNotFoundError,
        ScoreFormatError,
        ArrangementError,
        CommandError,
        ValueError,
        json.JSONDecodeError,
        OSError,
    ) as exc:
        print(f"arrangai: error: {exc}", file=sys.stderr)
        return 2
    parser.error(f"unknown command: {args.subcommand}")
    return 2
