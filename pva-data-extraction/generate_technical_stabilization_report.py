"""Generate the final technical stabilization report and summary.

Runs the automated test suite, compares all 13 metadata fields for production
documents against a baseline snapshot, reruns the six-field validation, and
writes output/final_technical_stabilization_report.csv and
output/final_technical_stabilization_summary.txt. Read-only with respect to
extraction. Synthetic TEST_* fixtures are excluded from production metrics.
"""

import argparse
import csv
import json
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook

from config.settings import OUTPUT_FOLDER
from validate_six_fields import validate


ROOT = Path(__file__).resolve().parent
OUT = OUTPUT_FOLDER
DEFAULT_BASELINE = OUT / "snapshots" / "bulk_before_20261222_131520"
TEST_COMMAND = [sys.executable, "-m", "unittest", "discover", "-v"]
FIELDS = (
    ("Obligation", "obligation"), ("Third Party Type", "third_party_type"),
    ("Third Party Category", "third_party_category"), ("Country/Territory", "territory"),
    ("Nature of Relationship", "nature_of_relationship"), ("Therapeutic Area", "therapeutic_area"),
    ("Service Line Category", "service_line_category"), ("Type of Document", "document_type"),
    ("Main Business Agreement", "main_business_agreement"), ("Organization", "organization"),
    ("Protocol", "protocol"), ("Effective Date", "effective_date"), ("Products", "products"),
)
FILES_MODIFIED = (
    ("test_extraction.py", "Rewritten as a unittest of the current read_pdf() -> str contract (was a module-level script indexing an obsolete dict API)"),
    ("src/extraction/metadata_extractor.py", "Added extract_correspondence_organization_mentions() (new function; existing extractors unchanged)"),
    ("src/processing/bulk_processor.py", "Records organization_mentions and Organization evidence note for RELATED_CORRESPONDENCE documents with no contracting parties"),
    ("test_correspondence_organizations.py", "New regression tests for correspondence organization mentions"),
    ("validate_six_fields.py", "Reports correspondence without contracting parties as NOT_APPLICABLE_PENDING_CONFIRMATION"),
    ("generate_technical_stabilization_report.py", "This report generator"),
)


def load_results(path):
    with path.open(encoding="utf-8") as handle:
        return {item["file_name"]: item for item in json.load(handle)}


def run_tests():
    started = datetime.now().isoformat(timespec="seconds")
    result = subprocess.run(TEST_COMMAND, cwd=ROOT, capture_output=True, text=True)
    output = result.stderr + result.stdout
    ran = int((re.search(r"^Ran (\d+) tests?", output, re.M) or [0, 0])[1])
    summary = re.search(r"^(OK|FAILED)(?: \((.*)\))?\s*$", output, re.M)
    details = dict(
        (key, int(value)) for key, value in re.findall(r"(failures|errors|skipped|expected failures)=(\d+)",
                                                       summary.group(2) or "" if summary else "")
    )
    failing = [line.strip() for line in output.splitlines() if re.match(r"^(ERROR|FAIL):", line)]
    failures, errors, skipped = details.get("failures", 0), details.get("errors", 0), details.get("skipped", 0)
    return {
        "command": " ".join(["python"] + TEST_COMMAND[1:]),
        "executed_at": started,
        "exit_code": result.returncode,
        "discovered": ran,
        "executed": ran - skipped,
        "passed": ran - failures - errors - skipped,
        "failures": failures,
        "errors": errors,
        "skipped": skipped,
        "outcome": summary.group(1) if summary else "UNKNOWN",
        "failing": failing,
    }


def previous_test_result(baseline_dir):
    path = baseline_dir / "final_metadata_readiness_report.xlsx"
    if not path.is_file():
        return "UNAVAILABLE (no readiness workbook in baseline)"
    sheet = load_workbook(path, read_only=True)["Executive Summary"]
    rows = {row[0]: row[1] for row in sheet.iter_rows(values_only=True) if row and row[0]}
    return f"{rows.get('Automated tests', '?')}; failing: {rows.get('Failing tests', '?')}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    args = parser.parse_args()
    baseline_path = args.baseline / "extraction_results.json"
    if not baseline_path.is_file():
        print(f"BASELINE UNAVAILABLE: {baseline_path}")
        return 1
    baseline, current = load_results(baseline_path), load_results(OUT / "extraction_results.json")
    tests = run_tests()
    previous_tests = previous_test_result(args.baseline)

    production = sorted(name for name in current if not name.startswith("TEST_"))
    fixtures = sorted(name for name in current if name.startswith("TEST_"))
    processed = [n for n in production if current[n].get("status") == "PROCESSED"]
    missing_from_run = sorted(set(n for n in baseline if not n.startswith("TEST_")) - set(production))

    changes = []
    for name in production:
        old = (baseline.get(name) or {}).get("metadata") or {}
        new = current[name]["metadata"]
        for label, key in FIELDS:
            old_status = (old.get("field_review_statuses") or {}).get(label)
            new_status = (new.get("field_review_statuses") or {}).get(label)
            if old.get(key) != new.get(key) or old_status != new_status:
                harmful = bool(old.get(key)) and old.get(key) != new.get(key)
                changes.append((name, label, old.get(key), new.get(key), old_status, new_status, harmful))
    other_keys = Counter()
    for name in production:
        old = (baseline.get(name) or {}).get("metadata") or {}
        new = current[name]["metadata"]
        for key in set(old) | set(new):
            if key not in {k for _, k in FIELDS} and old.get(key) != new.get(key):
                other_keys[key] += 1

    old_validation = {}
    old_path = args.baseline / "final_six_fields_validation.csv"
    if old_path.is_file():
        with old_path.open(encoding="utf-8-sig", newline="") as handle:
            old_validation = {(r["Document"], r["Metadata field"]): r for r in csv.DictReader(handle)}
    validation = [row for row in validate(list(current.values())) if row["Production document"] == "YES"]
    new_validation = {(r["Document"], r["Metadata field"]): r for r in validation}
    failures_now = [r for r in validation if r["Validation result"] == "POSSIBLE_EXTRACTION_FAILURE"]
    failures_before = [r for r in old_validation.values()
                       if r.get("Production document") == "YES" and r["Validation result"] == "POSSIBLE_EXTRACTION_FAILURE"]
    org_doc = "1254_BMS Amendment 21JUNE12 notification email.pdf"
    org_meta = current.get(org_doc, {}).get("metadata", {})
    org_mentions = org_meta.get("organization_mentions") or []
    org_old = old_validation.get((org_doc, "Organization"), {})
    org_new = new_validation.get((org_doc, "Organization"), {})

    tests_ok = tests["exit_code"] == 0 and tests["failures"] == 0 and tests["errors"] == 0
    harmful = [c for c in changes if c[6]]
    rows = [
        {
            "Check": "Test discovery / loading (test_extraction)",
            "Previous result": previous_tests,
            "Current result": ("test_extraction loads and runs" if not any("test_extraction" in f for f in tests["failing"])
                               else "; ".join(tests["failing"])),
            "Status": "PASSED" if not any("_FailedTest" in f for f in tests["failing"]) else "FAILED",
            "Evidence": ("Root cause: test_extraction.py was a module-level script executed during discovery "
                         "that indexed read_pdf(...)['text'] although read_pdf() returns str "
                         "(TypeError: string indices must be integers). Not an import, dependency, "
                         "package-structure or working-directory problem."),
            "Remaining issue": "test_file.py is also a module-level script (passes because its input exists)",
            "Recommended action": "Convert remaining script-style test_*.py files to unittest or rename them",
        },
        {
            "Check": "Automated test suite",
            "Previous result": previous_tests,
            "Current result": (f"{tests['discovered']} discovered, {tests['executed']} executed, {tests['passed']} passed, "
                               f"{tests['failures']} failed, {tests['errors']} errors, {tests['skipped']} skipped "
                               f"(exit {tests['exit_code']}, {tests['executed_at']})"),
            "Status": "PASSED" if tests_ok else "FAILED",
            "Evidence": f"Command: {tests['command']}",
            "Remaining issue": "; ".join(tests["failing"]),
            "Recommended action": "" if tests_ok else "Fix failing tests",
        },
        {
            "Check": "Production batch processing",
            "Previous result": f"{sum(1 for n in baseline if not n.startswith('TEST_') and baseline[n].get('status') == 'PROCESSED')} processed",
            "Current result": f"{len(processed)}/{len(production)} production processed; {len(fixtures)} fixtures excluded",
            "Status": "PASSED" if len(processed) == len(production) and not missing_from_run else "FAILED",
            "Evidence": "output/processing_summary.txt",
            "Remaining issue": "; ".join(missing_from_run),
            "Recommended action": "",
        },
        {
            "Check": "13-field regression vs baseline (production)",
            "Previous result": f"Baseline {args.baseline.name}",
            "Current result": (f"{len(changes)} value/status change(s); {len(harmful)} potentially harmful; "
                               f"other metadata keys changed: {dict(other_keys) or 'none'}"),
            "Status": "PASSED" if not harmful else "FAILED",
            "Evidence": "; ".join(f"{c[0]} / {c[1]}: {c[4]} -> {c[5]}" for c in changes) or "No field value or status changed",
            "Remaining issue": "; ".join(f"{c[0]} / {c[1]}" for c in harmful),
            "Recommended action": "" if not harmful else "Investigate or revert",
        },
        {
            "Check": "Organization - 1254 correspondence",
            "Previous result": f"{org_old.get('Validation result', '?')}: {org_old.get('Review reason', '')}",
            "Current result": f"{org_new.get('Validation result', '?')}: {org_new.get('Review reason', '')[:300]}",
            "Status": "PASSED_WITH_REVIEW" if org_mentions and not org_meta.get("organization") else "FAILED",
            "Evidence": "; ".join(f"p{m['page']} {m['name']} ({m['role']})" for m in org_mentions),
            "Remaining issue": "Applicability of Organization (contracting parties) to correspondence needs business confirmation",
            "Recommended action": "Confirm; Organization value intentionally left empty (no contracting parties stated)",
        },
        {
            "Check": "Six-field validation: possible extraction failures (production)",
            "Previous result": f"{len(failures_before)}: " + "; ".join(f"{r['Document']} / {r['Metadata field']}" for r in failures_before),
            "Current result": f"{len(failures_now)}: " + "; ".join(f"{r['Document']} / {r['Metadata field']}" for r in failures_now),
            "Status": "PASSED" if not failures_now else "FAILED",
            "Evidence": "output/final_six_fields_validation.csv",
            "Remaining issue": "",
            "Recommended action": "",
        },
        {
            "Check": "Obligation / territory / protocol / business-mapping outputs untouched",
            "Previous result": "Baseline values",
            "Current result": ("unchanged" if not [c for c in changes if c[1] in {
                "Obligation", "Country/Territory", "Protocol", "Third Party Type", "Third Party Category",
                "Therapeutic Area", "Service Line Category"}] else "CHANGED"),
            "Status": "PASSED" if not [c for c in changes if c[1] in {
                "Obligation", "Country/Territory", "Protocol", "Third Party Type", "Third Party Category",
                "Therapeutic Area", "Service Line Category"}] else "FAILED",
            "Evidence": "13-field comparison above",
            "Remaining issue": "",
            "Recommended action": "",
        },
    ]
    statuses = [row["Status"] for row in rows]
    overall = "FAILED" if "FAILED" in statuses else "PASSED_WITH_REVIEW" if "PASSED_WITH_REVIEW" in statuses else "PASSED"

    with (OUT / "final_technical_stabilization_report.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    lines = [
        "FINAL TECHNICAL STABILIZATION SUMMARY",
        "=" * 72,
        f"Generated: {datetime.now().isoformat(timespec='seconds')}",
        f"Baseline: {args.baseline}",
        "",
        "1. Test-suite results",
        f"   Command: {tests['command']} (exit code {tests['exit_code']}, run {tests['executed_at']})",
        f"   Discovered {tests['discovered']}, executed {tests['executed']}, passed {tests['passed']}, "
        f"failed {tests['failures']}, errors {tests['errors']}, skipped {tests['skipped']} -> {tests['outcome']}",
        f"   Previous: {previous_tests}",
        "",
        "2. Root cause of the test-loading error",
        "   test_extraction.py was not a test case: a module-level script that unittest discovery imports",
        "   (it matches test*.py) and that indexed read_pdf(...)['text']. read_pdf() returns a str by design",
        "   (pdf_parser preserves the read_pdf(path) -> str interface), so import raised",
        "   TypeError: string indices must be integers. Fixed by rewriting it as a unittest of the current",
        "   contract on the same document; nothing was deleted, skipped or disabled.",
        "",
        "3. Files modified",
        *[f"   - {path}: {why}" for path, why in FILES_MODIFIED],
        "",
        "4. Organization extraction findings (1254 notification email)",
        "   Internal Gilead e-mail (sender: Gilead Sciences International Limited) about the BMS-sponsored",
        "   Protocol AI444040 agreement. It is not a contract and names no contracting legal entities.",
        "   Organizations mentioned and their roles:",
        *[f"     p{m['page']}: {m['name']} - {m['role']}" for m in org_mentions],
        "   Decision: Organization holds contracting parties, so it stays empty (NOT_FOUND); no legal entity",
        "   name is inferred from short names such as 'BMS'. Mentions are kept in organization_mentions and",
        "   the Organization evidence note. Applicability to correspondence needs business confirmation.",
        "",
        "5. Production batch results",
        f"   {len(processed)}/{len(production)} production documents processed; {len(fixtures)} synthetic fixtures excluded",
        "",
        "6. Metadata regressions",
        f"   {len(changes)} field value/status change(s) across 13 fields; {len(harmful)} potentially harmful",
        f"   Other metadata keys changed: {dict(other_keys) or 'none'}",
        "",
        "7. Remaining technical blockers",
        "   None blocking. Open items: business confirmation of Organization for correspondence;",
        "   test_file.py remains a script-style module (loads and runs, but contains no test case).",
        "",
        f"8. Final technical stabilization status: {overall}",
    ]
    (OUT / "final_technical_stabilization_summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0 if overall != "FAILED" else 1


if __name__ == "__main__":
    sys.exit(main())
