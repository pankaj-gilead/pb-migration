"""Generate output/final_metadata_readiness_report.xlsx.

Runs the six-field validation (validate_six_fields.py), combines it with the
existing territory/protocol, obligation and business-mapping audit outputs, runs
the automated test suite, and writes a seven-sheet readiness workbook. Read-only
with respect to extraction; synthetic TEST_* fixtures are excluded from all
readiness calculations.
"""

import argparse
import csv
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from config.settings import OUTPUT_FOLDER
from validate_six_fields import validate


ROOT = Path(__file__).resolve().parent
OUT = OUTPUT_FOLDER
FIELDS = (
    ("Obligation", "obligation", "obligation_candidates"),
    ("Third Party Type", "third_party_type", "third_party_type_candidates"),
    ("Third Party Category", "third_party_category", "third_party_category_candidates"),
    ("Country/Territory", "territory", "territory_candidates"),
    ("Nature of Relationship", "nature_of_relationship", "relationship_candidates"),
    ("Therapeutic Area", "therapeutic_area", "therapeutic_area_candidates"),
    ("Service Line Category", "service_line_category", "service_line_category_candidates"),
    ("Type of Document", "document_type", "document_type_candidates"),
    ("Main Business Agreement", "main_business_agreement", "main_business_agreement_candidates"),
    ("Organization", "organization", "organization_candidates"),
    ("Protocol", "protocol", "protocol_candidates"),
    ("Effective Date", "effective_date", "effective_date_candidates"),
    ("Products", "products", "additional_product_identifiers"),
)
MAPPING_FIELDS = {"Third Party Type", "Third Party Category", "Therapeutic Area", "Service Line Category"}
PENDING_STATUSES = {"PENDING_APPROVED_MAPPING", "INFERRED_REVIEW"}


def read_csv(path):
    if not path.is_file():
        return None
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def populated(value):
    return value not in (None, "", [], {})


def text(value, limit=500):
    if not populated(value):
        return ""
    if isinstance(value, list):
        value = "; ".join(json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else str(v) for v in value)
    value = re.sub(r"\s+", " ", str(value)).strip()
    return value if len(value) <= limit else value[:limit] + "..."


def run_tests():
    started = datetime.now()
    result = subprocess.run(
        [sys.executable, "-m", "unittest", "discover"], cwd=ROOT, capture_output=True, text=True,
    )
    output = result.stderr + result.stdout
    ran = re.search(r"Ran (\d+) tests?", output)
    failures = re.search(r"FAILED \((.*)\)", output)
    errors = [line.strip() for line in output.splitlines() if re.match(r"^(ERROR|FAIL):", line)]
    return {
        "executed_at": started.isoformat(timespec="seconds"),
        "tests_run": int(ran.group(1)) if ran else 0,
        "outcome": "OK" if result.returncode == 0 else f"FAILED ({failures.group(1) if failures else 'see output'})",
        "failing": errors,
    }


def style(sheet, widths, header_row=1):
    fill = PatternFill("solid", fgColor="1F4E78")
    for cell in sheet[header_row]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = fill
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for row in sheet.iter_rows(min_row=header_row + 1):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    sheet.freeze_panes = sheet.cell(row=header_row + 1, column=1)
    sheet.auto_filter.ref = f"A{header_row}:{get_column_letter(sheet.max_column)}{sheet.max_row}"


def add_sheet(workbook, title, columns, rows, widths):
    sheet = workbook.create_sheet(title)
    sheet.append(columns)
    for row in rows:
        sheet.append([row.get(column, "") if isinstance(row, dict) else value
                      for column, value in zip(columns, row if not isinstance(row, dict) else columns)])
    style(sheet, widths)
    return sheet


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-tests", action="store_true", help="Do not run the test suite")
    args = parser.parse_args()

    with (OUT / "extraction_results.json").open(encoding="utf-8") as handle:
        results = json.load(handle)
    production = [r for r in results if not r["file_name"].startswith("TEST_")]
    fixtures = [r for r in results if r["file_name"].startswith("TEST_")]
    six = [row for row in validate(results) if row["Production document"] == "YES"]
    territory_audit = [r for r in (read_csv(OUT / "territory_protocol_audit.csv") or []) if r["Production document"] == "YES"]
    territory_regression = read_csv(OUT / "territory_protocol_regression.csv") or []
    obligation_report = read_csv(OUT / "final_obligation_regression_report.csv") or []
    obligation_summary = {r["Metric"]: r["Value"] for r in read_csv(OUT / "final_obligation_quality_summary.csv") or []}
    mapping_path = OUT / "business_mapping_review.xlsx"
    mapping_rows = []
    if mapping_path.is_file():
        sheet = load_workbook(mapping_path, read_only=True)["Candidate Summary"]
        header = None
        for values in sheet.iter_rows(values_only=True):
            if header is None:
                header = list(values)
                continue
            mapping_rows.append(dict(zip(header, values)))
    tests = None if args.skip_tests else run_tests()

    production_names = {r["file_name"] for r in production}
    by_name = {r["file_name"]: r for r in results}

    # ---------------------------------------------------------------- review queue
    queue = []
    for row in six:
        if row["Validation result"] in {"SOURCE_SUPPORTED", "NOT_APPLICABLE_PENDING_CONFIRMATION"}:
            continue
        priority = (
            "HIGH" if row["Validation result"] in {"POSSIBLE_EXTRACTION_FAILURE", "MANUAL_REVIEW_REQUIRED"}
            else "MEDIUM"
        )
        queue.append({
            "Document": row["Document"], "Field": row["Metadata field"], "Current value": row["Extracted value"],
            "Review reason": row["Review reason"], "Source page": row["Source page"],
            "Evidence": row["Source evidence"], "Priority": priority,
            "Recommended action": row["Recommended action"], "Validation result": row["Validation result"],
        })
    for row in territory_audit:
        if row["Classification"] in {"MANUAL_REVIEW_REQUIRED", "POSSIBLE_EXTRACTION_FAILURE"}:
            queue.append({
                "Document": row["Document"], "Field": row["Metadata field"], "Current value": row["Current value"],
                "Review reason": row["Missing reason"], "Source page": row["Source page"],
                "Evidence": row["Source evidence"],
                "Priority": "HIGH" if row["Classification"] == "POSSIBLE_EXTRACTION_FAILURE" else "MEDIUM",
                "Recommended action": row["Recommended action"], "Validation result": row["Classification"],
            })
    for row in obligation_report:
        if row["document"] not in production_names or row["validation_status"] == "SOURCE_SUPPORTED":
            continue
        if row["change_classification"] == "OBLIGATION_REMOVED":
            continue
        queue.append({
            "Document": row["document"], "Field": "Obligation", "Current value": text(row["current_obligation"], 300),
            "Review reason": row["review_reason"], "Source page": row["source_page"],
            "Evidence": text(row["source_evidence"], 400),
            "Priority": "HIGH" if "REGRESSION" in row["review_reason"] or "NOT_A_DUTY" in row["review_reason"] else "LOW",
            "Recommended action": "Verify the obligation clause against the source page",
            "Validation result": row["validation_status"],
        })
    queue.sort(key=lambda r: ({"HIGH": 0, "MEDIUM": 1, "LOW": 2}[r["Priority"]], r["Document"].casefold(), r["Field"]))

    # ---------------------------------------------------------------- field completion
    validation_by_field = defaultdict(Counter)
    for row in six:
        validation_by_field[row["Metadata field"]][row["Validation result"]] += 1
    for row in territory_audit:
        validation_by_field[row["Metadata field"]][row["Classification"] or "SOURCE_SUPPORTED"] += 1
    completion = []
    for label, key, candidate_key in FIELDS:
        statuses = Counter((r["metadata"].get("field_review_statuses") or {}).get(label, "NOT_FOUND") for r in production)
        not_applicable = statuses["NOT_APPLICABLE"]
        applicable = len(production) - not_applicable
        with_value = sum(1 for r in production if populated(r["metadata"].get(key)))
        with_candidate = sum(
            1 for r in production
            if populated(r["metadata"].get(key)) or populated(r["metadata"].get(candidate_key))
            or (label == "Nature of Relationship" and populated(r["metadata"].get("relationship_candidates")))
        )
        if label in MAPPING_FIELDS:
            validation = "BLOCKED: no approved business mappings (candidates only)"
        elif label == "Obligation":
            validation = (f"Deterministic source check: {obligation_summary.get('Source-supported candidates (deterministic, no open issues)', '?')} "
                          f"supported, {obligation_summary.get('Source-supported candidates with review issues', '?')} with issues, "
                          f"{obligation_summary.get('Candidates with corrupted normalized_clause/action (regression)', '?')} regressions")
        else:
            validation = "; ".join(f"{k}={v}" for k, v in sorted(validation_by_field[label].items()))
        completion.append({
            "Field name": label,
            "Total applicable documents": applicable,
            "Extracted": statuses["EXTRACTED"],
            "Candidate available": with_candidate,
            "Review required": statuses["REVIEW_REQUIRED"],
            "Pending approved mapping": sum(statuses[s] for s in PENDING_STATUSES),
            "Not found": statuses["NOT_FOUND"],
            "Not applicable": not_applicable,
            "Population percentage": round(100 * with_value / applicable, 1) if applicable else 0,
            "Validation status": validation,
        })

    # ---------------------------------------------------------------- blockers
    blockers = defaultdict(lambda: {"documents": set(), "fields": set(), "detail": set()})

    def block(category, field, document, detail):
        if document in production_names:
            entry = blockers[(category, field)]
            entry["documents"].add(document)
            entry["fields"].add(field)
            entry["detail"].add(detail)

    for row in six:
        result = row["Validation result"]
        if result in {"POSSIBLE_EXTRACTION_FAILURE", "NO_SOURCE_EVIDENCE_FOUND"}:
            block("Technical extraction failure" if result == "POSSIBLE_EXTRACTION_FAILURE" else "Manual source verification",
                  row["Metadata field"], row["Document"], row["Review reason"])
        elif result in {"MANUAL_REVIEW_REQUIRED", "SOURCE_SUPPORTED_REVIEW_REQUIRED"}:
            block("Manual source verification", row["Metadata field"], row["Document"], row["Review reason"])
        elif result == "NOT_APPLICABLE_PENDING_CONFIRMATION":
            block("Field applicability decision", row["Metadata field"], row["Document"], row["Review reason"])
    for row in territory_audit:
        category = {
            "POSSIBLE_EXTRACTION_FAILURE": "Technical extraction failure",
            "MANUAL_REVIEW_REQUIRED": "Manual source verification",
            "GOVERNING_AGREEMENT_REFERENCE": "Governing agreement unavailable",
            "NOT_APPLICABLE_PENDING_CONFIRMATION": "Field applicability decision",
            "NO_SOURCE_EVIDENCE_FOUND": "Manual source verification",
        }.get(row["Classification"])
        if category:
            block(category, row["Metadata field"], row["Document"], row["Missing reason"])
    for row in obligation_report:
        if row["validation_status"] not in {"SOURCE_SUPPORTED", "REMOVAL_SUPPORTED"}:
            block("Manual source verification", "Obligation", row["document"], "Obligation candidate with open review issue")
    for result in production:
        statuses = result["metadata"].get("field_review_statuses") or {}
        for label in MAPPING_FIELDS:
            if statuses.get(label) in PENDING_STATUSES:
                block("Pending business mapping", label, result["file_name"], "Candidate awaiting approved dropdown value")
            elif statuses.get(label) == "NOT_FOUND":
                block("Field applicability decision" if result["metadata"].get("document_type", "").endswith("CONTACT_LIST")
                      else "Pending business mapping", label, result["file_name"],
                      "No candidate; mapping or applicability decision required")
        if result.get("status") != "PROCESSED":
            block("Processing failure", "All fields", result["file_name"], result.get("reason") or "")
    blocker_rows = sorted((
        {
            "Blocker category": category,
            "Metadata field": field,
            "Affected production documents": len(entry["documents"]),
            "Documents": "; ".join(sorted(entry["documents"], key=str.casefold)),
            "Examples of reason": " | ".join(sorted(entry["detail"])[:3]),
        }
        for (category, field), entry in blockers.items()
    ), key=lambda r: (-r["Affected production documents"], r["Blocker category"], r["Metadata field"]))
    for rank, row in enumerate(blocker_rows, start=1):
        row["Rank"] = rank
    category_totals = defaultdict(set)
    for (category, _), entry in blockers.items():
        category_totals[category] |= entry["documents"]
    for category in ("Technical extraction failure", "Manual source verification", "Pending business mapping",
                     "Governing agreement unavailable", "Field applicability decision", "Processing failure"):
        category_totals.setdefault(category, set())

    # ---------------------------------------------------------------- regressions
    regression_rows = []
    for row in territory_regression:
        critical = "YES" if row["Validation status"].startswith("REGRESSION") else "NO"
        regression_rows.append({
            "Source": "territory_protocol_regression.csv", "Document": row["Document"], "Field": row["Field"],
            "Baseline value": row["Previous value"], "Current value": row["New value"],
            "Change type": row["Change type"], "Source evidence": row["Source evidence"],
            "Validation result": row["Validation status"], "Critical regression": critical,
        })
    for row in obligation_report:
        if row["change_classification"] == "SCHEMA_ONLY_CHANGE":
            continue
        critical = "YES" if row["validation_status"].startswith("REGRESSION") or (
            row["change_classification"] == "OBLIGATION_REMOVED" and row["validation_status"] != "REMOVAL_SUPPORTED") else "NO"
        regression_rows.append({
            "Source": "final_obligation_regression_report.csv", "Document": row["document"], "Field": "Obligation",
            "Baseline value": text(row["previous_obligation"], 300), "Current value": text(row["current_obligation"], 300),
            "Change type": row["change_classification"], "Source evidence": text(row["source_evidence"], 300),
            "Validation result": row["validation_status"], "Critical regression": critical,
        })
    snapshots = sorted((OUT / "snapshots").glob("bulk_before_*/extraction_results.json"))
    baseline_path = snapshots[-1] if snapshots else None
    six_keys = {"Effective Date": "effective_date", "Main Business Agreement": "main_business_agreement",
                "Organization": "organization", "Products": "products",
                "Nature of Relationship": "nature_of_relationship", "Type of Document": "document_type"}
    six_changes = 0
    if baseline_path:
        with baseline_path.open(encoding="utf-8") as handle:
            baseline = {r["file_name"]: r for r in json.load(handle)}
        for name, result in by_name.items():
            old = (baseline.get(name) or {}).get("metadata") or {}
            for label, key in six_keys.items():
                old_status = (old.get("field_review_statuses") or {}).get(label)
                new_status = (result["metadata"].get("field_review_statuses") or {}).get(label)
                if old.get(key) != result["metadata"].get(key) or old_status != new_status:
                    six_changes += 1
                    regression_rows.append({
                        "Source": f"snapshot {baseline_path.parent.name}", "Document": name, "Field": label,
                        "Baseline value": text(old.get(key)), "Current value": text(result["metadata"].get(key)),
                        "Change type": f"{old_status} -> {new_status}", "Source evidence": "",
                        "Validation result": "CHANGED", "Critical regression": "YES" if populated(old.get(key)) else "NO",
                    })
        regression_rows.append({
            "Source": f"snapshot {baseline_path.parent.name}", "Document": "(all documents)",
            "Field": "Six validated fields", "Baseline value": "", "Current value": "",
            "Change type": f"{six_changes} value/status change(s)", "Source evidence": "",
            "Validation result": "UNCHANGED" if not six_changes else "CHANGED",
            "Critical regression": "NO" if not six_changes else "REVIEW",
        })
    critical_regressions = sum(1 for row in regression_rows if row["Critical regression"] == "YES")

    # ---------------------------------------------------------------- document readiness
    six_by_doc = defaultdict(list)
    for row in six:
        six_by_doc[row["Document"]].append(row)
    doc_rows = []
    for result in sorted(results, key=lambda r: r["file_name"].casefold()):
        name = result["file_name"]
        statuses = result["metadata"].get("field_review_statuses") or {}
        values = [statuses.get(label, "NOT_FOUND") for label, _, _ in FIELDS]
        extracted = values.count("EXTRACTED")
        review = values.count("REVIEW_REQUIRED")
        missing = values.count("NOT_FOUND")
        pending = sum(values.count(s) for s in PENDING_STATUSES)
        failures = [r for r in six_by_doc.get(name, []) if r["Validation result"] == "POSSIBLE_EXTRACTION_FAILURE"]
        if name.startswith("TEST_"):
            readiness = "EXCLUDED (synthetic fixture)"
        elif result.get("status") != "PROCESSED":
            readiness = "NOT_READY"
        elif review or missing or pending or failures:
            readiness = "CONDITIONALLY_READY"
        else:
            readiness = "READY"
        doc_rows.append({
            "Document name": name,
            "Production document": "NO" if name.startswith("TEST_") else "YES",
            "Document family": result["metadata"].get("document_type"),
            "Fields extracted": extracted,
            "Fields requiring review": review,
            "Missing fields": missing,
            "Pending mappings": pending,
            "Not applicable": values.count("NOT_APPLICABLE"),
            "Possible extraction failures": "; ".join(r["Metadata field"] for r in failures),
            "Processing status": result.get("status"),
            "Readiness status": readiness,
        })

    # ---------------------------------------------------------------- executive summary
    processed = sum(1 for r in production if r.get("status") == "PROCESSED")
    failed = len(production) - processed
    statuses_all = [
        (r["metadata"].get("field_review_statuses") or {}).get(label, "NOT_FOUND")
        for r in production for label, _, _ in FIELDS
    ]
    applicable_cells = sum(1 for s in statuses_all if s != "NOT_APPLICABLE")
    extracted_cells = statuses_all.count("EXTRACTED")
    technical_failures = len(category_totals["Technical extraction failure"])
    if failed or critical_regressions:
        recommendation = "NOT_READY"
    elif queue or category_totals["Pending business mapping"]:
        recommendation = "CONDITIONALLY_READY"
    else:
        recommendation = "READY"
    summary = [
        ("Report generated", datetime.now().isoformat(timespec="seconds")),
        ("Production documents", len(production)),
        ("Synthetic fixtures (excluded)", len(fixtures)),
        ("Successfully processed", processed),
        ("Failed documents", failed),
        ("Metadata fields assessed", len(FIELDS)),
        ("Overall extraction coverage (EXTRACTED / applicable field-document cells)",
         f"{extracted_cells}/{applicable_cells} ({100 * extracted_cells / applicable_cells:.1f}%)"),
        ("Review-required field records (pipeline status REVIEW_REQUIRED)", statuses_all.count("REVIEW_REQUIRED")),
        ("Manual review queue items", len(queue)),
        ("  of which HIGH priority", sum(1 for r in queue if r["Priority"] == "HIGH")),
        ("Pending business mappings (field-document cells)", sum(statuses_all.count(s) for s in PENDING_STATUSES)),
        ("Documents with possible technical extraction failure", technical_failures),
        ("Critical regressions", critical_regressions),
        ("Automated tests", "NOT RUN (--skip-tests)" if tests is None else
         f"{tests['tests_run']} run at {tests['executed_at']}: {tests['outcome']}"),
        ("Failing tests", "" if tests is None else "; ".join(tests["failing"]) or "none"),
        ("Readiness recommendation", recommendation),
        ("Basis", "No processing failures or critical regressions; extraction functioning. "
                  "Outstanding manual reviews and business approvals (mappings, applicability, governing "
                  "agreements) prevent READY." if recommendation == "CONDITIONALLY_READY" else
                  "See blockers."),
        ("Verification note", "All validation is deterministic source matching; no record is human-verified."),
    ]

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Executive Summary"
    sheet.append(["Metric", "Value"])
    for metric, value in summary:
        sheet.append([metric, value])
    style(sheet, (70, 110))
    rec_cell = [row for row in sheet.iter_rows(min_row=2) if row[0].value == "Readiness recommendation"][0][1]
    rec_cell.font = Font(bold=True, color="9C5700" if recommendation == "CONDITIONALLY_READY" else
                         "006100" if recommendation == "READY" else "9C0006")

    add_sheet(workbook, "Field Completion", list(completion[0]), completion, (24, 12, 10, 12, 10, 12, 10, 10, 12, 70))
    add_sheet(workbook, "Document Readiness", list(doc_rows[0]), doc_rows, (46, 10, 22, 10, 10, 10, 10, 10, 26, 12, 26))
    add_sheet(workbook, "Manual Review Queue",
              ["Document", "Field", "Current value", "Review reason", "Source page", "Evidence", "Priority",
               "Recommended action", "Validation result"],
              [r for r in queue if r["Document"] in production_names],
              (40, 20, 40, 60, 8, 60, 9, 45, 28))
    mapping_columns = ["Metadata Field", "Candidate Value", "Document Count", "Document Families",
                       "Example Document", "Approval Status", "Current Pipeline Statuses"]
    mapping_sheet_rows = [{column: row.get(column, "") for column in mapping_columns} for row in mapping_rows]
    for label in sorted(MAPPING_FIELDS):
        without = sum(1 for r in production
                      if not populated(r["metadata"].get(dict((f[0], f[2]) for f in FIELDS)[label])))
        mapping_sheet_rows.append({
            "Metadata Field": label, "Candidate Value": "(no candidate)", "Document Count": without,
            "Document Families": "", "Example Document": "",
            "Approval Status": "N/A - official value empty", "Current Pipeline Statuses": "NOT_FOUND",
        })
    add_sheet(workbook, "Business Mapping Dependencies", mapping_columns, mapping_sheet_rows,
              (22, 34, 10, 40, 40, 30, 40))
    add_sheet(workbook, "Regression Summary",
              ["Source", "Document", "Field", "Baseline value", "Current value", "Change type",
               "Source evidence", "Validation result", "Critical regression"],
              regression_rows, (30, 40, 20, 50, 50, 28, 50, 30, 10))
    category_rows = [
        {"Blocker category": category, "Affected production documents": len(documents),
         "Documents": "; ".join(sorted(documents, key=str.casefold))}
        for category, documents in sorted(category_totals.items(), key=lambda item: -len(item[1]))
    ]
    sheet = add_sheet(workbook, "Readiness Blockers",
                      ["Rank", "Blocker category", "Metadata field", "Affected production documents",
                       "Documents", "Examples of reason"],
                      blocker_rows, (6, 30, 22, 12, 80, 80))
    sheet.append([])
    sheet.append(["", "Category totals (unique documents)"])
    for row in category_rows:
        sheet.append(["", row["Blocker category"], "", row["Affected production documents"], row["Documents"]])

    path = OUT / "final_metadata_readiness_report.xlsx"
    workbook.save(path)

    print(f"Saved {path}")
    for metric, value in summary:
        print(f"  {metric}: {value}")
    print("\nField completion (production):")
    for row in completion:
        print(f"  {row['Field name']:<24} applicable={row['Total applicable documents']:<3} ext={row['Extracted']:<3} "
              f"cand={row['Candidate available']:<3} rev={row['Review required']:<3} pend={row['Pending approved mapping']:<3} "
              f"nf={row['Not found']:<3} na={row['Not applicable']:<3} pop={row['Population percentage']}%")
    print("\nBlocker categories (unique production documents):")
    for row in category_rows:
        print(f"  {row['Affected production documents']:>3}  {row['Blocker category']}")
    print("\nDocument readiness:", dict(Counter(r["Readiness status"] for r in doc_rows)))
    print("Manual review queue by priority:", dict(Counter(r["Priority"] for r in queue)))
    print("Manual review queue by field:", dict(Counter(r["Field"] for r in queue)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
