# Historical enrollment validation

## Scope

The Institutional Planning enrollment aggregate was created from the supplied fall and spring student-level exports. The import reads `Term`, `Student ID`, `Major Degree`, and `Major Degree ID`. It uses Student ID only in memory to create distinct counts and does not retain student IDs or names in the generated application data.

## Validation results

| Term | Distinct students | Distinct student-program records | Programs | Students with multiple programs | Status |
| --- | ---: | ---: | ---: | ---: | --- |
| FA2022 | 1,494 | 1,559 | 55 | 65 | Historical actual |
| SP2023 | 1,326 | 1,392 | 49 | 66 | Historical actual |
| FA2023 | 1,564 | 1,634 | 52 | 70 | Historical actual |
| SP2024 | 1,378 | 1,456 | 50 | 78 | Historical actual |
| FA2024 | 1,452 | 1,512 | 53 | 60 | Historical actual |
| SP2025 | 1,259 | 1,327 | 52 | 66 | Historical actual |
| FA2025 | 1,448 | 1,501 | 57 | 48 | Historical actual |
| SP2026 | 1,233 | 1,292 | 57 | 54 | Historical actual |
| FA2026 | 1,331 | 1,371 | 56 | 38 | Historical actual |
| SP2027 | 869 | 906 | 52 | 35 | Registration snapshot, excluded from forecasts |

- The two source files contain 13,955 rows. Five duplicate student-program-term rows were removed, leaving 13,950 distinct records.
- All 63 supplied Major Degree IDs map one-to-one with a supplied Major Degree label. The import uses the identifier for de-duplication and preserves the label for Degree Map matching.
- Students can hold more than one program in a term. The aggregate keeps the institution-wide headcount distinct and records de-identified program combinations for future overlap-aware analysis.
- The import contains no minor declaration field, verified academic standing, completed credits, or course enrollment. These are not inferred.

## Mechanical Engineering check

`Engineering - Mechanical` uses Major Degree ID `124`. Distinct-student counts are 16, 17, 23, 29, and 28 in Fall 2022–2026; 9, 15, 18, and 24 in completed Spring 2023–2026. Spring 2027 has 21 registrations and is excluded from the historical trend. The prior hundreds-level value is not supported by the new student-level records. The exact upstream pivot configuration that produced the former value is not available, so the cause cannot be narrowed beyond the retired pivot source.

## Forecast method

Institutional Planning forecasts total program enrollment from up to the four most recent completed records for the same season, using a straight-line trend. It does not combine fall and spring histories, and it excludes terms marked as registration snapshots.

Term-specific course demand remains unavailable until WPU supplies both official four-year term placements and verified academic-standing or cohort data. The app does not infer a cohort from a student's first appearance in these five-year extracts.

## Refreshing the aggregate

Run the following locally with authorized source exports. Do not commit the source workbooks or any generated temporary files.

```powershell
python scripts/import_enrollment.py enrollment-data.js `
  "C:\path\to\fall-enrollment.xlsx" `
  "C:\path\to\spring-enrollment.xlsx" `
  --snapshot-term SP2027 `
  --imported-at 2026-12-04
```

Mark an in-progress registration term with `--snapshot-term` so it remains visible but does not affect the forecasting trend. Review the generated `validation` metadata and this report's checks before publishing the updated aggregate.
