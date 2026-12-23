"""Reference-data and reference-matching audit reports.

    python -m src.reference.reference_audit                # SharePoint Agreement results
    python -m src.reference.reference_audit --local        # local documents (cached text, no re-parsing)

Writes to output/reference/ (never modifies extraction results):
  reference_data_report.csv       every reference entry with kind, status and issues
  reference_data_summary.txt      load statistics per reference file
  reference_matching_audit*.csv   one row per extracted value / reference candidate
  reference_matching_summary*.txt counts per field and status
"""

import argparse
import csv
import json
import os
from collections import Counter
from pathlib import Path

from config.settings import OUTPUT_FOLDER
from src.reference.reference_data import load_references

REPORT_FOLDER = OUTPUT_FOLDER / "reference"
LABELS = {"protocol": "Protocol", "products": "Products", "territory": "Country/Territory"}
AUDIT_COLUMNS = [
    "DocumentID", "Document name", "Results source", "Metadata field", "Existing field status", "Origin",
    "Original extracted value", "Reference value", "Possible references", "Match type", "Validation status",
    "Territory context", "Source page", "Source evidence", "Review reason",
]


def _write_csv(path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)
    os.replace(temporary, path)


def write_reference_data_report(folder=REPORT_FOLDER):
    lists, missing = load_references()
    rows, lines = [], ["REFERENCE DATA LOAD SUMMARY", "=" * 72]
    for field_name, ref in lists.items():
        statuses = Counter(e.status for e in ref.entries)
        lines += [
            f"{LABELS[field_name]} ({ref.source}, {ref.encoding}, header {ref.header!r})",
            f"  lines read: {ref.lines_read}; blank: {ref.blank_lines}; unique values: {len(ref.entries)}; "
            f"duplicates removed: {ref.duplicates_removed}",
            f"  kinds: {dict(Counter(e.kind for e in ref.entries))}",
            f"  statuses: {dict(statuses)}",
        ] + [f"  file issue: {issue}" for issue in ref.file_issues]
        for entry in ref.entries:
            rows.append([LABELS[field_name], entry.value, entry.occurrences, entry.kind, entry.status,
                         "; ".join(entry.issues)])
    if missing:
        lines.append(f"Missing reference files (expected in REFERENCE_FOLDER): {missing}")
    _write_csv(folder / "reference_data_report.csv",
               ["Metadata field", "Reference value", "Occurrences", "Kind", "Entry status", "Issues"], rows)
    (folder / "reference_data_summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return lists


def audit_rows(document_id, name, results_source, metadata):
    record = metadata.get("reference_matching") or {}
    statuses = metadata.get("field_review_statuses") or {}
    rows = []
    for field_name, field in (record.get("fields") or {}).items():
        for origin_key in ("values", "reference_candidates"):
            for item in field.get(origin_key) or []:
                evidence = item.get("evidence") or {}
                rows.append([
                    document_id, name, results_source, LABELS[field_name], statuses.get(LABELS[field_name], ""),
                    item.get("origin"), item.get("original_value"), item.get("reference_value") or "",
                    "; ".join(item.get("possible_references") or []), item.get("match_type"), item.get("status"),
                    item.get("context") or "", "" if evidence.get("page") is None else evidence.get("page"),
                    evidence.get("snippet") or "", "; ".join(item.get("review_reasons") or []),
                ])
    return rows


def summarize(rows):
    counts = Counter((row[3], row[5], row[10]) for row in rows)
    lines = ["REFERENCE MATCHING SUMMARY", "=" * 72,
             f"Documents: {len({row[0] for row in rows})}; rows: {len(rows)}"]
    for field_name in LABELS.values():
        lines.append(f"\n{field_name}:")
        for origin in ("extracted", "extracted_candidate", "reference_scan"):
            items = {status: n for (f, o, status), n in counts.items() if f == field_name and o == origin}
            if items:
                lines.append(f"  {origin}: {dict(sorted(items.items()))}")
    return "\n".join(lines) + "\n"


def sharepoint_rows():
    path = OUTPUT_FOLDER / "sharepoint" / "sharepoint_results.json"
    with path.open(encoding="utf-8") as handle:
        documents = json.load(handle).get("documents", {})
    rows, pending = [], 0
    for result in documents.values():
        if result.get("metadata_extraction_status") != "COMPLETED":
            continue
        metadata = result.get("metadata") or {}
        if "reference_matching" not in metadata:
            pending += 1
            continue
        rows += audit_rows(result.get("document_id"), result.get("name"), "sharepoint", metadata)
    return rows, pending


def local_rows(prefixes=None):
    """Targeted validation on local results using cached page text (no re-parsing or OCR)."""
    from src.reference.reference_matching import apply_reference_matching
    with (OUTPUT_FOLDER / "extraction_results.json").open(encoding="utf-8") as handle:
        results = json.load(handle)
    rows = []
    for result in results:
        name = result.get("file_name", "")
        if name.startswith("TEST_") or (prefixes and not name.startswith(tuple(prefixes))):
            continue
        stem = Path(name).stem
        pages_file = OUTPUT_FOLDER / "text_cache" / f"{stem}.pages.json"
        text_file = OUTPUT_FOLDER / "text_cache" / f"{stem}.txt"
        if pages_file.is_file():
            pages = json.loads(pages_file.read_text(encoding="utf-8"))
            text = "\n".join(p["text"] for p in pages)
        elif text_file.is_file():
            pages, text = None, text_file.read_text(encoding="utf-8")
        else:
            continue
        metadata = dict(result.get("metadata") or {})
        metadata["reference_matching"] = apply_reference_matching(metadata, text, pages)
        rows += audit_rows(name.split("_", 1)[0] if name[:1].isdigit() else "", name, "local", metadata)
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--local", action="store_true", help="Audit local documents (cached text)")
    parser.add_argument("--prefix", action="append", help="Local file-name prefixes to include")
    args = parser.parse_args(argv)
    write_reference_data_report()
    if args.local:
        rows, suffix, note = local_rows(args.prefix), "_local", ""
    else:
        rows, pending = sharepoint_rows()
        suffix = ""
        note = f"Agreements processed before reference matching (not yet annotated): {pending}\n" if pending else ""
    _write_csv(REPORT_FOLDER / f"reference_matching_audit{suffix}.csv", AUDIT_COLUMNS, rows)
    summary = summarize(rows) + note
    (REPORT_FOLDER / f"reference_matching_summary{suffix}.txt").write_text(summary, encoding="utf-8")
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
