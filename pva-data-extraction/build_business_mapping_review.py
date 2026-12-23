"""Build output/business_mapping_review.xlsx for business review of four fields.

Read-only with respect to extraction: reads output/extraction_results.json,
config mappings, and the cached document text. Official metadata fields are
never populated; proposed approved values are left blank for reviewers.
"""

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from audit_metadata_quality import SourceText, find_signal, short
from config.settings import OUTPUT_FOLDER


ROOT = Path(__file__).resolve().parent
FIELDS = (
    ("Third Party Type", "third_party_type", "third_party_type_candidates"),
    ("Third Party Category", "third_party_category", "third_party_category_candidates"),
    ("Therapeutic Area", "therapeutic_area", "therapeutic_area_candidates"),
    ("Service Line Category", "service_line_category", "service_line_category_candidates"),
)
PENDING = "PENDING_APPROVED_MAPPING"


def load_json(path):
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def equivalence_key(value):
    # Only case, spacing and punctuation differences count as equivalent.
    return re.sub(r"[^a-z0-9]+", " ", str(value).casefold()).strip()


def evidence_for(metadata, candidate_key, value):
    record = ((metadata.get("field_evidence") or {}).get(candidate_key) or {})
    item = (record.get("item_evidence") or {}).get(value) or {}
    if not item.get("snippet"):
        return None
    origin = item.get("evidence_origin") or "document_text"
    products = item.get("source_products") or []
    prefix = f"Inferred from product(s) {', '.join(products)}. " if origin == "product_mapping" else ""
    return {
        "page": item.get("page"),
        "origin": origin,
        "text": prefix + short(item["snippet"], 350),
    }


def missing_reason(label, metadata, family):
    relationship = metadata.get("nature_of_relationship")
    relationships = relationship if isinstance(relationship, list) else [relationship] if relationship else []
    relationships += [r for r in metadata.get("relationship_candidates") or [] if r not in relationships]
    if label in {"Third Party Type", "Third Party Category"}:
        if not relationships:
            return ("No Nature of Relationship value or candidate was extracted; candidates for this "
                    "field are derived only from the relationship")
        return (f"Relationship {relationships} has no candidate mapping for this field")
    if label == "Therapeutic Area":
        products = metadata.get("products") or []
        if not products:
            return ("No explicit disease/indication wording in the opening text or indication clauses, "
                    "and no products extracted for product-based inference")
        return ("No explicit disease/indication wording in the opening text or indication clauses; "
                f"extracted products {products} are not in config/product_therapeutic_candidates.json")
    if family != "SDEA_AGREEMENT" and "Services" not in relationships:
        return (f"Service-line candidates are only generated for SDEA_AGREEMENT safety-scope wording "
                f"or a 'Services' relationship; document family is {family}")
    return ("No 'govern ... safety data exchange' scope wording and no 'Services' relationship found")


def next_action(label, signal, family):
    if signal:
        return (f"Review the keyword evidence; if it establishes a {label.lower()}, record the value "
                "manually or approve a candidate rule for this pattern")
    if family.endswith("CONTACT_LIST") or family == "RELATED_CORRESPONDENCE":
        return (f"Confirm with the business whether {label} applies to {family}; if so, take the value "
                "from the governing agreement")
    return f"Confirm absence against the source document; record the value manually if present"


def style_sheet(sheet, widths):
    header_fill = PatternFill("solid", fgColor="1F4E78")
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions


def main():
    results = load_json(OUTPUT_FOLDER / "extraction_results.json")
    approved = load_json(ROOT / "config" / "business_metadata_mappings.json")
    source = SourceText()

    summary = defaultdict(lambda: {"originals": [], "documents": [], "families": set(), "evidence": None,
                                   "statuses": defaultdict(int)})
    document_rows, missing_rows = [], []
    for result in sorted(results, key=lambda item: item["file_name"].casefold()):
        name = result["file_name"]
        metadata = result.get("metadata") or {}
        family = metadata.get("document_type") or "UNCLASSIFIED"
        statuses = metadata.get("field_review_statuses") or {}
        for label, key, candidate_key in FIELDS:
            candidates = metadata.get(candidate_key) or []
            official = metadata.get(key)
            status = statuses.get(label, "NOT_FOUND")
            for value in candidates:
                group = summary[(label, equivalence_key(value))]
                if value not in group["originals"]:
                    group["originals"].append(value)
                if name not in group["documents"]:
                    group["documents"].append(name)
                group["families"].add(family)
                group["statuses"][status] += 1
                evidence = evidence_for(metadata, candidate_key, value)
                if evidence and not group["evidence"]:
                    group["evidence"] = {**evidence, "document": name}
                document_rows.append([
                    name, family, label, value,
                    "" if official in (None, "", []) else json.dumps(official, ensure_ascii=False)
                    if isinstance(official, (list, dict)) else str(official),
                    status, "", "",
                    evidence["page"] if evidence and evidence["page"] is not None else "",
                    evidence["text"] if evidence else "NO EVIDENCE RECORDED",
                    evidence["origin"] if evidence else "",
                ])
            if not candidates:
                signal = find_signal(label, source.pages(name))
                missing_rows.append([
                    name, family, label,
                    f"{missing_reason(label, metadata, family)} (current status {status})",
                    (f"YES - keyword signal ({signal['count']} hit(s), first on page {signal['page']}): "
                     f"{short(signal['snippet'], 250)}") if signal else
                    "NO - no keyword signal in extracted text (absence not human-verified)",
                    next_action(label, signal, family),
                ])

    summary_rows = []
    for (label, _), group in sorted(summary.items(), key=lambda item: (
        [f[0] for f in FIELDS].index(item[0][0]), -len(item[1]["documents"]), item[1]["originals"][0]
    )):
        value = group["originals"][0]
        key = [f[1] for f in FIELDS if f[0] == label][0]
        approved_values = approved.get(key) or {}
        is_approved = value in approved_values or value in approved_values.values()
        evidence = group["evidence"]
        related = sorted({
            other["originals"][0] for (other_label, other_key), other in summary.items()
            if other_label == label and other is not group
            and (other_key.startswith(equivalence_key(value) + " ")
                 or equivalence_key(value).startswith(other_key + " "))
        })
        summary_rows.append([
            label, value, len(group["documents"]), "; ".join(sorted(group["families"])),
            evidence["document"] if evidence else group["documents"][0],
            (f"Page {evidence['page']}: {evidence['text']}" if evidence and evidence["page"] is not None
             else evidence["text"] if evidence else "NO EVIDENCE RECORDED"),
            "APPROVED" if is_approved else PENDING,
            "; ".join(group["originals"]),
            "; ".join(f"{status}={count}" for status, count in sorted(group["statuses"].items())),
            "; ".join(related) if related else "",
        ])

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Candidate Summary"
    sheet.append([
        "Metadata Field", "Candidate Value", "Document Count", "Document Families",
        "Example Document", "Source Evidence", "Approval Status",
        "Original Candidate Values (grouped only if identical ignoring case/spacing/punctuation)",
        "Current Pipeline Statuses", "Related Candidates (not merged)",
    ])
    for row in summary_rows:
        sheet.append(row)
    style_sheet(sheet, (22, 32, 10, 34, 42, 80, 26, 34, 34, 30))

    sheet = workbook.create_sheet("Document-Level Mapping")
    sheet.append([
        "Document Name", "Document Family", "Metadata Field", "Extracted Candidate",
        "Current Official Value", "Current Status", "Proposed Approved Value", "Reviewer Comments",
        "Evidence Page", "Source Evidence", "Evidence Origin",
    ])
    for row in document_rows:
        sheet.append(row)
    style_sheet(sheet, (42, 22, 22, 32, 18, 26, 26, 30, 9, 80, 18))
    reviewer_fill = PatternFill("solid", fgColor="FFF2CC")
    for row in sheet.iter_rows(min_row=2, min_col=7, max_col=8):
        for cell in row:
            cell.fill = reviewer_fill

    sheet = workbook.create_sheet("Missing Candidates")
    sheet.append([
        "Document Name", "Document Family", "Metadata Field", "Missing Reason",
        "Source Evidence Available", "Recommended Next Action",
    ])
    for row in missing_rows:
        sheet.append(row)
    style_sheet(sheet, (42, 22, 22, 70, 70, 60))

    notes = workbook.create_sheet("Read Me")
    for line in (
        ["Business mapping review workbook"],
        ["Source: output/extraction_results.json (latest bulk extraction, read-only)."],
        ["No approved business dropdown values exist yet (config/business_metadata_mappings.json is empty)."],
        [f"All candidates are {PENDING}; official metadata fields were not populated."],
        ["Candidates are grouped only when identical after ignoring case, spacing and punctuation."],
        ["Hierarchical or similar candidates (e.g. 'Infectious Diseases' vs 'Infectious Diseases / HIV') are listed separately under 'Related Candidates'."],
        ["Fill 'Proposed Approved Value' and 'Reviewer Comments' (yellow) during business review."],
        ["'Source Evidence Available' on Missing Candidates is a keyword signal only, not a verified value."],
    ):
        notes.append(line)
    notes.column_dimensions["A"].width = 120

    path = OUTPUT_FOLDER / "business_mapping_review.xlsx"
    workbook.save(path)
    print(f"Saved {path}")
    print(f"Candidate Summary rows: {len(summary_rows)}")
    for row in summary_rows:
        print(f"  {row[0]:<22} {row[1]:<36} docs={row[2]:<3} {row[6]}  related=[{row[9]}]")
    print(f"Document-Level Mapping rows: {len(document_rows)}")
    print(f"Missing Candidates rows: {len(missing_rows)}")
    by_field = defaultdict(lambda: [0, 0])
    for row in missing_rows:
        by_field[row[2]][0] += 1
        by_field[row[2]][1] += row[4].startswith("YES")
    for label, (count, with_signal) in by_field.items():
        print(f"  missing {label:<22} {count:>3} documents ({with_signal} with keyword signal)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
