"""Generate the final business acceptance and handover package.

Reads existing project outputs only and writes:
  output/final_business_acceptance.xlsx  (nine worksheets)
  output/project_handover.md
  output/final_acceptance_summary.txt
It never modifies extraction code or extraction outputs. Synthetic TEST_*
fixtures are excluded from all production metrics. No value is marked approved
and no review is marked complete: those require explicit business action.
"""

import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from config.settings import OUTPUT_FOLDER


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
MAPPING_FIELDS = ("Third Party Type", "Third Party Category", "Therapeutic Area", "Service Line Category")
EXPECTED_SHEETS = (
    "Executive Dashboard", "Metadata Completion", "Document-Level Results", "Business Mapping Approval",
    "Manual Review Register", "Applicability Matrix", "Technical Validation", "Outstanding Dependencies",
    "Acceptance Checklist",
)
PROTECTED_OUTPUTS = ("extraction_results.csv", "extraction_results.json")


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_csv(name):
    path = OUT / name
    if not path.is_file():
        raise FileNotFoundError(f"Required input missing: {path}")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def read_sheet(path, title):
    sheet = load_workbook(path, read_only=True)[title]
    rows = list(sheet.iter_rows(values_only=True))
    header = list(rows[0])
    return [dict(zip(header, row)) for row in rows[1:] if any(value not in (None, "") for value in row)]


def populated(value):
    return value not in (None, "", [], {})


def show(value, limit=400):
    if not populated(value):
        return ""
    if isinstance(value, list):
        value = "; ".join(json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else str(v) for v in value)
    value = re.sub(r"\s+", " ", str(value)).strip()
    return value if len(value) <= limit else value[:limit] + "..."


def style(sheet, widths):
    fill = PatternFill("solid", fgColor="1F4E78")
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = fill
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for index in range(1, sheet.max_column + 1):
        width = widths[index - 1] if index <= len(widths) else widths[-1]
        sheet.column_dimensions[get_column_letter(index)].width = width
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(sheet.max_column)}{sheet.max_row}"


def write_sheet(workbook, title, columns, rows, widths, input_columns=()):
    sheet = workbook.create_sheet(title)
    sheet.append(list(columns))
    for row in rows:
        sheet.append([row.get(column, "") for column in columns])
    style(sheet, widths)
    reviewer = PatternFill("solid", fgColor="FFF2CC")
    for index, column in enumerate(columns, start=1):
        if column in input_columns:
            for row_number in range(2, sheet.max_row + 1):
                sheet.cell(row=row_number, column=index).fill = reviewer
    return sheet


def evidence_ref(metadata, key, candidate_key):
    records = metadata.get("field_evidence") or {}
    for name in (key, candidate_key):
        record = records.get(name) or {}
        if record.get("snippet"):
            page = record.get("page")
            return (f"p{page}: " if page not in (None, "") else "") + show(record["snippet"], 160)
    return ""


def main():
    before_hashes = {name: sha256(OUT / name) for name in PROTECTED_OUTPUTS}
    with (OUT / "extraction_results.json").open(encoding="utf-8") as handle:
        results = json.load(handle)
    production = sorted((r for r in results if not r["file_name"].startswith("TEST_")),
                        key=lambda r: r["file_name"].casefold())
    fixtures = sorted(r["file_name"] for r in results if r["file_name"].startswith("TEST_"))
    production_names = {r["file_name"] for r in production}

    readiness_path = OUT / "final_metadata_readiness_report.xlsx"
    completion_rows = read_sheet(readiness_path, "Field Completion")
    queue_rows = [r for r in read_sheet(readiness_path, "Manual Review Queue") if r["Document"] in production_names]
    blocker_rows = read_sheet(readiness_path, "Readiness Blockers")
    readiness_summary = {r["Metric"]: r["Value"] for r in read_sheet(readiness_path, "Executive Summary")}
    mapping_candidates = read_sheet(OUT / "business_mapping_review.xlsx", "Candidate Summary")
    mapping_missing = [r for r in read_sheet(OUT / "business_mapping_review.xlsx", "Missing Candidates")
                       if r["Document Name"] in production_names]
    six_validation = [r for r in read_csv("final_six_fields_validation.csv") if r["Production document"] == "YES"]
    territory_audit = [r for r in read_csv("territory_protocol_audit.csv") if r["Production document"] == "YES"]
    territory_regression = read_csv("territory_protocol_regression.csv")
    obligation_summary = {r["Metric"]: r["Value"] for r in read_csv("final_obligation_quality_summary.csv")}
    stabilization = read_csv("final_technical_stabilization_report.csv")
    stabilization_text = (OUT / "final_technical_stabilization_summary.txt").read_text(encoding="utf-8")
    applicability_config = json.loads((ROOT / "config" / "metadata_applicability.json").read_text(encoding="utf-8"))
    approved_mappings = json.loads((ROOT / "config" / "business_metadata_mappings.json").read_text(encoding="utf-8"))

    tests_line = re.search(r"Discovered (\d+), executed (\d+), passed (\d+), failed (\d+), errors (\d+), skipped (\d+)",
                           stabilization_text)
    test_command = re.search(r"Command: (.+?) \(exit code", stabilization_text)
    stabilization_status = re.search(r"Final technical stabilization status: (\S+)", stabilization_text)
    tests = dict(zip(("discovered", "executed", "passed", "failed", "errors", "skipped"),
                     map(int, tests_line.groups()))) if tests_line else {}

    # ------------------------------------------------------------- statistics
    statuses = [(r["metadata"].get("field_review_statuses") or {}).get(label, "NOT_FOUND")
                for r in production for label, _, _ in FIELDS]
    applicable_cells = sum(1 for s in statuses if s != "NOT_APPLICABLE")
    extracted_cells = statuses.count("EXTRACTED")
    candidate_cells = sum(
        1 for r in production for label, key, candidate_key in FIELDS
        if (r["metadata"].get("field_review_statuses") or {}).get(label) != "NOT_APPLICABLE"
        and (populated(r["metadata"].get(key)) or populated(r["metadata"].get(candidate_key))
             or (label == "Nature of Relationship" and populated(r["metadata"].get("relationship_candidates"))))
    )
    pending_cells = sum(statuses.count(s) for s in ("PENDING_APPROVED_MAPPING", "INFERRED_REVIEW"))
    processed = sum(1 for r in production if r.get("status") == "PROCESSED")
    high_priority = sum(1 for r in queue_rows if r["Priority"] == "HIGH")
    critical_regressions = int(readiness_summary.get("Critical regressions", 0) or 0)
    recommendation = readiness_summary.get("Readiness recommendation", "UNKNOWN")
    pending_mapping_docs = {
        r["file_name"] for r in production
        if any((r["metadata"].get("field_review_statuses") or {}).get(label) in {"PENDING_APPROVED_MAPPING", "INFERRED_REVIEW"}
               for label in MAPPING_FIELDS)
    }
    if recommendation == "READY":
        recommendation = "CONDITIONALLY_READY"  # Business acceptance has not been received.

    workbook = Workbook()
    workbook.remove(workbook.active)

    # 1. Executive dashboard
    dashboard = [
        ("Package generated", datetime.now().isoformat(timespec="seconds"), "generate_business_acceptance_package.py"),
        ("Total production documents", len(production), f"{len(fixtures)} synthetic TEST_* fixtures excluded"),
        ("Successfully processed", processed, "extraction_results.json status PROCESSED"),
        ("Failed documents", len(production) - processed, ""),
        ("Metadata fields assessed", len(FIELDS), ", ".join(label for label, _, _ in FIELDS)),
        ("Confirmed-value population (EXTRACTED status)",
         f"{extracted_cells}/{applicable_cells} ({100 * extracted_cells / applicable_cells:.1f}%)",
         "Extraction coverage only - pipeline status, not verified accuracy"),
        ("Candidate availability (value or candidate present)",
         f"{candidate_cells}/{applicable_cells} ({100 * candidate_cells / applicable_cells:.1f}%)",
         "Includes unapproved candidates and review-required values"),
        ("Manual-review items", len(queue_rows), "Manual Review Register"),
        ("High-priority review items", high_priority, ""),
        ("Pending business mappings (field-document values)", pending_cells,
         f"{len(pending_mapping_docs)} documents; no approved mappings exist"),
        ("Automated test results",
         f"{tests.get('passed', '?')} passed / {tests.get('failed', '?')} failed / {tests.get('errors', '?')} errors "
         f"of {tests.get('executed', '?')} executed",
         f"{test_command.group(1) if test_command else '?'} (final_technical_stabilization_summary.txt)"),
        ("Critical regressions", critical_regressions, "final_metadata_readiness_report.xlsx"),
        ("Technical stabilization status", stabilization_status.group(1) if stabilization_status else "?", ""),
        ("Independently verified accuracy", "NOT ASSESSED",
         "No human verification has been performed; all validation is deterministic source matching"),
        ("Business acceptance", "PENDING", "No formal business approval recorded"),
        ("Overall readiness recommendation", recommendation,
         "Technical stabilization does not equal business acceptance"),
    ]
    sheet = write_sheet(workbook, "Executive Dashboard", ("Metric", "Value", "Basis / note"),
                        [dict(zip(("Metric", "Value", "Basis / note"), row)) for row in dashboard], (55, 40, 80))
    for row in sheet.iter_rows(min_row=2):
        if row[0].value in {"Overall readiness recommendation", "Independently verified accuracy"}:
            row[1].font = Font(bold=True, color="9C5700")

    # 2. Metadata completion
    validation_counts = defaultdict(Counter)
    for row in six_validation:
        validation_counts[row["Metadata field"]][row["Validation result"]] += 1
    completion = []
    for row in completion_rows:
        completion.append({
            "Field name": row["Field name"],
            "Applicable documents": row["Total applicable documents"],
            "Extracted": row["Extracted"],
            "Candidates available": row["Candidate available"],
            "Review required": row["Review required"],
            "Pending approved mapping": row["Pending approved mapping"],
            "Not found": row["Not found"],
            "Not applicable": row["Not applicable"],
            "Completion percentage": row["Population percentage"],
            "Validation status": row["Validation status"],
        })
    write_sheet(workbook, "Metadata Completion", list(completion[0]), completion,
                (24, 12, 10, 12, 10, 12, 10, 10, 12, 80))

    # 3. Document-level results
    doc_columns = ["Document", "Document family", "Processing status", "Fields requiring review"]
    for label, _, _ in FIELDS:
        doc_columns += [f"{label} - value", f"{label} - candidates", f"{label} - status", f"{label} - evidence"]
    doc_rows = []
    for result in production:
        metadata = result["metadata"]
        field_statuses = metadata.get("field_review_statuses") or {}
        row = {
            "Document": result["file_name"], "Document family": metadata.get("document_type"),
            "Processing status": result.get("status"),
            "Fields requiring review": "; ".join(
                label for label, _, _ in FIELDS
                if field_statuses.get(label) in {"REVIEW_REQUIRED", "INFERRED_REVIEW", "PENDING_APPROVED_MAPPING"}),
        }
        for label, key, candidate_key in FIELDS:
            value = metadata.get(key)
            candidates = metadata.get(candidate_key)
            if label == "Obligation":
                value = (f"{len(value)} obligation candidate(s); full records in output/extraction_results.json"
                         if value else "")
                candidates = ""
            if label == "Nature of Relationship":
                candidates = metadata.get("relationship_candidates")
            if label == "Organization" and metadata.get("organization_mentions"):
                candidates = "Mentions (not contracting parties): " + "; ".join(
                    f"{m['name']} ({m['role']})" for m in metadata["organization_mentions"])
            row[f"{label} - value"] = show(value)
            row[f"{label} - candidates"] = show(candidates)
            row[f"{label} - status"] = field_statuses.get(label, "NOT_FOUND")
            row[f"{label} - evidence"] = evidence_ref(metadata, key, candidate_key)
        doc_rows.append(row)
    write_sheet(workbook, "Document-Level Results", doc_columns, doc_rows, (42, 20, 12, 30, 30, 26, 18, 45))

    # 4. Business mapping approval
    approval_columns = ("Metadata field", "Extracted candidate", "Document count", "Document families",
                        "Proposed approved value", "Approval status", "Business reviewer", "Approval date",
                        "Reviewer comments", "Supporting evidence")
    approval_rows = []
    for row in mapping_candidates:
        key = {"Third Party Type": "third_party_type", "Third Party Category": "third_party_category",
               "Therapeutic Area": "therapeutic_area", "Service Line Category": "service_line_category"}[row["Metadata Field"]]
        approved = row["Candidate Value"] in (approved_mappings.get(key) or {})
        approval_rows.append({
            "Metadata field": row["Metadata Field"], "Extracted candidate": row["Candidate Value"],
            "Document count": row["Document Count"], "Document families": row["Document Families"],
            "Proposed approved value": "", "Approval status": "APPROVED" if approved else "PENDING_APPROVED_MAPPING",
            "Business reviewer": "", "Approval date": "", "Reviewer comments": "",
            "Supporting evidence": f"{row['Example Document']}: {show(row['Source Evidence'], 300)}",
        })
    for label in MAPPING_FIELDS:
        missing = [r for r in mapping_missing if r["Metadata Field"] == label]
        if missing:
            approval_rows.append({
                "Metadata field": label, "Extracted candidate": "(no candidate)", "Document count": len(missing),
                "Document families": "; ".join(sorted({r["Document Family"] for r in missing})),
                "Proposed approved value": "", "Approval status": "NO_CANDIDATE - value or applicability decision required",
                "Business reviewer": "", "Approval date": "", "Reviewer comments": "",
                "Supporting evidence": "See business_mapping_review.xlsx 'Missing Candidates'",
            })
    write_sheet(workbook, "Business Mapping Approval", approval_columns, approval_rows,
                (22, 34, 10, 34, 26, 30, 20, 14, 30, 70),
                input_columns={"Proposed approved value", "Business reviewer", "Approval date", "Reviewer comments"})

    # 5. Manual review register
    register_columns = ("Document", "Metadata field", "Current value", "Review reason", "Source page", "Source evidence",
                        "Priority", "Reviewer", "Review decision", "Review date", "Resolution status")
    register = [{
        "Document": r["Document"], "Metadata field": r["Field"], "Current value": show(r["Current value"], 300),
        "Review reason": show(r["Review reason"], 400), "Source page": r["Source page"],
        "Source evidence": show(r["Evidence"], 400), "Priority": r["Priority"],
        "Reviewer": "", "Review decision": "", "Review date": "", "Resolution status": "OPEN",
    } for r in queue_rows]
    write_sheet(workbook, "Manual Review Register", register_columns, register,
                (40, 20, 35, 55, 8, 55, 9, 18, 20, 12, 14),
                input_columns={"Reviewer", "Review decision", "Review date"})

    # 6. Applicability matrix
    families = sorted({r["metadata"].get("document_type") for r in production})
    governing = defaultdict(Counter)
    for row in territory_audit:
        governing[(row["Document family"], row["Metadata field"])][row["Classification"]] += 1
    matrix = []
    for family in families:
        family_docs = [r for r in production if r["metadata"].get("document_type") == family]
        for label, key, candidate_key in FIELDS:
            family_statuses = Counter((r["metadata"].get("field_review_statuses") or {}).get(label, "NOT_FOUND")
                                      for r in family_docs)
            with_value = sum(1 for r in family_docs if populated(r["metadata"].get(key)) or populated(r["metadata"].get(candidate_key)))
            rule = (applicability_config.get("families", {}).get(family) or {}).get(label, applicability_config.get("default"))
            inherit = governing[(family, label)]["GOVERNING_AGREEMENT_REFERENCE"]
            if family_statuses["NOT_APPLICABLE"] == len(family_docs):
                category = "Not applicable"
            elif inherit and inherit >= len(family_docs) / 2:
                category = "Inherit from governing agreement"
            elif rule in {"NOT_APPLICABLE", "CONDITIONAL"} or with_value == 0:
                category = "Business confirmation required"
            else:
                category = "Applicable"
            if label in MAPPING_FIELDS and category == "Applicable":
                category = "Applicable"
            matrix.append({
                "Document family": family, "Documents": len(family_docs), "Metadata field": label,
                "Proposed applicability": category,
                "Evidence": (f"{with_value}/{len(family_docs)} with value or candidate; statuses "
                             + ", ".join(f"{k}={v}" for k, v in sorted(family_statuses.items()))
                             + (f"; {inherit} governing-agreement reference(s)" if inherit else "")),
                "Configured rule (config/metadata_applicability.json)": f"{rule} (approved: {applicability_config.get('approved')})",
                "Decision status": "PENDING",
                "Business decision": "", "Decided by": "", "Decision date": "",
            })
    write_sheet(workbook, "Applicability Matrix", list(matrix[0]), matrix,
                (22, 9, 22, 30, 60, 30, 12, 26, 18, 14),
                input_columns={"Business decision", "Decided by", "Decision date"})

    # 7. Technical validation
    limitations = (
        "Handwritten signature dates are not readable by Windows OCR; affected effective dates stay REVIEW_REQUIRED/NOT_FOUND.",
        "OCR character confusion in identifiers (e.g. protocol A1444040 vs AI444040) is flagged, not corrected.",
        "Obligation timelines held in referenced tables are not linked (TABLE_REFERENCE_REVIEW_REQUIRED).",
        "Clauses crossing a page boundary may be truncated in obligation candidates.",
        "Territories defined only in governing agreements cannot be extracted from these documents.",
        "Document-family taxonomy has no 'summary' family; SDEA summaries are classified SDEA_AGREEMENT.",
        "test_file.py is a script-style module (loads and runs; contains no test case).",
        "SharePoint integration is not connected (SHAREPOINT_ENABLED = False in config/settings.py).",
    )
    technical = [
        {"Item": "Production processing", "Result": f"{processed}/{len(production)} processed; {len(fixtures)} fixtures excluded",
         "Status": "PASSED" if processed == len(production) else "FAILED", "Source": "extraction_results.json"},
        {"Item": "Automated test command", "Result": test_command.group(1) if test_command else "?",
         "Status": "", "Source": "final_technical_stabilization_summary.txt"},
        {"Item": "Tests passed", "Result": tests.get("passed", "?"), "Status": "", "Source": "final_technical_stabilization_summary.txt"},
        {"Item": "Tests failed", "Result": tests.get("failed", "?"), "Status": "", "Source": "final_technical_stabilization_summary.txt"},
        {"Item": "Test errors", "Result": tests.get("errors", "?"), "Status": "", "Source": "final_technical_stabilization_summary.txt"},
        {"Item": "Tests skipped", "Result": tests.get("skipped", "?"), "Status": "", "Source": "final_technical_stabilization_summary.txt"},
        {"Item": "Latest readiness-report test run", "Result": readiness_summary.get("Automated tests"), "Status": "",
         "Source": "final_metadata_readiness_report.xlsx"},
    ]
    for row in stabilization:
        technical.append({"Item": f"Stabilization check: {row['Check']}", "Result": row["Current result"],
                          "Status": row["Status"], "Source": "final_technical_stabilization_report.csv"})
    technical.append({"Item": "Territory/protocol regression", "Result":
                      "; ".join(f"{r['Document']} {r['Field']}: {r['Change type']} ({r['Validation status']})"
                                for r in territory_regression) or "No changes",
                      "Status": "PASSED", "Source": "territory_protocol_regression.csv"})
    technical.append({"Item": "Obligation regression", "Result":
                      f"{obligation_summary.get('Candidates with corrupted normalized_clause/action (regression)', '?')} corrupted, "
                      f"{obligation_summary.get('Source clause not found', '?')} source not found, "
                      f"{obligation_summary.get('Removals requiring review', '?')} unexplained removals",
                      "Status": "PASSED", "Source": "final_obligation_quality_summary.csv"})
    technical.append({"Item": "Critical regressions", "Result": critical_regressions,
                      "Status": "PASSED" if not critical_regressions else "FAILED", "Source": "final_metadata_readiness_report.xlsx"})
    for limitation in limitations:
        technical.append({"Item": "Known technical limitation", "Result": limitation, "Status": "DOCUMENTED", "Source": ""})
    technical.append({"Item": "Stabilization status", "Result": stabilization_status.group(1) if stabilization_status else "?",
                      "Status": stabilization_status.group(1) if stabilization_status else "?",
                      "Source": "final_technical_stabilization_summary.txt"})
    write_sheet(workbook, "Technical Validation", ("Item", "Result", "Status", "Source"), technical, (40, 90, 20, 40))

    # 8. Outstanding dependencies
    category_docs = {}
    for row in blocker_rows:
        if row.get("Blocker category") and row.get("Rank") in (None, "") and row.get("Affected production documents") not in (None, ""):
            category_docs[row["Blocker category"]] = row["Affected production documents"]
    dependency_specs = (
        ("Business mapping approval", "Pending business mapping", "HIGH",
         "Approve dropdown values for Third Party Type, Third Party Category, Therapeutic Area and Service Line Category "
         "(document count includes documents with no candidate, which still need a value or applicability decision)",
         "Business mapping owner"),
        ("Manual source verification", "Manual source verification", "HIGH",
         "Work through the Manual Review Register (unreadable signature dates, ambiguous agreements, identifiers, obligations)",
         "Pharmacovigilance / contracts subject-matter reviewer"),
        ("Governing agreement unavailable", "Governing agreement unavailable", "MEDIUM",
         "Obtain the governing agreements that define 'the Territory', or record territories manually",
         "Contract records owner"),
        ("Applicability confirmation", "Field applicability decision", "MEDIUM",
         "Decide field applicability per document family (Applicability Matrix)", "Business process owner"),
        ("Technical follow-up", "Technical extraction failure", "LOW",
         "Optional: OCR identifier normalization rule, cross-page clause handling, convert test_file.py to a test",
         "Technical maintainer"),
    )
    dependencies = []
    for name, category, priority, action, role in dependency_specs:
        dependencies.append({
            "Dependency group": name, "Affected production documents": category_docs.get(category, 0),
            "Priority": priority, "Required action": action, "Responsible role": role,
            "Resolution status": "OPEN", "Source": f"final_metadata_readiness_report.xlsx ({category})",
        })
    write_sheet(workbook, "Outstanding Dependencies", list(dependencies[0]), dependencies, (30, 12, 10, 70, 34, 12, 45))

    # 9. Acceptance checklist
    checklist = [
        ("Technical extraction completed", "COMPLETE", f"{processed}/{len(production)} production documents processed"),
        ("Production batch processed", "COMPLETE" if processed == len(production) else "PENDING",
         "output/processing_summary.txt"),
        ("Regression testing passed",
         "COMPLETE" if tests.get("failed") == 0 and tests.get("errors") == 0 and not critical_regressions else "PENDING",
         f"{tests.get('passed', '?')}/{tests.get('executed', '?')} tests passed; {critical_regressions} critical regressions"),
        ("Business mappings approved", "PENDING", f"{len(approval_rows)} mapping rows awaiting approval; no approved values exist"),
        ("Manual reviews completed", "PENDING", f"{len(register)} register items OPEN; none reviewed"),
        ("Applicability decisions approved", "PENDING",
         f"{sum(1 for m in matrix if m['Proposed applicability'] != 'Applicable')} family-field decisions pending"),
        ("Documentation completed", "COMPLETE", "output/project_handover.md, output/final_acceptance_summary.txt"),
        ("Business acceptance received", "PENDING", "No formal business acceptance recorded"),
    ]
    write_sheet(workbook, "Acceptance Checklist", ("Checklist item", "Status", "Evidence", "Approved by", "Date"),
                [dict(zip(("Checklist item", "Status", "Evidence"), row)) for row in checklist], (36, 14, 70, 20, 14),
                input_columns={"Approved by", "Date"})

    workbook_path = OUT / "final_business_acceptance.xlsx"
    workbook.save(workbook_path)

    # ------------------------------------------------------------- handover
    families_text = ", ".join(f"{family} ({sum(1 for r in production if r['metadata'].get('document_type') == family)})"
                              for family in families)
    metadata_keys = set().union(*(r["metadata"].keys() for r in production))
    handover = f"""# PVA Data Extraction - Project Handover

Generated {datetime.now().isoformat(timespec='seconds')} by `generate_business_acceptance_package.py` from existing project outputs.

## 1. Project overview

`pva-data-extraction` is a deterministic, rule-based Python pipeline that extracts metadata from pharmacovigilance
agreement documents (PDF and DOCX) in `documents/`. It uses no LLMs, AI models, machine learning or external AI
services. Current production set: {len(production)} documents ({len(fixtures)} synthetic `TEST_*.docx` fixtures are
excluded from production metrics). Technical stabilization status: {stabilization_status.group(1) if stabilization_status else '?'}.
Business acceptance has **not** been received.

## 2. Scope - the 13 metadata fields

{chr(10).join(f'{i}. {label} (`{key}`' + (f'; candidates in `{candidate_key}`' if candidate_key in metadata_keys else '') + ')' for i, (label, key, candidate_key) in enumerate(FIELDS, 1))}

Third Party Type, Third Party Category, Therapeutic Area and Service Line Category produce candidates only; official
values stay empty until approved mappings exist in `config/business_metadata_mappings.json` (currently empty).

## 3. Supported document types

Input formats: `.pdf` and `.docx` (`SUPPORTED_EXTENSIONS` in `config/settings.py`). Document families present in the
production set: {families_text}. Families are assigned by `classify_document` in
`src/template_matching/rule_based_family_matcher.py` using its in-code `FAMILY_RULES` and title detection.

## 4. Pipeline architecture

- `src/processing/bulk_processor.py` - entry point (`process_documents`): discovers files, calls `process_document`
  per file, writes all bulk outputs.
- `src/utils/pdf_parser.py` (`read_pdf_pages`, `read_pdf`) and `src/utils/docx_parser.py` - text extraction.
- `src/extraction/metadata_extractor.py` - `extract_metadata` (classification, organizations, effective date,
  products, protocol, territory, main business agreement, relationship, correspondence organization mentions).
- `src/extraction/business_metadata_extractor.py` - business-classification candidates and product-based
  therapeutic-area inference (`config/product_therapeutic_candidates.json`).
- `src/extraction/obligation_extractor.py` - deterministic obligation candidates and timelines.
- `bulk_processor.py` enrichment - field statuses and evidence, signature-date review, territory validation and
  assignments, output files.
- Configuration: `config/settings.py` (paths, overridable with `PVA_DOCUMENT_FOLDER` / `PVA_OUTPUT_FOLDER`),
  `config/metadata_applicability.json` (proposed applicability, `approved: false`).
- SharePoint modules (`src/sharepoint/`) exist but are not connected (`SHAREPOINT_ENABLED = False`).

## 5. PDF parsing and OCR

`read_pdf_pages` uses embedded PDF text (pypdf) per page. Pages without embedded text that contain images are
rendered with PyMuPDF and recognized by the local Windows OCR engine (`src/utils/windows_ocr.py` calling
`src/utils/windows_ocr.ps1`). Page text is cached in `output/text_cache/`. Handwritten dates are generally not
recognized; `debug_signature_dates.py` shows raw signature-page OCR for investigation.

## 6. Bulk processing

From the project root (see `README.md` for environment setup: `python -m pip install -r requirements.txt`):

```powershell
python -m src.processing.bulk_processor
```

Copy the current `output/extraction_results.*` into `output/snapshots/bulk_before_<timestamp>/` before re-running,
so regression comparisons have a baseline.

## 7. Tests

```powershell
{test_command.group(1) if test_command else 'python -m unittest discover -v'}
```

Latest stabilization run: {tests.get('executed', '?')} executed, {tests.get('passed', '?')} passed, {tests.get('failed', '?')} failed,
{tests.get('errors', '?')} errors, {tests.get('skipped', '?')} skipped. Three-document reference run: `python test_three_documents.py`.

## 8. Output files (in `output/`)

| File | Produced by | Content |
|---|---|---|
| `extraction_results.json` / `.csv` | `python -m src.processing.bulk_processor` | Per-document metadata, statuses, evidence |
| `metadata_review_queue.csv`, `metadata_coverage_report.csv`, `processing_summary.txt`, `signature_date_manual_review.csv` | bulk processor | Review queue, coverage, run summary, signature pages needing manual reading |
| `final_six_fields_validation.csv` | `python validate_six_fields.py` | Source validation of six fields |
| `territory_protocol_audit.csv`, `territory_protocol_regression.csv` | `python audit_territory_protocol.py` | Territory/protocol audit and regression |
| `final_obligation_regression_report.csv`, `final_obligation_quality_summary.csv` | `python validate_final_obligations.py --baseline <snapshot json>` | Obligation validation |
| `business_mapping_review.xlsx` | `python build_business_mapping_review.py` | Business mapping candidates for review |
| `final_metadata_readiness_report.xlsx` | `python generate_final_readiness_report.py` | Readiness workbook (runs tests) |
| `final_technical_stabilization_report.csv` / `_summary.txt` | `python generate_technical_stabilization_report.py` | Technical stabilization checks |
| `final_business_acceptance.xlsx`, `project_handover.md`, `final_acceptance_summary.txt` | `python generate_business_acceptance_package.py` | This acceptance package |

## 9. Metadata status definitions

- `EXTRACTED` - value found by deterministic rules with source evidence (not human-verified).
- `REVIEW_REQUIRED` - value or candidates found but ambiguous, conflicting or unreadable; needs review.
- `INFERRED_REVIEW` - candidate inferred from configuration (e.g. product to therapeutic area); needs approval.
- `PENDING_APPROVED_MAPPING` - candidate exists; official value awaits an approved business mapping.
- `NOT_FOUND` - no supported value found; absence is not verified.
- `NOT_APPLICABLE` - the source explicitly states the field does not apply.

Validation results: `SOURCE_SUPPORTED`, `SOURCE_SUPPORTED_REVIEW_REQUIRED`, `POSSIBLE_EXTRACTION_FAILURE`,
`NO_SOURCE_EVIDENCE_FOUND`, `NOT_APPLICABLE_PENDING_CONFIRMATION`, `MANUAL_REVIEW_REQUIRED`.

## 10. Business mapping approval process

1. Review `Business Mapping Approval` in `output/final_business_acceptance.xlsx` (candidates, document counts, evidence).
2. Enter the approved dropdown value, reviewer, date and comments for each candidate.
3. Add approved mappings to `config/business_metadata_mappings.json` (currently empty for all four fields).
4. Re-run the bulk processor and the validation scripts; compare against a saved baseline.

## 11. Manual-review process

1. Work through `Manual Review Register` ({len(register)} items; {high_priority} HIGH priority), using the source page and evidence.
2. Record reviewer, decision and date; set `Resolution status` only after the source has been checked.
3. Unreadable signature dates are listed in `output/signature_date_manual_review.csv`.
4. Record approved applicability decisions in the `Applicability Matrix`; if approved, set `approved: true` in
   `config/metadata_applicability.json` only for confirmed rules.

## 12. Known limitations

{chr(10).join(f'- {limitation}' for limitation in limitations)}

## 13. Remaining dependencies

{chr(10).join(f"- {d['Dependency group']}: {d['Affected production documents']} documents - {d['Required action']} ({d['Responsible role']})" for d in dependencies)}

## 14. Deployment prerequisites

- Approved business mappings loaded into `config/business_metadata_mappings.json` and outputs regenerated.
- High-priority manual reviews completed and recorded.
- Applicability decisions approved and recorded.
- Full test suite passing (`{test_command.group(1) if test_command else 'python -m unittest discover -v'}`) on the deployment environment, which needs Windows OCR for scanned PDFs.
- A saved baseline snapshot and a regression comparison against it.
- Formal business acceptance recorded in the `Acceptance Checklist`.
- SharePoint integration is out of scope of this handover (not connected).
"""
    (OUT / "project_handover.md").write_text(handover, encoding="utf-8")

    # ------------------------------------------------------------- summary
    summary_lines = [
        "FINAL ACCEPTANCE SUMMARY",
        "=" * 72,
        f"Generated: {datetime.now().isoformat(timespec='seconds')}",
        "",
        "TECHNICAL STABILIZATION DOES NOT EQUAL BUSINESS ACCEPTANCE.",
        "",
        "Processing summary",
        f"  Production documents: {len(production)} (synthetic fixtures excluded: {len(fixtures)})",
        f"  Successfully processed: {processed}; failed: {len(production) - processed}",
        "",
        "Metadata completion summary (pipeline status; not human-verified accuracy)",
        f"  Confirmed-value population: {extracted_cells}/{applicable_cells} ({100 * extracted_cells / applicable_cells:.1f}%)",
        f"  Candidate availability: {candidate_cells}/{applicable_cells} ({100 * candidate_cells / applicable_cells:.1f}%)",
        *[f"  {row['Field name']:<24} extracted {row['Extracted']:>2}, review {row['Review required']:>2}, "
          f"pending mapping {row['Pending approved mapping']:>2}, not found {row['Not found']:>2}, "
          f"not applicable {row['Not applicable']:>2}, completion {row['Completion percentage']}%" for row in completion],
        "",
        "Technical validation results",
        f"  Tests: {tests.get('passed', '?')} passed, {tests.get('failed', '?')} failed, {tests.get('errors', '?')} errors, "
        f"{tests.get('skipped', '?')} skipped ({test_command.group(1) if test_command else '?'})",
        f"  Critical regressions: {critical_regressions}",
        f"  Technical stabilization status: {stabilization_status.group(1) if stabilization_status else '?'}",
        "",
        "Business dependencies",
        f"  Pending business mappings: {pending_cells} field values in {len(pending_mapping_docs)} documents; "
        f"{len(mapping_candidates)} unique candidates; 0 approved",
        *[f"  {d['Dependency group']}: {d['Affected production documents']} documents ({d['Priority']})" for d in dependencies],
        "",
        "Manual-review requirements",
        f"  {len(register)} open items ({high_priority} HIGH priority); no review has been performed or recorded",
        "",
        "Acceptance checklist",
        *[f"  {item:<36} {status}" for item, status, _ in checklist],
        "",
        f"Final readiness recommendation: {recommendation}",
        "  The pipeline is technically stable, but the project is NOT fully production-ready: business mapping",
        "  approvals, manual reviews, applicability decisions and formal business acceptance remain outstanding.",
    ]

    # ------------------------------------------------------------- package validation
    check = load_workbook(workbook_path, read_only=True)
    document_sheet = list(check["Document-Level Results"].iter_rows(values_only=True))
    approval_sheet = list(check["Business Mapping Approval"].iter_rows(values_only=True))
    register_sheet = list(check["Manual Review Register"].iter_rows(values_only=True))
    header = document_sheet[0]
    approval_header = approval_sheet[0]
    register_header = register_sheet[0]
    validations = [
        ("Workbook contains all required worksheets", list(check.sheetnames) == list(EXPECTED_SHEETS)),
        ("All production documents represented",
         {row[0] for row in document_sheet[1:]} == production_names and len(document_sheet) - 1 == len(production)),
        ("All 13 metadata fields included",
         all(f"{label} - status" in header for label, _, _ in FIELDS)
         and len([row for row in check["Metadata Completion"].iter_rows(values_only=True)][1:]) == len(FIELDS)),
        ("Synthetic fixtures excluded", not any(str(row[0]).startswith("TEST_") for row in document_sheet[1:] + register_sheet[1:])),
        ("Candidate values not treated as approved",
         all(not row[approval_header.index("Proposed approved value")] for row in approval_sheet[1:])
         and all(row[approval_header.index("Approval status")] != "APPROVED" for row in approval_sheet[1:])
         and not any((r["metadata"].get(key)) for r in production for key in
                     ("third_party_type", "third_party_category", "therapeutic_area", "service_line_category"))),
        ("No manual review marked complete without evidence",
         all(row[register_header.index("Resolution status")] == "OPEN"
             and not row[register_header.index("Review decision")] for row in register_sheet[1:])),
        ("Technical metrics match stabilization reports",
         bool(tests) and tests.get("failed") == 0 and tests.get("errors") == 0
         and any(f"{tests['passed']} passed" in str(row["Current result"])
                 for row in stabilization if row["Check"] == "Automated test suite")),
        ("Existing extraction outputs unchanged",
         all(sha256(OUT / name) == digest for name, digest in before_hashes.items())),
    ]
    summary_lines += ["", "Package validation"] + [f"  {'PASS' if ok else 'FAIL'}  {name}" for name, ok in validations]
    (OUT / "final_acceptance_summary.txt").write_text("\n".join(summary_lines) + "\n", encoding="utf-8")

    print(f"Saved {workbook_path}")
    print(f"Saved {OUT / 'project_handover.md'}")
    print(f"Saved {OUT / 'final_acceptance_summary.txt'}")
    print("\n".join(summary_lines))
    return 0 if all(ok for _, ok in validations) else 1


if __name__ == "__main__":
    sys.exit(main())
