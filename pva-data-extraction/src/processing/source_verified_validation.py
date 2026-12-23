"""Score extracted metadata against source-verified expected values.

    python -m src.processing.source_verified_validation

Baseline = output/extraction_results.json (previous production results).
Current  = the current pipeline run in memory on the same local documents
           (bulk_processor.process_document; nothing is written to the
           production output files).
Writes output/validation/source_verified_accuracy.csv and a summary.

Correctness is scored separately from coverage: a populated value that is
wrong counts as INCORRECT, not as an improvement.
"""

import csv
import io
import json
import re
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path

from config.settings import DOCUMENT_FOLDER, OUTPUT_FOLDER, PROJECT_ROOT
from src.extraction.metadata_extractor import FAMILY_DOCUMENT_TYPES

EXPECTED_FILE = PROJECT_ROOT / "validation" / "expected_metadata.json"
REPORT_FOLDER = OUTPUT_FOLDER / "validation"
FIELD_KEYS = {
    "Third Party Type": ("third_party_type", "third_party_type_candidates"),
    "Third Party Category": ("third_party_category", "third_party_category_candidates"),
    "Country/Territory": ("territory", "territory_candidates"),
    "Nature of Relationship": ("nature_of_relationship", "relationship_candidates"),
    "Therapeutic Area": ("therapeutic_area", "therapeutic_area_candidates"),
    "Service Line Category": ("service_line_category", "service_line_category_candidates"),
    "Type of Document": ("type_of_document", None),
    "Main Business Agreement": ("main_business_agreement", "main_business_agreement_candidates"),
    "Organization": ("organization", None),
    "Protocol": ("protocol", "protocol_candidates"),
    "Effective Date": ("effective_date", "effective_date_candidates"),
    "Products": ("products", "additional_product_identifiers"),
}
MONTHS = "january february march april may june july august september october november december".split()


def compact(value):
    value = str(value).casefold().replace("limited", "ltd")
    value = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b", r"\1", value)
    value = re.sub(r"\b0(\d)\b", r"\1", value)
    value = value.replace("master service agreement", "master services agreement")
    return re.sub(r"[^a-z0-9]", "", value)


def as_list(value):
    if value in (None, "", [], {}):
        return []
    if isinstance(value, list):
        return [v for v in value if v not in (None, "")]
    return [value]


def displayed(metadata, label):
    key, candidate_key = FIELD_KEYS[label]
    value = metadata.get(key)
    if label == "Type of Document" and not value:
        value = FAMILY_DOCUMENT_TYPES.get(metadata.get("document_type"), metadata.get("document_type"))
    candidates = as_list(metadata.get(candidate_key)) if candidate_key else []
    return value, candidates


def score(expected, value, candidates, kind=None):
    if kind == "candidate":
        top = (as_list(value) or candidates or [None])[0]
        if top is None:
            return "MISSING"
        return "CORRECT" if compact(top) == compact(expected) else "INCORRECT"
    if expected == "unresolved":
        return "CORRECT" if not as_list(value) else "INCORRECT"
    if isinstance(expected, list):
        got = {compact(v) for v in as_list(value)}
        want = {compact(v) for v in expected}
        if not want:
            return "CORRECT" if not got else "INCORRECT"
        if not got:
            return "MISSING_WITH_CANDIDATE" if want & {compact(c) for c in candidates} else "MISSING"
        return "CORRECT" if got == want else "INCORRECT"
    if not as_list(value):
        return "MISSING_WITH_CANDIDATE" if compact(expected) in {compact(c) for c in candidates} else "MISSING"
    return "CORRECT" if compact(value) == compact(expected) else "INCORRECT"


def current_results(names):
    from src.processing import bulk_processor
    from src.processing.sharepoint_processor import load_repository
    repository = load_repository()
    results = {}
    for name in names:
        path = DOCUMENT_FOLDER / name
        if path.is_file():
            with redirect_stdout(io.StringIO()):
                results[name] = bulk_processor.process_document(path, repository)
    return results


def main():
    expected = json.loads(EXPECTED_FILE.read_text(encoding="utf-8"))["documents"]
    with (OUTPUT_FOLDER / "extraction_results.json").open(encoding="utf-8") as handle:
        baseline = {r["file_name"]: r for r in json.load(handle)}
    current = current_results(list(expected))
    rows, counts = [], {"baseline": Counter(), "current": Counter()}
    for name, fields in expected.items():
        for label, spec in fields.items():
            row = {"Document": name, "Field": label, "Expected": json.dumps(spec["expected"]), "Source": spec["source"]}
            for run, results in (("baseline", baseline), ("current", current)):
                metadata = (results.get(name) or {}).get("metadata") or {}
                value, candidates = displayed(metadata, label)
                result = score(spec["expected"], value, candidates, spec.get("kind"))
                counts[run][result] += 1
                row[f"{run.title()} value"] = json.dumps(value, ensure_ascii=False)
                row[f"{run.title()} candidates"] = json.dumps(candidates, ensure_ascii=False)
                row[f"{run.title()} result"] = result
            row["Change"] = (
                "IMPROVED" if row["Baseline result"] != "CORRECT" and row["Current result"] == "CORRECT" else
                "REGRESSED" if row["Baseline result"] == "CORRECT" and row["Current result"] != "CORRECT" else
                "UNCHANGED"
            )
            rows.append(row)
    REPORT_FOLDER.mkdir(parents=True, exist_ok=True)
    with (REPORT_FOLDER / "source_verified_accuracy.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    lines = ["SOURCE-VERIFIED ACCURACY", "=" * 72, f"Documents: {len(expected)}; scored values: {len(rows)}"]
    for run in ("baseline", "current"):
        lines.append(f"{run}: {dict(sorted(counts[run].items()))}")
    changes = Counter(r["Change"] for r in rows)
    lines.append(f"changes: {dict(changes)}")
    for r in rows:
        if r["Change"] != "UNCHANGED" or r["Current result"] != "CORRECT":
            lines.append(f"- {r['Change']:9} {r['Current result']:22} {r['Field']:24} {r['Document'][:45]} "
                         f"| expected {r['Expected'][:70]} | current {r['Current value'][:70]}")
    summary = "\n".join(lines) + "\n"
    (REPORT_FOLDER / "source_verified_accuracy_summary.txt").write_text(summary, encoding="utf-8")
    print(summary)


if __name__ == "__main__":
    main()
