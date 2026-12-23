"""Run the existing metadata pipeline on three reference PDFs only."""

import csv
import json
import sys
import textwrap
from pathlib import Path

from src.processing.bulk_processor import (
    process_document,
    save_signature_date_manual_review,
)


ROOT = Path(__file__).resolve().parent
DOCUMENTS = (
    ("ASPEN", "130_Aspen SDEA for TDF TDV effect 17Mar08.pdf"),
    ("FUJISAWA", "132_Fujisawa SDE Agreement Executed 07 Jan 2005.pdf"),
    ("BMS-MERCK-GILEAD", "133_BMS-Merck-Gilead SDEA for Atripla effective 14Jan08.pdf"),
)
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


def populated(value):
    return value is not None and value != "" and value != []


def display(value):
    if not populated(value):
        return "NOT_FOUND"
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def collect_field_evidence(metadata, key, candidate_key):
    evidence = metadata.get("field_evidence") or {}
    items = []
    seen = set()
    for field in (key, candidate_key):
        record = evidence.get(field) or {}
        sources = list((record.get("item_evidence") or {}).values())
        if not sources and record.get("snippet"):
            sources = [record]
        for source in sources:
            snippet = source.get("snippet")
            page = source.get("page")
            marker = (page, snippet)
            if snippet and marker not in seen:
                items.append({"page": page, "snippet": snippet})
                seen.add(marker)
    return items


def run_document(name, filename):
    path = ROOT / "documents" / filename
    try:
        if not path.is_file():
            raise FileNotFoundError(f"Document not found: {path}")
        result = process_document(path, None)
    except Exception as exc:
        result = {
            "status": "ERROR",
            "reason": f"{type(exc).__name__}: {exc}",
            "metadata": {},
        }

    metadata = result.get("metadata") or {}
    statuses = metadata.get("field_review_statuses") or {}
    processed = result.get("status") == "PROCESSED"
    fields = {}
    for label, key, candidate_key in FIELDS:
        fields[label] = {
            "value": metadata.get(key),
            "candidates": metadata.get(candidate_key),
            "status": statuses.get(label, "NOT_PROVIDED" if processed else "NOT_PROCESSED"),
        }
    assignments = metadata.get("territory_assignments") or []
    assigned = {
        item["country"]
        for assignment in assignments
        for item in assignment["countries"]
    }
    return {
        "document": name,
        "filename": filename,
        "processing_status": result.get("status", "ERROR"),
        "reason": result.get("reason", ""),
        "fields": fields,
        "source_evidence": {
            label: collect_field_evidence(metadata, key, candidate_key)
            for label, key, candidate_key in FIELDS
        },
        "territory_assignments": assignments,
        "signature_date_candidates": metadata.get("signature_date_candidates") or [],
        "signature_date_review_pages": metadata.get("signature_date_review_pages") or [],
        "effective_date_review_reason": metadata.get("effective_date_review_reason"),
        "effective_date_definition": metadata.get("effective_date_definition"),
        "unassigned_territory_candidates": [
            country for country in metadata.get("territory_candidates") or []
            if assignments and country not in assigned
        ],
    }


def print_document(index, result):
    print(f"\nDOCUMENT {index}: {result['document']}")
    print(f"Filename: {result['filename']}")
    print(f"Processing status: {result['processing_status']}")
    if result["reason"]:
        print(f"Reason: {result['reason']}")
    print()
    for label, _, _ in FIELDS:
        field = result["fields"][label]
        print(f"{label}: {display(field['value'])}")
        print(f"  Status: {field['status']}")
        if populated(field["candidates"]):
            print(f"  Candidates: {display(field['candidates'])}")
    if result["territory_assignments"]:
        print(f"Territory assignments: {display(result['territory_assignments'])}")
        if result["unassigned_territory_candidates"]:
            print(
                "Unassigned territory candidates: "
                f"{display(result['unassigned_territory_candidates'])}"
            )
    if result["signature_date_candidates"]:
        print(f"Signature date details: {display(result['signature_date_candidates'])}")
    if result["effective_date_review_reason"]:
        print(
            f"Effective date review reason: {result['effective_date_review_reason']} "
            f"(definition: {result['effective_date_definition']})"
        )
    for item in result["signature_date_review_pages"]:
        print(
            f"Signature date review: page {item['page']}, "
            f"{item['date_labels']} date label(s), "
            f"parties: {display(item['signatory_parties']) if item['signatory_parties'] else 'UNRESOLVED'}, "
            f"{item['reason']}, {item['extraction_status']}"
        )


def print_summary(results):
    widths = (24, 39, 39, 39)
    headers = ("Metadata field", "Aspen result/status", "Fujisawa result/status",
               "BMS-Merck-Gilead result/status")

    def row(cells):
        wrapped = [
            textwrap.wrap(str(cell), width, break_long_words=True,
                          break_on_hyphens=False) or [""]
            for cell, width in zip(cells, widths)
        ]
        for line in range(max(map(len, wrapped))):
            print(" | ".join(
                (parts[line] if line < len(parts) else "").ljust(width)
                for parts, width in zip(wrapped, widths)
            ))

    print("\nSUMMARY")
    row(headers)
    print("-+-".join("-" * width for width in widths))
    for label, _, _ in FIELDS:
        cells = [label]
        for result in results:
            field = result["fields"][label]
            field_value = field["value"]
            if isinstance(field_value, list) and len(field_value) > 8:
                field_value = f"{len(field_value)} items (see document details)"
            value = (
                display(field_value)
                if result["processing_status"] == "PROCESSED"
                else "NOT_PROCESSED"
            )
            cells.append(f"{value} / {field['status']}")
        row(cells)

    processed = sum(result["processing_status"] == "PROCESSED" for result in results)
    print(f"\nTotal documents processed: {processed} of {len(results)}")
    for result in results:
        print(f"\n{result['document']}:")
        if result["processing_status"] != "PROCESSED":
            print("  Field counts: NOT_ASSESSED (document was not processed)")
            print("  Fields requiring review: NOT_ASSESSED")
            continue
        fields = result["fields"]
        count = sum(populated(field["value"]) for field in fields.values())
        review = [
            label for label, field in fields.items()
            if field["status"] in {"REVIEW_REQUIRED", "INFERRED_REVIEW"}
        ]
        print(f"  Fields populated: {count} of {len(FIELDS)}")
        print(f"  Fields missing: {len(FIELDS) - count} of {len(FIELDS)}")
        print(f"  Fields requiring review: {', '.join(review) if review else 'None'}")
    print("\nPopulated values are not proof of extraction accuracy.")


def save_results(results):
    output = ROOT / "output"
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / "three_documents_metadata.json"
    csv_path = output / "three_documents_metadata.csv"
    with json_path.open("w", encoding="utf-8") as handle:
        json.dump(results, handle, ensure_ascii=False, indent=2)

    columns = ["document", "filename", "processing_status", "reason"]
    for label, _, _ in FIELDS:
        columns.extend((label, f"{label} candidates", f"{label} status"))
    columns.extend((
        "territory_assignments", "unassigned_territory_candidates",
        "signature_date_candidates", "signature_date_review_pages",
        "effective_date_review_reason", "effective_date_definition",
    ))
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for result in results:
            row = {key: result[key] for key in columns[:4]}
            for label, _, _ in FIELDS:
                field = result["fields"][label]
                row[label] = display(field["value"])
                row[f"{label} candidates"] = (
                    display(field["candidates"]) if populated(field["candidates"]) else ""
                )
                row[f"{label} status"] = field["status"]
            row["territory_assignments"] = json.dumps(
                result["territory_assignments"], ensure_ascii=False
            )
            row["unassigned_territory_candidates"] = json.dumps(
                result["unassigned_territory_candidates"], ensure_ascii=False
            )
            row["signature_date_candidates"] = json.dumps(
                result["signature_date_candidates"], ensure_ascii=False
            )
            row["signature_date_review_pages"] = json.dumps(
                result["signature_date_review_pages"], ensure_ascii=False
            )
            row["effective_date_review_reason"] = result["effective_date_review_reason"] or ""
            row["effective_date_definition"] = result["effective_date_definition"] or ""
            writer.writerow(row)
    return csv_path, json_path


def _lost_values(previous, current, field):
    if not populated(previous):
        return False
    if not populated(current):
        return True
    if isinstance(previous, list) and isinstance(current, list):
        if field == "Obligation":
            def identity(item):
                return (item.get("responsible_party"), item.get("source_clause"),
                        item.get("page"))
            return not {identity(item) for item in previous}.issubset(
                {identity(item) for item in current}
            )
        return any(item not in current for item in previous)
    return previous != current


def save_validation_report(previous, current):
    path = ROOT / "output" / "three_documents_validation_report.csv"
    previous_by_name = {
        result["filename"]: result for result in previous
    }
    columns = [
        "Document", "Metadata field", "Previous value", "New value",
        "Previous candidates", "New candidates", "Previous status", "New status",
        "Validation result", "Source page", "Evidence", "Regression detected",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for result in current:
            old_result = previous_by_name.get(result["filename"])
            labels = [label for label, _, _ in FIELDS] + [
                "Territory Assignments", "Signature Date Candidates",
            ]
            for label in labels:
                if label in {"Territory Assignments", "Signature Date Candidates"}:
                    key = (
                        "territory_assignments" if label == "Territory Assignments"
                        else "signature_date_candidates"
                    )

                    def structured_field(document):
                        if document is None:
                            return None
                        value = document.get(key) or []
                        return {
                            "value": value,
                            "candidates": [],
                            "status": "REVIEW_REQUIRED" if value else "NOT_FOUND",
                        }

                    field = structured_field(result)
                    old_field = structured_field(old_result)
                    if key == "territory_assignments":
                        sources = result.get("source_evidence", {}).get("Country/Territory", [])
                    else:
                        sources = [
                            {"page": item.get("page"), "snippet": item.get("snippet")}
                            for item in field["value"] if item.get("snippet")
                        ]
                else:
                    field = result["fields"][label]
                    old_field = (old_result or {}).get("fields", {}).get(label)
                    sources = result.get("source_evidence", {}).get(label, [])
                if label in {"Country/Territory", "Territory Assignments"}:
                    for assignment in result.get("territory_assignments") or []:
                        definition = assignment.get("party_definition") or {}
                        if definition.get("snippet"):
                            sources = sources + [definition]
                pages = sorted({
                    source["page"] for source in sources
                    if source.get("page") is not None
                })
                if result["processing_status"] != "PROCESSED":
                    validation, regression = "PROCESSING_ERROR", "UNKNOWN"
                elif old_field is None:
                    validation, regression = "BASELINE_UNAVAILABLE", "UNKNOWN"
                elif _lost_values(old_field.get("value"), field.get("value"), label):
                    validation, regression = "POTENTIAL_REGRESSION", "POTENTIAL"
                elif _lost_values(
                    old_field.get("candidates"), field.get("candidates"), label
                ):
                    validation, regression = "CANDIDATE_LOSS_REQUIRES_REVIEW", "POTENTIAL"
                elif (
                    old_field.get("status") == "EXTRACTED"
                    and field.get("status") in {"NOT_FOUND", "REVIEW_REQUIRED"}
                ):
                    validation, regression = "STATUS_REQUIRES_REVIEW", "POTENTIAL"
                elif all(
                    old_field.get(key) == field.get(key)
                    for key in ("value", "candidates", "status")
                ):
                    validation, regression = "UNCHANGED_NOT_INDEPENDENTLY_VERIFIED", "NO"
                else:
                    validation, regression = "CHANGED_REQUIRES_VALIDATION", "NO"
                writer.writerow({
                    "Document": result["filename"],
                    "Metadata field": label,
                    "Previous value": display(old_field.get("value")) if old_field else "",
                    "New value": display(field["value"]),
                    "Previous candidates": display(old_field.get("candidates")) if old_field else "",
                    "New candidates": display(field["candidates"]),
                    "Previous status": old_field.get("status", "") if old_field else "",
                    "New status": field["status"],
                    "Validation result": validation,
                    "Source page": "; ".join(str(page) for page in pages),
                    "Evidence": json.dumps(sources, ensure_ascii=False) if sources else "",
                    "Regression detected": regression,
                })
    return path


def main():
    previous_path = ROOT / "output" / "three_documents_metadata.json"
    if previous_path.is_file():
        with previous_path.open(encoding="utf-8") as handle:
            previous = json.load(handle)
        if not isinstance(previous, list):
            raise ValueError(f"Expected a list in {previous_path}")
    else:
        previous = []
    results = []
    for index, (name, filename) in enumerate(DOCUMENTS, start=1):
        result = run_document(name, filename)
        results.append(result)
        print_document(index, result)

    print_summary(results)
    csv_path, json_path = save_results(results)
    validation_path = save_validation_report(previous, results)
    review_path = save_signature_date_manual_review([
        {
            "file_name": result["filename"],
            "metadata": {
                "signature_date_candidates": result["signature_date_candidates"],
                "signature_date_review_pages": result["signature_date_review_pages"],
            },
        }
        for result in results
    ], ROOT / "output" / "signature_date_manual_review.csv")
    print(f"\nSaved CSV: {csv_path}")
    print(f"Saved JSON: {json_path}")
    print(f"Saved validation report: {validation_path}")
    print(f"Saved signature-date manual review: {review_path}")
    return 0 if all(r["processing_status"] == "PROCESSED" for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
