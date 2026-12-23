"""Deterministic validation of six metadata fields against source text.

Fields: Effective Date, Main Business Agreement, Organization, Products,
Nature of Relationship, Type of Document. Reads output/extraction_results.json and
the cached document text; writes output/final_six_fields_validation.csv. It never
modifies extraction. Results are deterministic source checks, not human review.
"""

import csv
import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

from audit_metadata_quality import SourceText, short
from config.settings import OUTPUT_FOLDER


SUPPORTED = "SOURCE_SUPPORTED"
SUPPORTED_REVIEW = "SOURCE_SUPPORTED_REVIEW_REQUIRED"
FAILURE = "POSSIBLE_EXTRACTION_FAILURE"
NO_EVIDENCE = "NO_SOURCE_EVIDENCE_FOUND"
NOT_APPLICABLE = "NOT_APPLICABLE_PENDING_CONFIRMATION"
MANUAL = "MANUAL_REVIEW_REQUIRED"
MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
DATE_TEXT = (
    rf"\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{MONTHS}|[A-Z][a-z]{{2}})\.?,?\s+\d{{4}}|"
    rf"(?:{MONTHS}|[A-Z][a-z]{{2}})\.?\s+\d{{1,2}},?\s+\d{{4}}"
)
CONTACT_CONTEXT = re.compile(
    r"\b(?:Tel|Fax|Phone|E-?mail|Address|Street|Road|Avenue|Drive|Floor|Suite|P\.?O\.?\s*Box|"
    r"Contact|Mobile|Cedex|Postal)\b", re.IGNORECASE)
PARTY_CONTEXT = re.compile(
    r"\b(?:between|by\s+and\s+between|and\s+between|on\s+behalf\s+of|hereinafter|"
    r"(?:a|an)\s+(?:company|corporation)|organi[sz]ed|incorporated|SIGNED|Party|Parties|"
    r"Distributor|CRO|Sponsor|Licensee|Licensor)\b", re.IGNORECASE)
RELATIONSHIP_TERMS = {
    "Distribution": r"\bDistribut(?:ion|or)\b",
    "Licensing": r"\bLicen[cs](?:e|ing|ee|or)\b",
    "Supply": r"\bSupply\b",
    "Services": r"\bServices?\s+Agreement\b|\bMaster\s+Services\b|\bCRO\b",
    "Collaboration": r"\bCollaboration\b",
    "Joint Venture": r"\bJoint\s+Venture\b",
}
FAMILY_TITLES = (
    ("RELATED_CORRESPONDENCE", r"\b(?:Kind\s+regards|Dear\s+[A-Z]|Subject:|From:\s|Sent:\s)"),
    ("AMENDMENT", r"\bAMENDMENT\b\s*(?:#|NO\.?|NUMBER|\d|ONE|TWO|TO)"),
    ("CTSRP_CONTACT_LIST", r"\bCONTACT\s+LIST\b.{0,200}\b(?:CTSRP|Safety\s+Reporting\s+Procedure|Protocol)\b|\b(?:CTSRP|Protocol)\b.{0,200}\bCONTACT\s+LIST\b"),
    ("SDEA_CONTACT_LIST", r"\bCONTACT\s+LIST\b"),
    ("PVA_CONTACT_LIST", r"\bCONTACT\s+LIST\b"),
    ("CTSRP_AGREEMENT", r"\bSAFETY\s+REPORTING\s+PROCEDURE\b|\bCTSRP\b"),
    ("PVA_AGREEMENT", r"\bPHARMACOVIGILANCE\s+AGREEMENT\b|\bPVA\b"),
    ("SDEA_AGREEMENT", r"\bSAFETY\s+DATA\s+EXCHANGE\s+AGREEMENT\b|\bSDEA\b|\bSDE\s+AGREEMENT\b"),
)


def compact(value):
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def normalize(value):
    return re.sub(r"\s+", " ", value or "").strip()


def as_list(value):
    if not value:
        return []
    return value if isinstance(value, list) else [value]


def evidence(metadata, *keys):
    records = metadata.get("field_evidence") or {}
    for key in keys:
        record = records.get(key) or {}
        if record.get("snippet"):
            return record.get("page"), normalize(record["snippet"])
    return "", ""


def find_pages(pages, value, limit=3):
    key = compact(value)
    hits = []
    for page in pages:
        text = normalize(page.get("text"))
        if key and key in compact(text):
            hits.append(page.get("page"))
            if len(hits) >= limit:
                break
    return hits


def date_variants(iso):
    try:
        date = datetime.strptime(iso, "%Y-%m-%d")
    except (TypeError, ValueError):
        return []
    day, year = date.day, date.year
    month, short_month = date.strftime("%B"), date.strftime("%b")
    return [
        f"{day} {month} {year}", f"{day:02d} {month} {year}", f"{month} {day}, {year}",
        f"{month} {day} {year}", f"{day} {short_month} {year}", f"{day:02d} {short_month} {year}",
        f"{short_month} {day}, {year}", f"{day}{'th' if 4 <= day <= 20 or day % 10 > 3 else ['th','st','nd','rd'][day % 10]} {month} {year}",
    ]


def validate_effective_date(metadata, family, pages, status):
    value = metadata.get("effective_date")
    page, snippet = evidence(metadata, "effective_date", "effective_date_original", "effective_date_candidates")
    labelled = set()
    for item in pages:
        text = normalize(item.get("text"))
        for match in re.finditer(rf"\bEffective\s+Date(?:\s+of\s+Agreement)?\s*[:.]?\s*(?:Final\s+)?({DATE_TEXT})(?!\d)", text, re.I):
            labelled.add(compact(match.group(1)))
    if value:
        variants = [compact(v) for v in date_variants(value)]
        context_ok = bool(re.search(r"\beffective\b", snippet, re.I))
        in_snippet = any(v and v in compact(snippet) for v in variants)
        conflicting = [d for d in labelled if d not in variants]
        if conflicting and labelled - set(variants):
            return (SUPPORTED_REVIEW, page, snippet,
                    f"Other 'Effective Date' labels in the document carry different dates ({len(conflicting)})",
                    "Confirm which effective date governs (version/summary vs agreement)")
        if in_snippet and context_ok:
            return SUPPORTED, page, snippet, "", ""
        if in_snippet:
            return (SUPPORTED_REVIEW, page, snippet, "Date found but not in an explicit effective-date clause",
                    "Confirm the date is the agreement effective date (not version/signature date)")
        return (SUPPORTED_REVIEW if snippet else MANUAL, page, snippet,
                "Normalized date not found verbatim in evidence (possible OCR or format difference)",
                "Check the source page")
    reason = metadata.get("effective_date_review_reason")
    if reason or metadata.get("signature_date_review_pages"):
        pages_listed = ", ".join(str(p["page"]) for p in metadata.get("signature_date_review_pages") or [])
        return (MANUAL, page or pages_listed, snippet,
                f"{reason or 'Signature dates unreadable'}; signature pages {pages_listed or 'n/a'}",
                "Read handwritten signature dates manually; apply the contractual effective-date rule")
    if metadata.get("effective_date_candidates"):
        return (MANUAL, page, snippet, f"Only incomplete/partial candidates: {metadata['effective_date_candidates']}",
                "Confirm the full date from the source")
    if labelled:
        return (FAILURE, page, snippet, "Document has an 'Effective Date' label with a full date that was not extracted",
                "Inspect the effective-date pattern")
    return (NOT_APPLICABLE if family.endswith("CONTACT_LIST") or family == "RELATED_CORRESPONDENCE" else NO_EVIDENCE,
            page, snippet, "No explicit effective-date provision found in extracted text",
            "Confirm with the source / business whether an effective date applies")


def validate_main_business_agreement(metadata, family, pages, status):
    value = metadata.get("main_business_agreement")
    candidates = as_list(metadata.get("main_business_agreement_candidates"))
    page, snippet = evidence(metadata, "main_business_agreement")
    referenced = set()
    for item in pages:
        text = normalize(item.get("text"))
        for match in re.finditer(
            r"\b((?:[A-Z][A-Za-z&-]+\s+){1,5}Agreement)\s+(?:dated|effective|entered\s+into)\b", text):
            title = re.sub(r"^(?:The|This|That|Certain|And|Or|Such|First|Second|Third)\s+", "", match.group(1))
            if not re.search(r"\b(?:Safety\s+Data\s+Exchange|Pharmacovigilance|This)\b", title, re.I):
                referenced.add(compact(title))
    if value:
        title = re.split(r"\s+dated\s+", str(value), maxsplit=1, flags=re.I)[0]
        found = bool(find_pages(pages, title, 1)) and bool(snippet)
        if status == "REVIEW_REQUIRED" or len(candidates) > 1:
            return (SUPPORTED_REVIEW if found else MANUAL, page, snippet,
                    f"Multiple or ambiguous governing agreements: {candidates or value}",
                    "Confirm which referenced agreement governs this document")
        if len(referenced) > 1:
            return (SUPPORTED_REVIEW if found else MANUAL, page, snippet,
                    f"{len(referenced)} different dated agreements are referenced in the document",
                    "Confirm the selected agreement is the governing one")
        if not re.search(r"\b\d{4}\b", str(value)) and not family.endswith("CONTACT_LIST"):
            return (SUPPORTED_REVIEW if found else MANUAL, page, snippet,
                    "Agreement title has no date; may be ambiguous if several such agreements exist",
                    "Confirm the referenced agreement and its date")
        return (SUPPORTED if found else SUPPORTED_REVIEW, page, snippet,
                "" if found else "Agreement title not found in extracted text", "")
    if candidates:
        return (MANUAL, page, snippet, f"Candidates only: {candidates}", "Select the governing agreement")
    if referenced:
        return (FAILURE, page, snippet, f"{len(referenced)} dated agreement reference(s) present but none extracted",
                "Inspect main-business-agreement rules")
    return (NO_EVIDENCE if not family.endswith("CONTACT_LIST") else NOT_APPLICABLE, page, snippet,
            "No referenced business agreement found", "Confirm with the business")


def validate_organization(metadata, family, pages, status):
    organizations = as_list(metadata.get("organization"))
    page, snippet = evidence(metadata, "organization")
    if not organizations and family == "RELATED_CORRESPONDENCE" and metadata.get("organization_mentions"):
        roles = "; ".join(f"{m['name']} ({m['role']})" for m in metadata["organization_mentions"])
        return (NOT_APPLICABLE, page, snippet,
                f"Correspondence names no contracting parties; organizations mentioned: {roles}",
                "Business to confirm Organization (contracting parties) does not apply to correspondence")
    if not organizations:
        return (FAILURE if any(PARTY_CONTEXT.search(normalize(p.get("text"))) for p in pages[:2]) else NO_EVIDENCE,
                page, snippet, "No organization extracted", "Inspect party extraction on the first pages")
    issues = []
    keys = [compact(o) for o in organizations]
    duplicates = sorted({o for o, k in zip(organizations, keys)
                         if any(k != other and (k.startswith(other) or other.startswith(k)) for other in keys)})
    if duplicates:
        issues.append(f"Possible duplicate/variant names: {duplicates}")
    ocr = [o for o in organizations if re.search(r"\b(?:[l1]nc|L[1I]mited|Gi[1I]ead|Gilcad)\b|\d[A-Za-z]|[A-Za-z]\d", o)]
    if ocr:
        issues.append(f"Possible OCR corruption: {ocr}")
    contact_only, missing = [], []
    for organization in organizations:
        key = compact(organization)
        contexts = []
        for item in pages:
            text = normalize(item.get("text"))
            compacted_positions = [m.start() for m in re.finditer(re.escape(organization.split(",")[0][:20]), text, re.I)]
            contexts += [text[max(0, pos - 120):pos + 120] for pos in compacted_positions]
        if not contexts and not find_pages(pages, organization):
            missing.append(organization)
        elif contexts and not any(PARTY_CONTEXT.search(c) for c in contexts) and all(CONTACT_CONTEXT.search(c) for c in contexts):
            contact_only.append(organization)
        del key
    if missing:
        issues.append(f"Not found in extracted text: {missing}")
    if contact_only:
        issues.append(f"Appears only in contact/address details: {contact_only}")
    if status == "REVIEW_REQUIRED":
        issues.append("Pipeline status REVIEW_REQUIRED")
    if missing:
        return MANUAL, page, snippet, "; ".join(issues), "Verify the legal entity names against the source"
    if issues:
        return SUPPORTED_REVIEW, page, snippet, "; ".join(issues), "Confirm contracting parties and normalized names"
    return SUPPORTED, page, snippet, "", ""


def validate_products(metadata, family, pages, status):
    products = as_list(metadata.get("products"))
    extra = as_list(metadata.get("additional_product_identifiers"))
    page, snippet = evidence(metadata, "products")
    if status == "NOT_APPLICABLE":
        return (NOT_APPLICABLE, page, snippet, "Source states there is no medicinal product in this study",
                "None (explicit statement)")
    if not products:
        return (NOT_APPLICABLE if family.endswith("CONTACT_LIST") else NO_EVIDENCE, page, snippet,
                "No product extracted", "Confirm with the source")
    missing = [p for p in products if not find_pages(pages, p, 1)]
    unrelated = []
    for product in products:
        windows = []
        for item in pages:
            text = normalize(item.get("text"))
            windows += [text[max(0, m.start() - 150):m.end() + 60]
                        for m in re.finditer(re.escape(str(product)), text, re.I)]
        if windows and all(
            re.search(r"\bAgreement\s+(?:dated|between)\b", w) or CONTACT_CONTEXT.search(w) for w in windows
        ):
            unrelated.append(product)
    issues = []
    if missing:
        issues.append(f"Not found in extracted text: {missing}")
    if extra:
        issues.append(f"Additional/conflicting identifiers retained for review: {extra}")
    if status == "REVIEW_REQUIRED":
        issues.append("Pipeline status REVIEW_REQUIRED")
    if unrelated:
        issues.append(f"Mentioned only in referenced-agreement or contact context: {unrelated}")
    if missing:
        return MANUAL, page, snippet, "; ".join(issues), "Verify product names/identifiers against the source"
    if issues:
        return SUPPORTED_REVIEW, page, snippet, "; ".join(issues), "Confirm product scope and identifiers"
    return SUPPORTED, page, snippet, "", ""


def validate_relationship(metadata, family, pages, status):
    values = as_list(metadata.get("nature_of_relationship")) or []
    candidates = as_list(metadata.get("relationship_candidates"))
    page, snippet = evidence(metadata, "nature_of_relationship", "relationship_candidates")
    text = " ".join(normalize(p.get("text")) for p in pages)
    governing = normalize(str(metadata.get("main_business_agreement") or ""))
    mentioned = sorted(
        name for name, pattern in RELATIONSHIP_TERMS.items()
        if re.search(rf"(?:{pattern})[^.]{{0,40}}\bAgreement\b|\bAgreement\b[^.]{{0,10}}(?:{pattern})", text, re.I)
        or re.search(pattern, governing, re.I)
    )
    if values or candidates:
        def wording_found(relationship):
            parts = [part.strip() for part in re.split(r"\s+and\s+|/", relationship) if part.strip()]
            return any(
                re.search(RELATIONSHIP_TERMS.get(part, re.escape(part[:6])), text, re.I) for part in parts
            )

        supported = [v for v in values + candidates if wording_found(v)]
        extra = [m for m in mentioned if m not in values + candidates]
        issues = []
        if status == "REVIEW_REQUIRED":
            issues.append(f"Pipeline status REVIEW_REQUIRED; candidates {candidates or values}")
        if extra:
            issues.append(f"Other relationship agreements also referenced: {extra}")
        unsupported = [v for v in values + candidates if v not in supported]
        if unsupported:
            issues.append(f"No relationship wording found for: {unsupported}")
        if issues:
            return SUPPORTED_REVIEW if supported else MANUAL, page, snippet, "; ".join(issues), (
                "Confirm the governing business relationship(s)")
        return SUPPORTED, page, snippet, "", ""
    if mentioned:
        return (FAILURE, page, snippet, f"Relationship agreement wording present ({mentioned}) but not extracted",
                "Inspect relationship rules")
    if family.endswith("CONTACT_LIST") or family == "RELATED_CORRESPONDENCE":
        return (NOT_APPLICABLE, page, snippet, "No relationship wording; contact list/correspondence",
                "Confirm whether the relationship should be inherited from the governing agreement")
    return (NO_EVIDENCE, page, snippet, "No governing business relationship wording found",
            "Confirm from the governing agreement")


def validate_document_type(metadata, family, pages, status, file_name):
    first = normalize(" ".join(p.get("text", "") for p in pages[:2]))[:3000]
    # OCR sometimes drops spaces ("PharmacovigilanceAgreement"), so cues are
    # matched against both the normal and a space-free form of the text.
    spaceless = re.sub(r"\s+", "", first)
    cues = [
        name for name, pattern in FAMILY_TITLES
        if re.search(pattern, first, re.I | re.S)
        or re.search(re.sub(r"\\s[+*]?", r"\\s*", pattern).replace(r"\b", ""), spaceless, re.I | re.S)
    ]
    page, snippet = evidence(metadata, "document_type")
    issues = []
    if family not in cues:
        issues.append(f"Family {family} not supported by first-page cues {cues or 'none'}")
    if re.search(r"\bSUMMARY\b", first[:600], re.I) and family.endswith("AGREEMENT"):
        issues.append("First page describes the document as a summary, not a full agreement")
    if family == "AMENDMENT" and not re.search(r"\bAmendment\b", first, re.I):
        issues.append("Classified as amendment without amendment wording on the first pages")
    if issues:
        return (MANUAL if family not in cues else SUPPORTED_REVIEW, page or 1, snippet or short(first, 250),
                "; ".join(issues), "Confirm document family from the document title/content")
    return SUPPORTED, page or 1, snippet or short(first, 250), "", ""


VALIDATORS = (
    ("Effective Date", "effective_date", validate_effective_date),
    ("Main Business Agreement", "main_business_agreement", validate_main_business_agreement),
    ("Organization", "organization", validate_organization),
    ("Products", "products", validate_products),
    ("Nature of Relationship", "nature_of_relationship", validate_relationship),
    ("Type of Document", "document_type", validate_document_type),
)


def validate(results=None):
    if results is None:
        with (OUTPUT_FOLDER / "extraction_results.json").open(encoding="utf-8") as handle:
            results = json.load(handle)
    source = SourceText()
    rows = []
    for result in sorted(results, key=lambda item: item["file_name"].casefold()):
        name = result["file_name"]
        metadata = result.get("metadata") or {}
        family = metadata.get("document_type") or "UNCLASSIFIED"
        pages = source.pages(name)
        statuses = metadata.get("field_review_statuses") or {}
        for label, key, validator in VALIDATORS:
            status = statuses.get(label, "NOT_FOUND")
            if result.get("status") != "PROCESSED":
                outcome = (MANUAL, "", "", f"Processing status {result.get('status')}", "Fix processing failure")
            elif label == "Type of Document":
                outcome = validator(metadata, family, pages, status, name)
            else:
                outcome = validator(metadata, family, pages, status)
            validation, page, snippet, reason, action = outcome
            value = metadata.get(key)
            if label == "Nature of Relationship" and not value:
                value = metadata.get("relationship_candidates")
            rows.append({
                "Document": name,
                "Production document": "NO (synthetic fixture)" if name.startswith("TEST_") else "YES",
                "Document family": family,
                "Metadata field": label,
                "Extracted value": "; ".join(str(v) for v in as_list(value)),
                "Extraction status": status,
                "Source page": page if page is not None else "",
                "Source evidence": short(snippet, 400) if snippet else "",
                "Validation result": validation,
                "Review reason": reason,
                "Recommended action": action,
                "Human verified": "NO",
            })
    path = OUTPUT_FOLDER / "final_six_fields_validation.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return rows


def main():
    rows = validate()
    production = [row for row in rows if row["Production document"] == "YES"]
    print(f"Rows: {len(rows)} (production {len(production)})")
    for label, _, _ in VALIDATORS:
        counts = Counter(row["Validation result"] for row in production if row["Metadata field"] == label)
        print(f"  {label:<24} {dict(sorted(counts.items()))}")
    for row in production:
        if row["Validation result"] in {FAILURE, MANUAL}:
            print(f"    {row['Validation result']:<28} {row['Metadata field']:<24} {row['Document'][:36]:<36} "
                  f"{row['Review reason'][:120]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
