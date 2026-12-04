"""Synthetic, privacy-safe tests for the student-level enrollment importer."""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("enrollment_import", ROOT / "scripts" / "import_enrollment.py")
IMPORTER = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(IMPORTER)


def column_name(index: int) -> str:
    return chr(ord("A") + index)


def workbook(path: Path, rows: list[list[str]]) -> None:
    sheet_rows = []
    for row_index, row in enumerate(rows, start=1):
        cells = "".join(
            f'<c r="{column_name(column_index)}{row_index}" t="inlineStr"><is><t>{escape(value)}</t></is></c>'
            for column_index, value in enumerate(row)
        )
        sheet_rows.append(f'<row r="{row_index}">{cells}</row>')
    worksheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        + "".join(sheet_rows) + "</sheetData></worksheet>")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("xl/worksheets/sheet1.xml", worksheet)


class EnrollmentImportTests(unittest.TestCase):
    def test_deduplicates_student_program_term_and_preserves_multiple_programs(self) -> None:
        headers = ["Term", "Student ID", "Major Degree", "Major Degree ID"]
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            fall = directory / "fall.xlsx"
            spring = directory / "spring.xlsx"
            workbook(fall, [headers,
                ["FA2026", "student-a", "Program A", "10"],
                ["FA2026", "student-a", "Program A", "10"],
                ["FA2026", "student-a", "Program B", "20"],
                ["FA2026", "student-b", "Program A", "10"],
            ])
            workbook(spring, [headers, ["SP2027", "student-a", "Program A", "10"]])
            payload = IMPORTER.import_enrollment([fall, spring], {"SP2027"}, "2026-12-04")
            repeated = IMPORTER.import_enrollment([fall, spring], {"SP2027"}, "2026-12-04")

        self.assertEqual(payload, repeated)
        self.assertEqual(payload["validation"]["sourceRows"], 5)
        self.assertEqual(payload["validation"]["duplicateStudentProgramTermRows"], 1)
        self.assertEqual(payload["institutionTerms"]["FA2026"]["headcount"], 2)
        self.assertEqual(payload["institutionTerms"]["FA2026"]["programRecords"], 3)
        self.assertEqual(payload["institutionTerms"]["FA2026"]["multiProgramStudents"], 1)
        self.assertEqual(payload["majors"]["Program A"]["terms"]["FA2026"]["headcount"], 2)
        self.assertEqual(payload["majors"]["Program B"]["terms"]["FA2026"]["headcount"], 1)
        self.assertFalse(payload["majors"]["Program A"]["terms"]["SP2027"]["includedInForecast"])
        self.assertIn({"programIds": ["10", "20"], "students": 1}, payload["programSets"]["FA2026"])
        public_json = json.dumps(payload)
        self.assertNotIn("student-a", public_json)
        self.assertNotIn("student-b", public_json)

    def test_rejects_a_program_identifier_with_conflicting_names(self) -> None:
        headers = ["Term", "Student ID", "Major Degree", "Major Degree ID"]
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "bad.xlsx"
            workbook(source, [headers,
                ["FA2026", "student-a", "Program A", "10"],
                ["SP2027", "student-b", "Renamed Program A", "10"],
            ])
            with self.assertRaisesRegex(ValueError, "maps to more than one program name"):
                IMPORTER.import_enrollment([source])


if __name__ == "__main__":
    unittest.main()
