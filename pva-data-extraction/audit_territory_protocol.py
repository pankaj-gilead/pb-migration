"""Audit Country/Territory and Protocol results and compare with a baseline.

Read-only: compares output/extraction_results.json with a baseline snapshot and
writes output/territory_protocol_audit.csv and output/territory_protocol_regression.csv.
Evidence signals are keyword-level and are reported as such, not as verified values.
"""

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

from audit_metadata_quality import SourceText, short
from config.settings import OUTPUT_FOLDER
from src.extraction.metadata_extractor import extract_territory


ROOT = Path(__file__).resolve().parent
DEFAULT_BASELINE = OUTPUT_FOLDER / "snapshots" / "bulk_before_20261222_124148" / "extraction_results.json"
FIELDS = {
    "Country/Territory": ("territory", "territory_candidates"),
    "Protocol": ("protocol", "protocol_candidates"),
}
FIELD_KEYS = {
    "territory", "territory_candidates", "territory_review_status", "territory_source",
    "territory_assignments", "country_territory", "protocol", "protocol_candidates",
    "protocol_review_status",
}
ADDRESS = re.compile(
    r"\b(?:Tel|Fax|Phone|Street|Road|Avenue|Drive|Building|Park|Floor|Suite|P\.?O\.?\s*Box|"
    r"Cedex|Postal|Zip|e-?mail|Blvd|Boulevard|Moo|Estate|Ltda|Pte|Limited|Ltd|Inc|Marketing)\b",
    re.IGNORECASE,
)
TERRITORY_CONTEXT = re.compile(
    r"\b(?:territor(?:y|ies)|allocated|reporting\s+responsib|responsible\s+for\s+(?:the\s+)?"
    r"(?:regulatory\s+)?reporting|Regulatory\s+Authorit(?:y|ies)\s+(?:in|of))\b",
    re.IGNORECASE,
)
TERRITORY_TERM = re.compile(r"\b(?:the\s+Territory|Allocated\s+Territor(?:y|ies)|Territor(?:y|ies)\s*:)", re.I)
PROTOCOL_ID = re.compile(
    r"\b[A-Z]{1,4}-[A-Z]{2}-\d{2,4}-\d{3,5}\b|\b[A-Z]{2}-\d{3}-\d{4}\b|\b[A-Z][I1l]\d{6}\b|"
    r"\bProtocol\s*(?:No\.?|Number|#)\s*:?\s*[A-Z0-9][A-Z0-9-]{4,}"
)
SPECIFIC_STUDY = re.compile(
    r"\b(?:Clinical\s+Study|Protocol|Study)\s+(?:No\.?\s*)?[A-Z]{1,4}[-\s]?[A-Z0-9]{2,}[-\s]?\d{3}",
)
GENERIC_CLINICAL = re.compile(r"\bclinical\s+(?:trials?|stud(?:y|ies))\b", re.IGNORECASE)


def load(path):
    with path.open(encoding="utf-8") as handle:
        return {item["file_name"]: item for item in json.load(handle)}


def as_list(value):
    if not value:
        return []
    return value if isinstance(value, list) else [value]


def text_of(value):
    return "; ".join(str(item) for item in as_list(value))


def field_evidence(metadata, key, candidate_key):
    evidence = metadata.get("field_evidence") or {}
    for name in (key, candidate_key):
        record = evidence.get(name) or {}
        if record.get("snippet"):
            return record.get("page"), short(record["snippet"], 300)
    return "", ""


def territory_signals(pages):
    context, addresses, terms = [], set(), []
    for page in pages:
        text = re.sub(r"\s+", " ", page.get("text", ""))
        for match in TERRITORY_TERM.finditer(text):
            terms.append((page.get("page"), text[max(0, match.start() - 40):match.end() + 100]))
        for country in extract_territory("APPENDIX ONE: " + text, appendix_window=len(text) + 1) or []:
            for match in re.finditer(re.escape(country), text, re.IGNORECASE):
                window = text[max(0, match.start() - 150):match.end() + 60]
                if ADDRESS.search(text[max(0, match.start() - 60):match.end() + 40]):
                    addresses.add(country)
                elif TERRITORY_CONTEXT.search(window):
                    context.append((page.get("page"), country, window))
    return context, sorted(addresses), terms


def classify_territory(metadata, family, status, pages):
    candidates = metadata.get("territory_candidates") or []
    source = metadata.get("territory_source") or ""
    governing = metadata.get("main_business_agreement")
    context, addresses, terms = territory_signals(pages)
    if status == "EXTRACTED":
        return "APPLICABLE_WITH_EVIDENCE", "", "", "Spot-check against source schedule"
    if status == "NOT_APPLICABLE":
        return ("APPLICABLE_EXPLICITLY_NONE", "NOT_APPLICABLE",
                f"Existing rule: {source or 'document states no allocated territories'}",
                "None (explicit statement in source)")
    if status == "REVIEW_REQUIRED":
        reason = (f"Candidates {candidates[:8]}{'...' if len(candidates) > 8 else ''} from '{source}' "
                  "need confirmation (ambiguous schedule, summary table or reporting provision only)")
        return "APPLICABLE_WITH_EVIDENCE", "MANUAL_REVIEW_REQUIRED", reason, (
            "Confirm allocated countries against the source schedule/provision")
    if context:
        page, country, window = context[0]
        return ("APPLICABLE_BUT_NOT_FOUND", "POSSIBLE_EXTRACTION_FAILURE",
                f"'{country}' appears in territory/reporting context on page {page}: {short(window, 180)}",
                "Inspect the clause; extend extraction only if it allocates the country")
    uses_term = bool(terms)
    if uses_term and governing:
        return ("APPLICABLE_BUT_NOT_FOUND", "GOVERNING_AGREEMENT_REFERENCE",
                f"Uses '{terms[0][1].strip()[:80]}' without a country list; territory is defined by "
                f"the governing agreement ({short(governing, 80)})"
                + (f"; countries appear only in party names/addresses: {addresses}" if addresses else ""),
                "Obtain the territory from the governing agreement; do not infer from addresses")
    if family.endswith("CONTACT_LIST") or family == "RELATED_CORRESPONDENCE":
        return ("POTENTIALLY_INAPPLICABLE", "NOT_APPLICABLE_PENDING_CONFIRMATION",
                "No territory provision; " + (f"countries only in addresses: {addresses}" if addresses
                                              else "no country names in extracted text"),
                f"Business to confirm whether territory applies to {family} (else inherit from governing agreement)")
    if governing:
        return ("APPLICABLE_BUT_NOT_FOUND", "GOVERNING_AGREEMENT_REFERENCE",
                f"No territory provision or country list; document is governed by {short(governing, 80)}"
                + (f"; countries only in addresses: {addresses}" if addresses else ""),
                "Obtain the territory from the governing agreement or confirm with the business")
    return ("REQUIRES_BUSINESS_CONFIRMATION", "NO_SOURCE_EVIDENCE_FOUND",
            "No territory provision, country list or governing-agreement reference found in extracted text",
            "Confirm absence against the source document")


def classify_protocol(metadata, family, status, pages, ocr_variants):
    values = as_list(metadata.get("protocol"))
    note = ""
    variants = sorted({v for value in values for v in ocr_variants.get(value, [])})
    if variants:
        note = (f"OCR I/1 ambiguity: {values} here vs {variants} in related documents; "
                "check the printed identifier")
    if status == "EXTRACTED":
        return ("APPLICABLE_WITH_EVIDENCE", "MANUAL_REVIEW_REQUIRED" if note else "",
                note, "Verify identifier against the page image" if note else "Spot-check")
    if status == "NOT_APPLICABLE":
        return ("APPLICABLE_EXPLICITLY_NONE", "NOT_APPLICABLE",
                "Existing rule: source states no sponsored clinical studies are ongoing or planned",
                "None (explicit statement in source)")
    if status == "REVIEW_REQUIRED":
        forms = values + as_list(metadata.get("protocol_candidates"))
        return ("APPLICABLE_WITH_EVIDENCE", "MANUAL_REVIEW_REQUIRED",
                f"Multiple identifiers or forms found: {forms}", "Confirm which protocol the document covers")
    ids, specific, generic = [], 0, 0
    for page in pages:
        text = re.sub(r"\s+", " ", page.get("text", ""))
        ids += [(page.get("page"), match.group(), text[max(0, match.start() - 60):match.end() + 40])
                for match in PROTOCOL_ID.finditer(text)]
        specific += len(SPECIFIC_STUDY.findall(text))
        generic += len(GENERIC_CLINICAL.findall(text))
    if ids:
        page, value, window = ids[0]
        return ("APPLICABLE_BUT_NOT_FOUND", "POSSIBLE_EXTRACTION_FAILURE",
                f"Identifier '{value}' on page {page}: {short(window, 160)}", "Extend protocol pattern if genuine")
    if family.startswith("CTSRP"):
        return ("APPLICABLE_BUT_NOT_FOUND", "MANUAL_REVIEW_REQUIRED",
                "Clinical-trial document without a recognizable protocol identifier in extracted text",
                "Check headings/page images for an OCR-damaged identifier")
    if specific:
        return ("REQUIRES_BUSINESS_CONFIRMATION", "MANUAL_REVIEW_REQUIRED",
                f"{specific} study reference(s) without a protocol-shaped identifier",
                "Review study references")
    return ("POTENTIALLY_INAPPLICABLE", "NOT_APPLICABLE_PENDING_CONFIRMATION",
            (f"{family}: only generic clinical-study clauses ({generic} mention(s)); no protocol identifier"
             if generic else f"{family}: no clinical-study reference or protocol identifier"),
            "Business to confirm Protocol is not applicable to this document type")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    args = parser.parse_args()
    if not args.baseline.is_file():
        print(f"BASELINE UNAVAILABLE: {args.baseline}; regression comparison not performed")
        return 1
    baseline, current = load(args.baseline), load(OUTPUT_FOLDER / "extraction_results.json")
    source = SourceText()

    protocol_forms = {}
    for result in current.values():
        for value in as_list(result["metadata"].get("protocol")):
            protocol_forms.setdefault(re.sub(r"[1l]", "I", value.upper()), set()).add(value)
    ocr_variants = {
        value: sorted(forms - {value})
        for forms in protocol_forms.values() if len(forms) > 1 for value in forms
    }

    audit_rows, regression_rows = [], []
    for name in sorted(current, key=str.casefold):
        metadata = current[name]["metadata"]
        old = (baseline.get(name) or {}).get("metadata") or {}
        family = metadata.get("document_type") or "UNCLASSIFIED"
        pages = source.pages(name)
        for label, (key, candidate_key) in FIELDS.items():
            status = (metadata.get("field_review_statuses") or {}).get(label, "NOT_FOUND")
            old_status = (old.get("field_review_statuses") or {}).get(label, "NOT_FOUND")
            if label == "Country/Territory":
                applicability, classification, reason, action = classify_territory(metadata, family, status, pages)
            else:
                applicability, classification, reason, action = classify_protocol(
                    metadata, family, status, pages, ocr_variants)
            page, evidence = field_evidence(metadata, key, candidate_key)
            current_value = as_list(metadata.get(key)) or as_list(metadata.get(candidate_key))
            previous_value = as_list(old.get(key)) or as_list(old.get(candidate_key))
            audit_rows.append({
                "Document": name,
                "Production document": "NO (synthetic fixture)" if name.startswith("TEST_") else "YES",
                "Document family": family,
                "Metadata field": label,
                "Previous value": text_of(previous_value),
                "Current value": text_of(current_value),
                "Current value type": "OFFICIAL" if metadata.get(key) else "CANDIDATE" if current_value else "",
                "Current status": status,
                "Applicability": applicability,
                "Classification": classification,
                "Source page": page,
                "Source evidence": evidence,
                "Missing reason": reason,
                "Recommended action": action,
            })
            changes = []
            if as_list(old.get(key)) != as_list(metadata.get(key)):
                changes.append("VALUE_ADDED" if not old.get(key) else
                               "VALUE_LOST" if not metadata.get(key) else "VALUE_CHANGED")
            if as_list(old.get(candidate_key)) != as_list(metadata.get(candidate_key)):
                changes.append("CANDIDATES_CHANGED")
            if old_status != status:
                changes.append(f"STATUS {old_status} -> {status}")
            if changes:
                lost = [v for v in as_list(old.get(key)) if v not in as_list(metadata.get(key))]
                regression_rows.append({
                    "Document": name,
                    "Field": label,
                    "Previous value": text_of(previous_value),
                    "New value": text_of(current_value),
                    "Change type": "; ".join(changes),
                    "Validation status": (
                        "REGRESSION: previously extracted value lost" if lost
                        else "SOURCE_SUPPORTED_REVIEW_REQUIRED" if status == "REVIEW_REQUIRED" and evidence
                        else "SOURCE_SUPPORTED" if evidence else "REVIEW_REQUIRED: no evidence recorded"
                    ),
                    "Source evidence": f"Page {page}: {evidence}" if evidence else "",
                })

    other_diffs = Counter()
    for name, result in current.items():
        old = (baseline.get(name) or {}).get("metadata") or {}
        new = result["metadata"]
        for key in set(old) | set(new):
            if key in FIELD_KEYS or key == "field_review_statuses" or key == "field_evidence":
                continue
            if old.get(key) != new.get(key):
                other_diffs[key] += 1
        old_status = {k: v for k, v in (old.get("field_review_statuses") or {}).items() if k not in FIELDS}
        new_status = {k: v for k, v in (new.get("field_review_statuses") or {}).items() if k not in FIELDS}
        if old_status != new_status:
            other_diffs["field_review_statuses (other fields)"] += 1
        old_evidence = {k: v for k, v in (old.get("field_evidence") or {}).items() if k not in FIELD_KEYS}
        new_evidence = {k: v for k, v in (new.get("field_evidence") or {}).items() if k not in FIELD_KEYS}
        if old_evidence != new_evidence:
            other_diffs["field_evidence (other fields)"] += 1

    for path, rows in (
        (OUTPUT_FOLDER / "territory_protocol_audit.csv", audit_rows),
        (OUTPUT_FOLDER / "territory_protocol_regression.csv", regression_rows),
    ):
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            columns = list(rows[0]) if rows else ["Document"]
            writer = csv.DictWriter(handle, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)

    production = [row for row in audit_rows if row["Production document"] == "YES"]
    print(f"Baseline: {args.baseline}")
    print(f"Production documents: {len({row['Document'] for row in production})}; "
          f"fixtures: {len({row['Document'] for row in audit_rows}) - len({row['Document'] for row in production})}")
    for label in FIELDS:
        rows = [row for row in production if row["Metadata field"] == label]
        before = Counter(
            ((baseline.get(row["Document"]) or {}).get("metadata", {}).get("field_review_statuses") or {}).get(label)
            for row in rows
        )
        print(f"\n{label} (production): before {dict(before)} -> after {dict(Counter(r['Current status'] for r in rows))}")
        print("  classification:", dict(Counter(r["Classification"] or "-" for r in rows)))
        print("  applicability:", dict(Counter(r["Applicability"] for r in rows)))
        for row in rows:
            if row["Classification"] in {"POSSIBLE_EXTRACTION_FAILURE", "MANUAL_REVIEW_REQUIRED"}:
                print(f"    {row['Classification']:<28} {row['Document'][:42]:<42} {row['Missing reason'][:110]}")
    print(f"\nRegression rows: {len(regression_rows)}")
    for row in regression_rows:
        print(f"  {row['Document'][:40]} | {row['Field']} | {row['Previous value'][:40]} -> {row['New value'][:40]} | "
              f"{row['Change type']} | {row['Validation status']}")
    print("Other metadata differences vs baseline:", dict(other_diffs) or "NONE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
