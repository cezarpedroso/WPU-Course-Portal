"""Create privacy-safe enrollment aggregates from WPU student-level exports.

The generated JavaScript contains only counts, program labels, program IDs, terms,
and import metadata. Student IDs and names remain in memory while this script runs
and are never written to the output file.

Usage:
    python scripts/import_enrollment.py enrollment-data.js fall.xlsx spring.xlsx \
        --snapshot-term SP2027 --imported-at 2026-12-03
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Iterable

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
TERM_RE = re.compile(r"^(FA|SP|SU)(20\d{2})$")
REQUIRED_COLUMNS = {"term", "student id", "major degree", "major degree id"}
MAJOR_STYLES = {"6", "10"}
TERM_STYLE = "7"
DETAIL_STYLE = "9"


def column(ref: str) -> str:
    return "".join(char for char in ref if char.isalpha())


def clean(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip())


def canonical_id(value: str) -> str:
    value = clean(value)
    return value[:-2] if re.fullmatch(r"\d+\.0", value) else value


def term_key(term: str) -> tuple[int, int]:
    return int(term[2:]), {"SP": 0, "SU": 1, "FA": 2}[term[:2]]


def shared_strings(archive: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
    return ["".join(node.text or "" for node in item.iter(f"{NS}t")) for item in root.findall(f"{NS}si")]


def cell_value(cell, strings: list[str]) -> str:
    raw = cell.findtext(f"{NS}v")
    if raw is None:
        inline = cell.find(f"{NS}is")
        return "".join(node.text or "" for node in inline.iter(f"{NS}t")) if inline is not None else ""
    return strings[int(raw)] if cell.get("t") == "s" else raw


def worksheet_rows(source: Path) -> Iterable[tuple[dict[str, str], dict[str, str]]]:
    """Yield worksheet values and styles keyed by Excel column letter."""
    with zipfile.ZipFile(source) as archive:
        strings = shared_strings(archive)
        root = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
        for row in root.findall(f".//{NS}sheetData/{NS}row"):
            cells = {column(cell.get("r")): cell for cell in row.findall(f"{NS}c")}
            yield (
                {key: cell_value(cell, strings) for key, cell in cells.items()},
                {key: cell.get("s", "") for key, cell in cells.items()},
            )


def raw_records(source: Path) -> list[dict[str, str]] | None:
    rows = list(worksheet_rows(source))
    if not rows:
        return None
    header_values, _ = rows[0]
    headers = {clean(value).lower(): key for key, value in header_values.items()}
    if not REQUIRED_COLUMNS.issubset(headers):
        return None

    records = []
    for values, _ in rows[1:]:
        record = {name: clean(values.get(headers[name], "")) for name in REQUIRED_COLUMNS}
        record["student id"] = canonical_id(record["student id"])
        record["major degree id"] = canonical_id(record["major degree id"])
        if not any(record.values()):
            continue
        if not TERM_RE.match(record["term"]):
            raise ValueError(f"{source.name}: invalid academic term {record['term']!r}.")
        missing = [name for name, value in record.items() if not value]
        if missing:
            raise ValueError(f"{source.name}: missing required value(s): {', '.join(missing)}.")
        records.append(record)
    return records


def integer(value: str) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def pivot_payload(source: Path) -> dict:
    """Retain support for the older major-by-term pivot export."""
    majors: dict[str, dict] = {}
    current_major = None
    current_term = None
    for values, styles in worksheet_rows(source):
        label = clean(values.get("A", ""))
        count = integer(values.get("B", ""))
        style = styles.get("A", "")
        if not label or label == "Row Labels" or count is None:
            continue
        if style in MAJOR_STYLES:
            current_major = label
            current_term = None
            majors.setdefault(current_major, {"terms": {}})
            continue
        if TERM_RE.match(label) and style == TERM_STYLE:
            if current_major is None:
                raise ValueError(f"{source.name}: found term before a major label.")
            current_term = label
            majors[current_major]["terms"][label] = {"headcount": count, "levels": {}}
            continue
        if style == DETAIL_STYLE and current_major and current_term:
            majors[current_major]["terms"][current_term]["levels"][label] = count
    majors = {name: value for name, value in majors.items() if value["terms"]}
    if not majors:
        raise ValueError(f"{source.name}: no raw enrollment rows or pivot records were found.")
    return {
        "source": [source.name],
        "method": "Count of Student ID by declared major and term from supplied pivot export",
        "terms": sorted({term for value in majors.values() for term in value["terms"]}, key=term_key),
        "majors": dict(sorted(majors.items())),
        "validation": {"academicStandingAvailable": True, "minorDeclarationsPresent": False},
    }


def raw_payload(sources: list[Path], snapshot_terms: set[str], imported_at: str) -> dict:
    records: list[dict[str, str]] = []
    for source in sources:
        imported = raw_records(source)
        if imported is None:
            raise ValueError(f"{source.name}: expected a student-level enrollment export with {', '.join(sorted(REQUIRED_COLUMNS))}.")
        records.extend(imported)

    unique_records: dict[tuple[str, str, str], dict[str, str]] = {}
    duplicates = 0
    for record in records:
        key = (record["term"], record["student id"], record["major degree id"])
        existing = unique_records.get(key)
        if existing:
            if existing["major degree"] != record["major degree"]:
                raise ValueError("A student-program-term key has conflicting program labels.")
            duplicates += 1
            continue
        unique_records[key] = record

    id_to_name: dict[str, str] = {}
    name_to_id: dict[str, str] = {}
    programs: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    institution: dict[str, set[str]] = defaultdict(set)
    student_programs: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for record in unique_records.values():
        term, student_id, program_name, program_id = (record["term"], record["student id"], record["major degree"], record["major degree id"])
        if id_to_name.setdefault(program_id, program_name) != program_name:
            raise ValueError(f"Program ID {program_id!r} maps to more than one program name.")
        if name_to_id.setdefault(program_name, program_id) != program_id:
            raise ValueError(f"Program name {program_name!r} maps to more than one program ID.")
        programs[program_name][term].add(student_id)
        institution[term].add(student_id)
        student_programs[term][student_id].add(program_id)

    terms = sorted(institution, key=term_key)
    program_sets: dict[str, list[dict]] = {}
    institution_terms: dict[str, dict] = {}
    for term in terms:
        combinations: dict[tuple[str, ...], int] = defaultdict(int)
        for program_ids in student_programs[term].values():
            combinations[tuple(sorted(program_ids))] += 1
        program_sets[term] = [
            {"programIds": list(program_ids), "students": count}
            for program_ids, count in sorted(combinations.items())
        ]
        multi_program = sum(1 for ids in student_programs[term].values() if len(ids) > 1)
        institution_terms[term] = {
            "headcount": len(institution[term]),
            "programRecords": sum(len(ids) for ids in student_programs[term].values()),
            "multiProgramStudents": multi_program,
            "status": "registration_snapshot" if term in snapshot_terms else "historical_actual",
            "includedInForecast": term not in snapshot_terms,
        }

    majors = {}
    for program_name in sorted(programs):
        program_id = name_to_id[program_name]
        majors[program_name] = {
            "programId": program_id,
            "terms": {
                term: {
                    "headcount": len(student_ids),
                    "status": institution_terms[term]["status"],
                    "includedInForecast": institution_terms[term]["includedInForecast"],
                }
                for term, student_ids in sorted(programs[program_name].items(), key=lambda item: term_key(item[0]))
            },
        }

    return {
        "source": [source.name for source in sources],
        "importedAt": imported_at,
        "method": "Distinct Student ID by declared major and term. Duplicate student-program-term rows are removed before aggregation.",
        "terms": terms,
        "institutionTerms": institution_terms,
        "programSets": program_sets,
        "majors": majors,
        "validation": {
            "sourceRows": len(records),
            "distinctStudentProgramTermRecords": len(unique_records),
            "duplicateStudentProgramTermRows": duplicates,
            "programIdReliable": True,
            "academicStandingAvailable": False,
            "minorDeclarationsPresent": False,
            "snapshotTerms": sorted(snapshot_terms, key=term_key),
            "privacy": "No student IDs or names are written to this aggregate.",
        },
    }


def import_enrollment(sources: list[Path], snapshot_terms: set[str] | None = None, imported_at: str | None = None) -> dict:
    snapshot_terms = snapshot_terms or set()
    for term in snapshot_terms:
        if not TERM_RE.match(term):
            raise ValueError(f"Invalid snapshot term {term!r}.")
    imported_at = imported_at or date.today().isoformat()
    if len(sources) == 1 and raw_records(sources[0]) is None:
        return pivot_payload(sources[0])
    return raw_payload(sources, snapshot_terms, imported_at)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("sources", nargs="+", type=Path)
    parser.add_argument("--snapshot-term", action="append", default=[], help="Term that is a non-census registration snapshot and must be excluded from forecasts.")
    parser.add_argument("--imported-at", help="Import date in YYYY-MM-DD format for the public aggregate metadata.")
    return parser.parse_args(argv)


def main(argv: list[str]) -> None:
    args = parse_args(argv)
    payload = import_enrollment(args.sources, set(args.snapshot_term), args.imported_at)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("window.ENROLLMENT_DATA = " + json.dumps(payload, separators=(",", ":")) + ";\n", encoding="utf-8")
    print(f"Wrote {len(payload['majors'])} programs and {len(payload['terms'])} terms to {args.output}")


if __name__ == "__main__":
    main(sys.argv[1:])
