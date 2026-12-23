"""Build completion, review, missing-field, and regression reports from bulk output.

Reads output/extraction_results.json produced by src.processing.bulk_processor.
It does not run or change extraction.
"""

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from test_three_documents import FIELDS, populated


ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "output"
REFERENCE_FILES = (
    "130_Aspen SDEA for TDF TDV effect 17Mar08.pdf",
    "132_Fujisawa SDE Agreement Executed 07 Jan 2005.pdf",
    "133_BMS-Merck-Gilead SDEA for Atripla effective 14Jan08.pdf",
)
PROTECTED = {
    "Organization", "Products", "Protocol", "Effective Date", "Country/Territory",
    "Nature of Relationship", "Type of Document", "Main Business Agreement",
}
MAPPING_FIELDS = {
    "Third Party Type", "Third Party Category", "Therapeutic Area",
    "Service Line Category",
}
EXTRACTION_FAILURE_CAUSES = (
    "Missing extraction pattern",
    "Overly restrictive validation",
    "Incorrect field mapping",
    "OCR/text extraction",
    "Incorrect document classification",
)


def load_json(path):
    with path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, list):
        raise ValueError(f"Expected a list in {path}")
    return data


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def text(value):
    if not populated(value):
        return ""
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def comparable(value):
    if not populated(value):
        return None
    if isinstance(value, list):
        return sorted(json.dumps(item, ensure_ascii=False, sort_keys=True) for item in value)
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def field_state(result, label, key, candidate_key):
    metadata = result.get("metadata") or {}
    if result.get("status") != "PROCESSED":
        status = f"PROCESSING_{result.get('status', 'ERROR')}"
    else:
        status = (metadata.get("field_review_statuses") or {}).get(label) or (
            "EXTRACTED" if populated(metadata.get(key)) else "NOT_FOUND"
        )
    evidence = (metadata.get("field_evidence") or {}).get(key) or (
        (metadata.get("field_evidence") or {}).get(candidate_key) or {}
    )
    return {
        "value": metadata.get(key),
        "candidates": metadata.get(candidate_key),
        "status": status,
        "page": evidence.get("page"),
        "snippet": evidence.get("snippet") or "",
        "review_reason": evidence.get("review_reason") or (
            metadata.get("effective_date_review_reason") if key == "effective_date" else ""
        ) or "",
    }


def load_gap_evidence():
    path = OUTPUT / "metadata_gap_analysis.csv"
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return {
            (row["File Name"], row["Metadata Field"]): row
            for row in csv.DictReader(handle)
        }


def missing_category(state, gap, signature_review_pages=()):
    status = state["status"]
    if status.startswith("PROCESSING_"):
        return "E. Processing failure", f"Document status {status[11:]}"
    if status == "PENDING_APPROVED_MAPPING":
        return "C. Pending approved mapping", "Candidate identified; approved business mapping unavailable"
    if status == "NOT_APPLICABLE":
        return "B. Missing source information", "Field marked NOT_APPLICABLE by existing rules"
    if status in {"REVIEW_REQUIRED", "INFERRED_REVIEW"}:
        return "D. Manual review required", state["review_reason"] or (
            "Candidate or evidence requires review"
        )
    cause = (gap or {}).get("Root Cause", "")
    if status == "NOT_FOUND" and signature_review_pages:
        return "D. Manual review required", (
            "Signature date(s) unreadable on page(s) "
            f"{', '.join(str(page['page']) for page in signature_review_pages)}; "
            "existing status rules leave Effective Date NOT_FOUND"
        )
    if cause.startswith(EXTRACTION_FAILURE_CAUSES):
        return "A. Extraction failure", f"Prior source review: {cause}"
    if gap and gap.get("Evidence Found", "").strip().upper() in {"YES", "TRUE"}:
        return "A. Extraction failure", f"Prior source review found evidence: {cause}"
    return "B. Missing source information", (
        "No supporting value identified by the pipeline; absence not manually verified"
        + (f" (prior review: {cause})" if cause else "")
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, help="Previous extraction_results.json")
    args = parser.parse_args()

    current = load_json(OUTPUT / "extraction_results.json")
    baseline_path = args.baseline
    if baseline_path is None:
        snapshots = sorted((OUTPUT / "snapshots").glob("bulk_before_*/extraction_results.json"))
        baseline_path = snapshots[-1] if snapshots else None
    baseline = load_json(baseline_path) if baseline_path and baseline_path.is_file() else None
    gap_evidence = load_gap_evidence()
    total = len(current)

    completion = []
    review_rows = []
    missing_rows = []
    for label, key, candidate_key in FIELDS:
        counts = Counter()
        value_docs = candidate_docs = 0
        for result in current:
            state = field_state(result, label, key, candidate_key)
            counts[state["status"]] += 1
            has_value = populated(state["value"])
            value_docs += has_value
            candidate_docs += has_value or populated(state["candidates"])
            family = (result.get("metadata") or {}).get("document_type") or "UNCLASSIFIED"
            if state["status"] in {"REVIEW_REQUIRED", "INFERRED_REVIEW"}:
                review_rows.append({
                    "file_name": result["file_name"],
                    "document_family": family,
                    "metadata_field": label,
                    "status": state["status"],
                    "value": text(state["value"]),
                    "candidates": text(state["candidates"]),
                    "review_reason": state["review_reason"],
                    "source_page": state["page"] if state["page"] is not None else "",
                    "evidence": state["snippet"][:500],
                })
            if not has_value or state["status"] != "EXTRACTED":
                if has_value and state["status"] in {"REVIEW_REQUIRED", "INFERRED_REVIEW"}:
                    continue
                gap = gap_evidence.get((result["file_name"], label))
                category, reason = missing_category(
                    state, gap,
                    (result.get("metadata") or {}).get("signature_date_review_pages") or ()
                    if key == "effective_date" else (),
                )
                missing_rows.append({
                    "file_name": result["file_name"],
                    "document_family": family,
                    "metadata_field": label,
                    "status": state["status"],
                    "category": category,
                    "failure_reason": reason,
                    "candidates": text(state["candidates"]),
                    "prior_evidence_snippet": (gap or {}).get("Evidence Snippet", "")[:400],
                    "prior_evidence_page": (gap or {}).get("Source Page", ""),
                })
        known = {"EXTRACTED", "INFERRED_REVIEW", "REVIEW_REQUIRED",
                 "PENDING_APPROVED_MAPPING", "NOT_FOUND"}
        completion.append({
            "Field name": label,
            "Total documents": total,
            "Extracted": counts["EXTRACTED"],
            "Inferred candidate": counts["INFERRED_REVIEW"],
            "Review required": counts["REVIEW_REQUIRED"],
            "Pending mapping": counts["PENDING_APPROVED_MAPPING"],
            "Not found": counts["NOT_FOUND"],
            "Other statuses": "; ".join(
                f"{status}={count}" for status, count in sorted(counts.items())
                if status not in known
            ),
            "Population %": f"{100 * value_docs / total:.1f}" if total else "0.0",
            "Candidate availability %": f"{100 * candidate_docs / total:.1f}" if total else "0.0",
        })

    write_csv(OUTPUT / "metadata_completion_report.csv", list(completion[0]), completion)
    write_csv(OUTPUT / "metadata_review_required.csv", [
        "file_name", "document_family", "metadata_field", "status", "value",
        "candidates", "review_reason", "source_page", "evidence",
    ], review_rows)
    write_csv(OUTPUT / "metadata_missing_fields.csv", [
        "file_name", "document_family", "metadata_field", "status", "category",
        "failure_reason", "candidates", "prior_evidence_snippet", "prior_evidence_page",
    ], missing_rows)

    regression_rows = []
    regression_columns = [
        "file_name", "metadata_field", "protected_field", "change_type",
        "previous_value", "new_value", "previous_status", "new_status",
        "previous_candidates", "new_candidates",
    ]
    if baseline is None:
        print("REGRESSION VALIDATION NOT COMPLETED: no comparable baseline found")
    else:
        previous_by_name = {result["file_name"]: result for result in baseline}
        for result in current:
            old = previous_by_name.get(result["file_name"])
            if old is None:
                regression_rows.append({
                    "file_name": result["file_name"], "metadata_field": "",
                    "protected_field": "", "change_type": "NEW_DOCUMENT_NO_BASELINE",
                })
                continue
            for label, key, candidate_key in FIELDS:
                before = field_state(old, label, key, candidate_key)
                after = field_state(result, label, key, candidate_key)
                old_value, new_value = comparable(before["value"]), comparable(after["value"])
                confirmed = before["status"] == "EXTRACTED"
                if old_value != new_value:
                    if old_value is None:
                        change = "VALUE_ADDED"
                    elif new_value is None:
                        change = "CONFIRMED_VALUE_LOST" if confirmed else "UNCONFIRMED_VALUE_LOST"
                    else:
                        change = "CONFIRMED_VALUE_CHANGED" if confirmed else "UNCONFIRMED_VALUE_CHANGED"
                elif before["status"] != after["status"]:
                    change = "STATUS_CHANGED"
                elif comparable(before["candidates"]) != comparable(after["candidates"]):
                    change = "CANDIDATES_CHANGED"
                else:
                    continue
                regression_rows.append({
                    "file_name": result["file_name"],
                    "metadata_field": label,
                    "protected_field": "YES" if label in PROTECTED else "NO",
                    "change_type": change,
                    "previous_value": text(before["value"])[:1000],
                    "new_value": text(after["value"])[:1000],
                    "previous_status": before["status"],
                    "new_status": after["status"],
                    "previous_candidates": text(before["candidates"])[:1000],
                    "new_candidates": text(after["candidates"])[:1000],
                })
        current_names = {result["file_name"] for result in current}
        for name in sorted(set(previous_by_name) - current_names):
            regression_rows.append({
                "file_name": name, "metadata_field": "", "protected_field": "",
                "change_type": "DOCUMENT_MISSING_FROM_NEW_RUN",
            })
    write_csv(OUTPUT / "metadata_regression_report.csv", regression_columns, regression_rows)

    print(f"Baseline: {baseline_path if baseline is not None else 'NONE'}")
    print(f"Documents: {total}; statuses: {dict(Counter(r.get('status') for r in current))}")
    print("\nCOMPLETION")
    for row in completion:
        print(
            f"{row['Field name']:<24} ext={row['Extracted']:>2} inf={row['Inferred candidate']:>2} "
            f"rev={row['Review required']:>2} pend={row['Pending mapping']:>2} "
            f"nf={row['Not found']:>2} other=[{row['Other statuses']}] "
            f"pop={row['Population %']}% cand={row['Candidate availability %']}%"
        )
    print("\nMISSING/UNCONFIRMED BY CATEGORY")
    for category, count in sorted(Counter(r["category"] for r in missing_rows).items()):
        print(f"{category}: {count}")
    print("\nTOP GROUPS (field, family, status, category -> documents)")
    groups = defaultdict(set)
    for row in missing_rows:
        groups[(row["metadata_field"], row["document_family"], row["status"],
                row["category"])].add(row["file_name"])
    for group, names in sorted(groups.items(), key=lambda item: -len(item[1]))[:15]:
        print(f"{len(names):>3}  {' | '.join(group)}")
    print("\nEXTRACTION FAILURES (A) BY FIELD AND REASON")
    failures = Counter(
        (row["metadata_field"], row["failure_reason"]) for row in missing_rows
        if row["category"].startswith("A.")
    )
    for (field, reason), count in failures.most_common():
        print(f"{count:>3}  {field}: {reason}")
    print("\nREGRESSION CHANGE TYPES")
    for (change, protected), count in sorted(Counter(
        (row["change_type"], row.get("protected_field", "")) for row in regression_rows
    ).items()):
        print(f"{change} protected={protected}: {count}")
    for row in regression_rows:
        if row["change_type"] in {"CONFIRMED_VALUE_LOST", "CONFIRMED_VALUE_CHANGED"}:
            print(
                f"  {row['change_type']}: {row['file_name']} / {row['metadata_field']}: "
                f"{row['previous_value'][:120]} -> {row['new_value'][:120]}"
            )

    reference_path = OUTPUT / "three_documents_metadata.json"
    if reference_path.is_file():
        print("\nREFERENCE DOCUMENTS VS LATEST THREE-DOCUMENT TEST")
        reference = {item["filename"]: item for item in load_json(reference_path)}
        by_name = {result["file_name"]: result for result in current}
        for name in REFERENCE_FILES:
            if name not in by_name or name not in reference:
                print(f"{name}: NOT COMPARABLE (missing from one run)")
                continue
            differences = []
            for label, key, candidate_key in FIELDS:
                state = field_state(by_name[name], label, key, candidate_key)
                expected = reference[name]["fields"][label]
                if (
                    comparable(state["value"]) != comparable(expected["value"])
                    or state["status"] != expected["status"]
                    or comparable(state["candidates"]) != comparable(expected["candidates"])
                ):
                    differences.append(label)
            print(f"{name}: {'CONSISTENT' if not differences else 'DIFFERS: ' + ', '.join(differences)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
