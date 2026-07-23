from __future__ import annotations

import math
import re
import shutil
import subprocess
import tempfile
import zipfile
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree as ET

from .model import Arrangement, Measure, NoteEvent, Score
from .pitch import midi_from_pitch, pitch_from_midi


class ScoreFormatError(ValueError):
    pass


def _strip_namespaces(root: ET.Element) -> ET.Element:
    for element in root.iter():
        if "}" in element.tag:
            element.tag = element.tag.rsplit("}", 1)[-1]
    return root


def _parse_xml_bytes(data: bytes) -> ET.Element:
    try:
        return _strip_namespaces(ET.fromstring(data))
    except ET.ParseError as exc:
        raise ScoreFormatError(f"Invalid XML: {exc}") from exc


def _load_mxl(path: Path) -> ET.Element:
    try:
        with zipfile.ZipFile(path) as archive:
            score_name: str | None = None
            if "META-INF/container.xml" in archive.namelist():
                container = _parse_xml_bytes(archive.read("META-INF/container.xml"))
                rootfile = container.find(".//rootfile")
                if rootfile is not None:
                    score_name = rootfile.get("full-path")
            if score_name is None:
                score_name = next(
                    (
                        name
                        for name in archive.namelist()
                        if name.lower().endswith((".musicxml", ".xml"))
                        and not name.startswith("META-INF/")
                    ),
                    None,
                )
            if score_name is None:
                raise ScoreFormatError(f"No MusicXML document found inside {path}")
            return _parse_xml_bytes(archive.read(score_name))
    except zipfile.BadZipFile as exc:
        raise ScoreFormatError(f"Invalid compressed MusicXML file: {path}") from exc


def _find_musescore(explicit: str | None = None) -> str | None:
    if explicit:
        candidate = Path(explicit)
        if candidate.is_file():
            return str(candidate)
        resolved = shutil.which(explicit)
        if resolved:
            return resolved
        raise ScoreFormatError(f"MuseScore executable not found: {explicit}")
    for name in ("musescore4", "mscore4", "musescore", "mscore"):
        resolved = shutil.which(name)
        if resolved:
            return resolved
    return None


def _convert_musescore(path: Path, executable: str | None) -> ET.Element:
    musescore = _find_musescore(executable)
    if musescore is None:
        raise ScoreFormatError(
            "A .mscz/.mscx file needs MuseScore CLI conversion. "
            "Export it as .musicxml/.mxl, install MuseScore on PATH, or pass "
            "--musescore <executable>."
        )
    with tempfile.TemporaryDirectory(prefix="arrangai-") as temp_dir:
        output = Path(temp_dir) / "converted.musicxml"
        result = subprocess.run(
            [musescore, "-o", str(output), str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0 or not output.exists():
            detail = (result.stderr or result.stdout).strip()
            raise ScoreFormatError(f"MuseScore conversion failed: {detail}")
        return _parse_xml_bytes(output.read_bytes())


def _load_root(path: Path, musescore: str | None) -> ET.Element:
    suffix = path.suffix.lower()
    if suffix == ".mxl":
        root = _load_mxl(path)
    elif suffix in {".mscz", ".mscx"}:
        root = _convert_musescore(path, musescore)
    elif suffix in {".musicxml", ".xml"}:
        root = _parse_xml_bytes(path.read_bytes())
    else:
        raise ScoreFormatError(
            f"Unsupported score format '{suffix}'. Use .musicxml, .xml, .mxl, "
            ".mscz, or .mscx."
        )
    if root.tag != "score-partwise":
        raise ScoreFormatError(
            f"Expected score-partwise MusicXML, found <{root.tag}>"
        )
    return root


def _int_text(parent: ET.Element | None, path: str, default: int) -> int:
    if parent is None:
        return default
    text = parent.findtext(path)
    if text is None:
        return default
    try:
        return int(text)
    except ValueError:
        return default


def _parse_title(root: ET.Element) -> str:
    return (
        root.findtext("./work/work-title")
        or root.findtext("movement-title")
        or "Untitled"
    )


def _parse_composer(root: ET.Element) -> str | None:
    for creator in root.findall("./identification/creator"):
        if creator.get("type") == "composer" and creator.text:
            return creator.text.strip()
    return None


def _id_component(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", value.strip())
    return cleaned or "unknown"


def load_score(
    input_path: str | Path,
    *,
    musescore: str | None = None,
) -> Score:
    """Load partwise MusicXML or convert a MuseScore-native file first."""

    path = Path(input_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    root = _load_root(path, musescore)

    part_names: dict[str, str] = {}
    for score_part in root.findall("./part-list/score-part"):
        part_id = score_part.get("id", "unknown")
        part_names[part_id] = score_part.findtext("part-name") or part_id

    measure_candidates: dict[int, list[dict[str, object]]] = defaultdict(list)
    raw_notes: list[dict[str, object]] = []
    note_ordinals: dict[tuple[str, int, str, str], int] = defaultdict(int)

    for part in root.findall("part"):
        part_id = part.get("id", "unknown")
        part_name = part_names.get(part_id, part_id)
        divisions = 1
        beats = 4
        beat_type = 4
        key_fifths = 0
        transpose_semitones = 0

        for measure_index, measure_element in enumerate(part.findall("measure")):
            attributes = measure_element.find("attributes")
            if attributes is not None:
                divisions = max(1, _int_text(attributes, "divisions", divisions))
                beats = max(1, _int_text(attributes, "./time/beats", beats))
                beat_type = max(
                    1, _int_text(attributes, "./time/beat-type", beat_type)
                )
                key_fifths = _int_text(attributes, "./key/fifths", key_fifths)
                transpose = attributes.find("transpose")
                if transpose is not None:
                    transpose_semitones = _int_text(
                        transpose, "chromatic", 0
                    ) + 12 * _int_text(transpose, "octave-change", 0)

            cursor = 0
            maximum = 0
            previous_onset = 0
            for child in measure_element:
                if child.tag == "backup":
                    cursor = max(0, cursor - _int_text(child, "duration", 0))
                    continue
                if child.tag == "forward":
                    cursor += _int_text(child, "duration", 0)
                    maximum = max(maximum, cursor)
                    continue
                if child.tag != "note":
                    continue

                duration_ticks = _int_text(child, "duration", 0)
                is_chord = child.find("chord") is not None
                onset_ticks = previous_onset if is_chord else cursor
                if not is_chord:
                    previous_onset = onset_ticks
                    cursor += duration_ticks
                maximum = max(maximum, onset_ticks + duration_ticks, cursor)

                pitch = child.find("pitch")
                if pitch is None or child.find("rest") is not None:
                    continue
                if duration_ticks <= 0:
                    # Grace notes need a separate realization policy and are kept
                    # out of the time-grid MVP.
                    continue
                step = (pitch.findtext("step") or "C").upper()
                alter = _int_text(pitch, "alter", 0)
                octave = _int_text(pitch, "octave", 4)
                staff = child.findtext("staff") or "1"
                voice = child.findtext("voice") or "1"
                ordinal_key = (part_id, measure_index, staff, voice)
                note_ordinals[ordinal_key] += 1
                source_note_id = (
                    f"{_id_component(part_id)}-M{measure_index + 1:04d}"
                    f"-S{_id_component(staff)}-V{_id_component(voice)}"
                    f"-N{note_ordinals[ordinal_key]:03d}"
                )
                concert_midi = (
                    midi_from_pitch(step, alter, octave)
                    + transpose_semitones
                )
                if transpose_semitones % 12 == 0:
                    concert_step = step
                    concert_alter = alter
                    concert_octave = octave + transpose_semitones // 12
                else:
                    spelled = pitch_from_midi(
                        concert_midi, prefer_flats=key_fifths < 0
                    )
                    concert_step = spelled.step
                    concert_alter = spelled.alter
                    concert_octave = spelled.octave
                ties = {tie.get("type") for tie in child.findall("tie")}
                raw_notes.append(
                    {
                        "measure_index": measure_index,
                        "measure_number": measure_element.get(
                            "number", str(measure_index + 1)
                        ),
                        "relative_onset": Fraction(onset_ticks, divisions),
                        "duration": Fraction(duration_ticks, divisions),
                        "midi": concert_midi,
                        "step": concert_step,
                        "alter": concert_alter,
                        "octave": concert_octave,
                        "source_part": part_id,
                        "source_part_name": part_name,
                        "staff": staff,
                        "voice": voice,
                        "source_note_id": source_note_id,
                        "tie_start": "start" in ties,
                        "tie_stop": "stop" in ties,
                    }
                )

            nominal_duration = Fraction(beats * 4, beat_type)
            actual_duration = Fraction(maximum, divisions)
            implicit = measure_element.get("implicit") == "yes"
            if actual_duration <= 0:
                measure_duration = nominal_duration
            elif implicit or (measure_index == 0 and actual_duration < nominal_duration):
                measure_duration = actual_duration
            else:
                measure_duration = max(nominal_duration, actual_duration)
            measure_candidates[measure_index].append(
                {
                    "number": measure_element.get(
                        "number", str(measure_index + 1)
                    ),
                    "duration": measure_duration,
                    "beats": beats,
                    "beat_type": beat_type,
                    "key_fifths": key_fifths,
                    "implicit": implicit,
                }
            )

    if not measure_candidates:
        raise ScoreFormatError("The score contains no measures")

    measures: list[Measure] = []
    measure_start = Fraction(0)
    for measure_index in sorted(measure_candidates):
        candidates = measure_candidates[measure_index]
        primary = candidates[0]
        duration = max(
            candidate["duration"] for candidate in candidates  # type: ignore[type-var]
        )
        measure = Measure(
            index=measure_index,
            number=str(primary["number"]),
            start=measure_start,
            duration=duration,  # type: ignore[arg-type]
            beats=int(primary["beats"]),
            beat_type=int(primary["beat_type"]),
            key_fifths=int(primary["key_fifths"]),
            implicit=bool(primary["implicit"]),
        )
        measures.append(measure)
        measure_start += duration  # type: ignore[operator]

    starts = {measure.index: measure.start for measure in measures}
    notes: list[NoteEvent] = []
    for sequence, raw in enumerate(
        sorted(
            raw_notes,
            key=lambda item: (
                int(item["measure_index"]),
                item["relative_onset"],
                str(item["source_part"]),
                str(item["staff"]),
                str(item["voice"]),
                int(item["midi"]),
            ),
        ),
        start=1,
    ):
        measure_index = int(raw["measure_index"])
        notes.append(
            NoteEvent(
                id=str(raw["source_note_id"]),
                measure_index=measure_index,
                measure_number=str(raw["measure_number"]),
                onset=starts[measure_index] + raw["relative_onset"],  # type: ignore[operator]
                duration=raw["duration"],  # type: ignore[arg-type]
                midi=int(raw["midi"]),
                step=str(raw["step"]),
                alter=int(raw["alter"]),
                octave=int(raw["octave"]),
                source_part=str(raw["source_part"]),
                source_part_name=str(raw["source_part_name"]),
                staff=str(raw["staff"]),
                voice=str(raw["voice"]),
                source_note_id=str(raw["source_note_id"]),
                source_event_ids=(str(raw["source_note_id"]),),
                original_onset=(
                    starts[measure_index] + raw["relative_onset"]  # type: ignore[operator]
                ),
                original_duration=raw["duration"],  # type: ignore[arg-type]
                original_midi=int(raw["midi"]),
                tie_start=bool(raw["tie_start"]),
                tie_stop=bool(raw["tie_stop"]),
            )
        )

    return Score(
        title=_parse_title(root),
        composer=_parse_composer(root),
        measures=measures,
        notes=notes,
        source_path=str(path),
        metadata={"format": path.suffix.lower(), "part_names": part_names},
    )


def _tick(value: Fraction, divisions: int) -> int:
    return max(0, round(float(value * divisions)))


def _choose_divisions(arrangement: Arrangement) -> int:
    denominator_lcm = 1
    values: list[Fraction] = []
    values.extend(measure.duration for measure in arrangement.source.measures)
    for note in arrangement.notes:
        measure = arrangement.source.measures[note.measure_index]
        values.extend((note.onset - measure.start, note.duration))
    for value in values:
        denominator_lcm = math.lcm(denominator_lcm, value.denominator)
        if denominator_lcm > 10080:
            return 10080
    return max(1, denominator_lcm)


def _duration_notation(duration: Fraction) -> tuple[str, int] | None:
    mapping = {
        Fraction(4): ("whole", 0),
        Fraction(3): ("half", 1),
        Fraction(2): ("half", 0),
        Fraction(3, 2): ("quarter", 1),
        Fraction(1): ("quarter", 0),
        Fraction(3, 4): ("eighth", 1),
        Fraction(1, 2): ("eighth", 0),
        Fraction(3, 8): ("16th", 1),
        Fraction(1, 4): ("16th", 0),
        Fraction(3, 16): ("32nd", 1),
        Fraction(1, 8): ("32nd", 0),
        Fraction(1, 16): ("64th", 0),
    }
    return mapping.get(duration)


def _append_timed_note(
    parent: ET.Element,
    *,
    duration: Fraction,
    divisions: int,
    voice: int,
    note: NoteEvent | None = None,
    chord: bool = False,
) -> None:
    note_element = ET.SubElement(parent, "note")
    if chord:
        ET.SubElement(note_element, "chord")
    if note is None:
        ET.SubElement(note_element, "rest")
    else:
        # Classical guitar is a transposing instrument: written one octave
        # above concert pitch. Internal analysis always uses concert pitch.
        pitch = ET.SubElement(note_element, "pitch")
        ET.SubElement(pitch, "step").text = note.step
        if note.alter:
            ET.SubElement(pitch, "alter").text = str(note.alter)
        ET.SubElement(pitch, "octave").text = str(note.octave + 1)
    ET.SubElement(note_element, "duration").text = str(_tick(duration, divisions))
    if note is not None:
        if note.tie_start:
            ET.SubElement(note_element, "tie", type="start")
        if note.tie_stop:
            ET.SubElement(note_element, "tie", type="stop")
    ET.SubElement(note_element, "voice").text = str(voice)
    notation = _duration_notation(duration)
    if notation:
        note_type, dots = notation
        ET.SubElement(note_element, "type").text = note_type
        for _ in range(dots):
            ET.SubElement(note_element, "dot")
    if note is not None and (note.tie_start or note.tie_stop):
        notations = ET.SubElement(note_element, "notations")
        if note.tie_start:
            ET.SubElement(notations, "tied", type="start")
        if note.tie_stop:
            ET.SubElement(notations, "tied", type="stop")


def _bundle_voices(
    notes: list[NoteEvent],
) -> list[list[tuple[Fraction, Fraction, list[NoteEvent]]]]:
    bundles: dict[tuple[Fraction, Fraction], list[NoteEvent]] = defaultdict(list)
    for note in notes:
        bundles[(note.onset, note.duration)].append(note)

    voices: list[list[tuple[Fraction, Fraction, list[NoteEvent]]]] = []
    voice_ends: list[Fraction] = []
    for (onset, duration), chord_notes in sorted(
        bundles.items(), key=lambda item: (item[0][0], -item[0][1])
    ):
        target = next(
            (
                index
                for index, voice_end in enumerate(voice_ends)
                if voice_end <= onset
            ),
            None,
        )
        if target is None:
            target = len(voices)
            voices.append([])
            voice_ends.append(Fraction(0))
        voices[target].append(
            (onset, duration, sorted(chord_notes, key=lambda event: -event.midi))
        )
        voice_ends[target] = onset + duration
    return voices


def _append_measure_content(
    measure_element: ET.Element,
    measure: Measure,
    notes: list[NoteEvent],
    divisions: int,
) -> None:
    relative_notes = [
        note.clone(onset=note.onset - measure.start) for note in notes
    ]
    voices = _bundle_voices(relative_notes)
    if not voices:
        _append_timed_note(
            measure_element,
            duration=measure.duration,
            divisions=divisions,
            voice=1,
        )
        return

    for voice_index, bundles in enumerate(voices, start=1):
        if voice_index > 1:
            backup = ET.SubElement(measure_element, "backup")
            ET.SubElement(backup, "duration").text = str(
                _tick(measure.duration, divisions)
            )
        cursor = Fraction(0)
        for onset, duration, chord_notes in bundles:
            if onset > cursor:
                _append_timed_note(
                    measure_element,
                    duration=onset - cursor,
                    divisions=divisions,
                    voice=voice_index,
                )
            for chord_index, note in enumerate(chord_notes):
                _append_timed_note(
                    measure_element,
                    duration=duration,
                    divisions=divisions,
                    voice=voice_index,
                    note=note,
                    chord=chord_index > 0,
                )
            cursor = onset + duration
        if cursor < measure.duration:
            _append_timed_note(
                measure_element,
                duration=measure.duration - cursor,
                divisions=divisions,
                voice=voice_index,
            )


def arrangement_to_element(arrangement: Arrangement) -> ET.Element:
    divisions = _choose_divisions(arrangement)
    root = ET.Element("score-partwise", version="4.0")

    work = ET.SubElement(root, "work")
    ET.SubElement(work, "work-title").text = (
        f"{arrangement.source.title} - guitar ensemble"
    )
    identification = ET.SubElement(root, "identification")
    if arrangement.source.composer:
        ET.SubElement(
            identification, "creator", type="composer"
        ).text = arrangement.source.composer
    encoding = ET.SubElement(identification, "encoding")
    ET.SubElement(encoding, "software").text = "ArrangAI 0.2"

    part_list = ET.SubElement(root, "part-list")
    for guitar in range(1, arrangement.guitar_count + 1):
        score_part = ET.SubElement(part_list, "score-part", id=f"G{guitar}")
        ET.SubElement(score_part, "part-name").text = f"Guitar {guitar}"
        ET.SubElement(score_part, "part-abbreviation").text = f"Gt. {guitar}"
        score_instrument = ET.SubElement(
            score_part, "score-instrument", id=f"G{guitar}-I1"
        )
        ET.SubElement(score_instrument, "instrument-name").text = (
            "Classical Guitar"
        )
        midi_instrument = ET.SubElement(
            score_part, "midi-instrument", id=f"G{guitar}-I1"
        )
        ET.SubElement(midi_instrument, "midi-channel").text = str(
            min(guitar, 16)
        )
        ET.SubElement(midi_instrument, "midi-program").text = "25"

    for guitar in range(1, arrangement.guitar_count + 1):
        part = ET.SubElement(root, "part", id=f"G{guitar}")
        guitar_notes = arrangement.notes_for_guitar(guitar)
        by_measure: dict[int, list[NoteEvent]] = defaultdict(list)
        for note in guitar_notes:
            by_measure[note.measure_index].append(note)

        for measure in arrangement.source.measures:
            measure_element = ET.SubElement(
                part,
                "measure",
                number=measure.number,
                **({"implicit": "yes"} if measure.implicit else {}),
            )
            attributes = ET.SubElement(measure_element, "attributes")
            ET.SubElement(attributes, "divisions").text = str(divisions)
            key = ET.SubElement(attributes, "key")
            ET.SubElement(key, "fifths").text = str(measure.key_fifths)
            time = ET.SubElement(attributes, "time")
            ET.SubElement(time, "beats").text = str(measure.beats)
            ET.SubElement(time, "beat-type").text = str(measure.beat_type)
            if measure.index == 0:
                transpose = ET.SubElement(attributes, "transpose")
                ET.SubElement(transpose, "diatonic").text = "0"
                ET.SubElement(transpose, "chromatic").text = "0"
                ET.SubElement(transpose, "octave-change").text = "-1"
                clef = ET.SubElement(attributes, "clef")
                ET.SubElement(clef, "sign").text = "G"
                ET.SubElement(clef, "line").text = "2"
                ET.SubElement(clef, "clef-octave-change").text = "-1"
            _append_measure_content(
                measure_element,
                measure,
                by_measure.get(measure.index, []),
                divisions,
            )
    return root


def write_musicxml(
    arrangement: Arrangement,
    output_path: str | Path,
) -> Path:
    path = Path(output_path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    root = arrangement_to_element(arrangement)
    ET.indent(root, space="  ")
    body = ET.tostring(root, encoding="unicode", xml_declaration=False)
    header = (
        '<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n'
        '<!DOCTYPE score-partwise PUBLIC '
        '"-//Recordare//DTD MusicXML 4.0 Partwise//EN" '
        '"http://www.musicxml.org/dtds/partwise.dtd">\n'
    )
    path.write_text(header + body + "\n", encoding="utf-8")
    return path
