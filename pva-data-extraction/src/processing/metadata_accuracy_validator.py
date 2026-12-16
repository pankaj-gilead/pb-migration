"""Validate extracted metadata against manually reviewed ground truth.

Run from project root:
  python -m src.processing.metadata_accuracy_validator --init
  python -m src.processing.metadata_accuracy_validator --validate

Review output/metadata_ground_truth.csv after --init. For each field set
<field>__status to VALUE, NOT_APPLICABLE, or leave UNREVIEWED.
For VALUE, enter the correct value in <field>__expected. Lists use semicolons.
"""

import argparse
import ast
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

FIELDS = (
    "document_type", "agreement_title", "effective_date", "organization",
    "products", "territory", "protocol",
)
LIST_FIELDS = {"organization", "products", "territory", "protocol"}
STATUSES = {"UNREVIEWED", "VALUE", "NOT_APPLICABLE"}
DEFAULT_REVIEW = Path("output/extraction_review_report.csv")
DEFAULT_TRUTH = Path("output/metadata_ground_truth.csv")
DEFAULT_REPORT = Path("output/metadata_accuracy_report.json")


def read_csv(path):
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def normalize_organization_name(name):
    import re
    import unicodedata

    if not name:
        return ""

    name = unicodedata.normalize("NFKC", str(name))

    # Remove spacing and punctuation differences.
    # LFAsia and LF Asia become identical.
    name = re.sub(r"[^a-zA-Z0-9]", "", name)

    return name.casefold()
def normalize(value, field):

    if field == "organization":

        organizations = parse_list(value)

        normalized = []

        for name in organizations:

            # Remove spaces and punctuation
            name = re.sub(
                r"[^a-zA-Z0-9]",
                "",
                name
            ).casefold()

            normalized.append(name)

        return sorted(set(normalized))

    if field in LIST_FIELDS:
        return parse_list(value)

    return normalize_scalar(value)

def normalize_scalar(value):
    import re

    if value is None:
        return ""

    value = str(value).strip()

    value = re.sub(
        r"\s+",
        " ",
        value
    )

    return value.casefold()
    

def parse_list(value):
    """Accept semicolon-delimited values and legacy Python-list strings."""
    if isinstance(value, list):
        parts = value
    else:
        raw = str(value or "").strip()
        if not raw:
            return []
        if raw.startswith("[") and raw.endswith("]"):
            try:
                parsed = ast.literal_eval(raw)
                parts = parsed if isinstance(parsed, list) else [raw]
            except (ValueError, SyntaxError):
                parts = [raw]
        else:
            parts = raw.split(";")
    return sorted({normalize_scalar(part) for part in parts if normalize_scalar(part)})

def normalize(value, field):

    if field == "organization":

        organizations = parse_list(value)

        normalized = []

        for name in organizations:

            # Remove spaces and punctuation.
            # LFAsia and LF Asia become identical.
            cleaned = re.sub(
                r"[^a-zA-Z0-9]",
                "",
                name
            ).casefold()

            if cleaned:
                normalized.append(cleaned)

        return sorted(set(normalized))

    if field in LIST_FIELDS:
        return parse_list(value)

    return normalize_scalar(value)

if __name__ == "__main__" and False:
    pass

def is_empty(value, field):
    return not normalize(value, field)


def initialize(review_path, truth_path):
    rows = read_csv(review_path)
    if truth_path.exists():
        raise FileExistsError(
            f"{truth_path} already exists. Refusing to overwrite human reviews."
        )
    truth_path.parent.mkdir(parents=True, exist_ok=True)
    columns = ["file"]
    for field in FIELDS:
        columns.extend((f"{field}__actual", f"{field}__status", f"{field}__expected"))
    with truth_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            record = {"file": row.get("file", "")}
            for field in FIELDS:
                record[f"{field}__actual"] = row.get(field, "")
                record[f"{field}__status"] = "UNREVIEWED"
                record[f"{field}__expected"] = ""
            writer.writerow(record)
    print(f"Created {truth_path} with {len(rows)} documents.")
    print("Review each field: set status to VALUE or NOT_APPLICABLE; enter expected values for VALUE.")
    print("Leave unreviewed fields as UNREVIEWED. Do not copy actual values as truth without checking.")


def validate(review_path, truth_path, report_path):
    actual_rows = read_csv(review_path)
    truth_rows = read_csv(truth_path)
    actual_by_file = {r.get("file", ""): r for r in actual_rows}
    if len(actual_by_file) != len(actual_rows):
        raise ValueError("Duplicate filenames in extraction review CSV")
    seen = set()
    results = []
    counts = defaultdict(Counter)
    family_counts = defaultdict(lambda: defaultdict(Counter))
    for truth in truth_rows:
        filename = truth.get("file", "")
        if not filename or filename in seen:
            raise ValueError(f"Missing or duplicate ground-truth filename: {filename!r}")
        seen.add(filename)
        if filename not in actual_by_file:
            raise ValueError(f"Ground-truth file not in current review CSV: {filename}")
        actual = actual_by_file[filename]
        family = actual.get("document_type", "") or "UNKNOWN"
        field_results = {}
        for field in FIELDS:
            status = (truth.get(f"{field}__status") or "UNREVIEWED").strip().upper()
            if status not in STATUSES:
                raise ValueError(f"{filename}: invalid {field} status {status!r}")
            expected_raw = truth.get(f"{field}__expected", "")
            actual_raw = actual.get(field, "")
            if status == "UNREVIEWED":
                outcome = "UNREVIEWED"
            elif status == "NOT_APPLICABLE":
                outcome = "CORRECT" if is_empty(actual_raw, field) else "FALSE_POSITIVE"
            else:
                if is_empty(expected_raw, field):
                    raise ValueError(f"{filename}: {field} marked VALUE but expected is blank")
                if is_empty(actual_raw, field):
                    outcome = "MISSING"
                elif normalize(actual_raw, field) == normalize(expected_raw, field):
                    outcome = "CORRECT"
                else:
                    outcome = "INCORRECT"
            counts[field][outcome] += 1
            family_counts[family][field][outcome] += 1
            field_results[field] = {
                "review_status": status,
                "outcome": outcome,
                "actual": actual_raw,
                "expected": expected_raw if status == "VALUE" else None,
            }
        results.append({"file": filename, "current_document_type": family, "fields": field_results})
    missing_truth = sorted(set(actual_by_file) - seen)
    if missing_truth:
        print(f"Warning: {len(missing_truth)} review files have no ground-truth row.")

    def summary(counter):
        reviewed = sum(counter[k] for k in ("CORRECT", "INCORRECT", "MISSING", "FALSE_POSITIVE"))
        correct = counter["CORRECT"]
        return {
            "reviewed": reviewed,
            "correct": correct,
            "incorrect": counter["INCORRECT"],
            "missing": counter["MISSING"],
            "false_positive": counter["FALSE_POSITIVE"],
            "unreviewed": counter["UNREVIEWED"],
            "accuracy_percent": round(100 * correct / reviewed, 1) if reviewed else None,
        }

    report = {
        "documents_in_review": len(actual_rows),
        "documents_with_ground_truth_rows": len(truth_rows),
        "note": "Accuracy is exact-match among reviewed fields only; unreviewed fields are excluded. Not-applicable fields are correct only when blank.",
        "by_field": {field: summary(counts[field]) for field in FIELDS},
        "by_current_document_type": {
            family: {field: summary(field_counts[field]) for field in FIELDS}
            for family, field_counts in sorted(family_counts.items())
        },
        "documents": results,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with report_path.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, ensure_ascii=False)
    print("\nMETADATA ACCURACY VALIDATION")
    print("=" * 60)
    for field, metric in report["by_field"].items():
        accuracy = f"{metric['accuracy_percent']}%" if metric["accuracy_percent"] is not None else "N/A"
        print(f"{field:18} reviewed={metric['reviewed']:3} correct={metric['correct']:3} accuracy={accuracy}")
    print(f"Saved: {report_path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--init", action="store_true", help="Create a blank human-review worksheet")
    action.add_argument("--validate", action="store_true", help="Score against reviewed expected values")
    parser.add_argument("--review", type=Path, default=DEFAULT_REVIEW)
    parser.add_argument("--truth", type=Path, default=DEFAULT_TRUTH)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args()
    if args.init:
        initialize(args.review, args.truth)
    else:
        validate(args.review, args.truth, args.report)


if __name__ == "__main__":
    main()
