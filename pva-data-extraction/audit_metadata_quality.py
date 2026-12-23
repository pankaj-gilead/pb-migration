"""Deterministic metadata quality audit over existing bulk extraction results.

Reads output/extraction_results.json, output/metadata_regression_report.csv,
the per-page text cache, and the original documents. It does not run or change
extraction and does not write the bulk outputs.
"""

import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from pypdf import PdfReader

from config.settings import OUTPUT_FOLDER
from src.extraction.obligation_extractor import extract_obligations, extract_timeline
from src.processing.bulk_processor import normalize_signature_date_candidates
from src.extraction.metadata_extractor import get_document_text
from src.utils.pdf_parser import _ocr_page
from test_three_documents import FIELDS, populated


ROOT = Path(__file__).resolve().parent
DOCUMENTS = ROOT / "documents"
OUTPUT = OUTPUT_FOLDER
SAMPLE_SIZE = 10
PROTECTED = {
    "Organization", "Products", "Protocol", "Effective Date", "Country/Territory",
    "Nature of Relationship", "Type of Document", "Main Business Agreement",
}
MAPPING_FIELDS = (
    ("Third Party Type", "third_party_type", "third_party_type_candidates"),
    ("Third Party Category", "third_party_category", "third_party_category_candidates"),
    ("Therapeutic Area", "therapeutic_area", "therapeutic_area_candidates"),
    ("Service Line Category", "service_line_category", "service_line_category_candidates"),
)
MONTHS = (
    "january", "february", "march", "april", "may", "june", "july",
    "august", "september", "october", "november", "december",
)
DATE_TEXT = (
    r"\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\.?,?\s+\d{4}|"
    r"[A-Za-z]{3,9}\.?\s+\d{1,2},?\s+\d{4}|\d{1,2}[./-]\d{1,2}[./-]\d{2,4}"
)

# Keyword signals only: a hit means "look here", not "value exists".
EVIDENCE_SIGNALS = {
    "Protocol": r"\b(?:GS|GX|CO)-[A-Z]{2}-\d{3}-\d{3,4}\b|\bProtocol\s+(?:No\.?|Number|#)\s*:?\s*[A-Z0-9][A-Z0-9-]{3,}",
    "Effective Date": rf"\bEffective\s+Date\b[^.]{{0,60}}?(?:{DATE_TEXT})|\beffective\s+(?:as\s+of|on|from)\s+(?:{DATE_TEXT})",
    "Country/Territory": r"[\"“]Territor(?:y|ies)[\"”]\s*(?:means|shall\s+mean)|\bTerritor(?:y|ies)\s*:\s*[A-Z]",
    "Nature of Relationship": r"\b(?:Distribution|Licen[cs]e|Co-?Promotion|Collaboration|Supply|Services|Joint\s+Venture|Consulting)\s+Agreement\b",
    "Organization": r"\b[A-Z][A-Za-z&.\-]+(?:\s+[A-Z][A-Za-z&.\-]+){0,5},?\s+(?:Inc\.?|Ltd\.?|Limited|LLC|GmbH|S\.A\.|AG|B\.V\.|Corporation|Company)\b",
    "Main Business Agreement": r"\b(?:Distribution|Licen[cs]e|Supply|Collaboration|Services|Master|Clinical\s+Trial|Safety\s+Data\s+Exchange)\s+Agreement\s+(?:dated|effective|between|of)\b",
    "Obligation": r"\b(?:shall|must|agrees?\s+to|(?:is|are)\s+responsible\s+for|(?:is|are)\s+required\s+to)\b",
    "Third Party Type": r"\b(?:Distributor|Contract\s+Research\s+Organi[sz]ation|CRO|Licensee|Licensor|Collaborator)\b",
    "Third Party Category": r"\b(?:Distributor|Contract\s+Research\s+Organi[sz]ation|CRO|Licensee|Licensor|Collaborator)\b",
    "Therapeutic Area": r"\b(?:HIV|hepatitis|HBV|HCV|antifungal|fungal\s+infection|oncology|pulmonary\s+arterial\s+hypertension)\b",
    "Service Line Category": r"\b(?:pharmacovigilance|safety\s+data\s+exchange|safety\s+reporting)\b",
}
SIGNAL_MINIMUM = {"Obligation": 3}
NOT_A_DUTY = re.compile(
    r"^(?:shall|will)\s+(?:have\s+the\s+right|be\s+entitled|be\s+deemed|"
    r"be\s+governed|be\s+construed|be\s+interpreted|survive|terminate|"
    r"have\s+the\s+meaning|be\s+effective|become\s+effective|take\s+effect|"
    r"supersede|remain\s+in)\b|^may\b",
    re.IGNORECASE,
)
INTERPRETIVE = re.compile(
    r"\b(?:if|unless|where|should|in\s+the\s+event|subject\s+to|provided\s+that|"
    r"as\s+(?:set\s+forth|described|defined|specified)\s+in|"
    r"in\s+accordance\s+with\s+(?:Section|Table|Appendix|Annex|Schedule)|"
    r"(?:timelines?|table|schedule)\s+(?:below|above)|as\s+agreed|"
    r"Tables?\s+\w+|Section\s+\d|Appendix|Annex|Schedule|otherwise\s+agreed)\b",
    re.IGNORECASE,
)
OCR_ARTIFACT = re.compile(
    r"\ufffd|[|¦]|\b[a-z]+[0-9][a-z]+\b|[A-Za-z]{2,}[0-9][A-Za-z]{2,}|"
    r"\s[.,;:]{2,}|\b(?:\d+(?:\.\d+){1,4}\s+){2,}|(?<=\s)[zo•▪]\s(?=[A-Z])",
)
MERGED_CLAUSE = re.compile(
    r"(?:,\s*whereas\b|\bIf\s+there\s+are\b|\s(?:[A-Z][\w&-]+)\s+(?:shall|must|is\s+responsible|do|will)\s)",
)
DANGLING = re.compile(
    r"\b(?:and|or|the|to|of|by|with|a|an|in|for|as|such|any|its|their|that|this)$",
    re.IGNORECASE,
)


def load_json(path):
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def normalize(value):
    return re.sub(r"\s+", " ", value or "").strip()


def compact(value):
    return re.sub(r"[^a-z0-9]+", "", (value or "").casefold())


def short(value, limit=400):
    value = normalize(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))
    return value if len(value) <= limit else value[:limit] + "..."


class SourceText:
    """Read-only access to cached pipeline text and the original documents."""

    def __init__(self):
        self._pages = {}
        self._fresh = {}

    def pages(self, file_name):
        if file_name not in self._pages:
            path = DOCUMENTS / file_name
            cache = OUTPUT / "text_cache" / f"{path.stem}.pages.json"
            if path.suffix.lower() == ".pdf" and cache.is_file():
                self._pages[file_name] = load_json(cache)
            elif path.suffix.lower() == ".docx" and path.is_file():
                self._pages[file_name] = [{"page": None, "text": get_document_text(str(path))}]
            else:
                self._pages[file_name] = []
        return self._pages[file_name]

    def fresh_page(self, file_name, page):
        """Re-read one page from the original document (embedded text, else Windows OCR)."""
        key = (file_name, page)
        if key not in self._fresh:
            path = DOCUMENTS / file_name
            try:
                if path.suffix.lower() == ".docx":
                    self._fresh[key] = (get_document_text(str(path)), "original DOCX")
                else:
                    embedded = PdfReader(str(path)).pages[page - 1].extract_text() or ""
                    if embedded.strip():
                        self._fresh[key] = (embedded, "original PDF embedded text")
                    else:
                        self._fresh[key] = (_ocr_page(path, page - 1), "original PDF via Windows OCR")
            except Exception as exc:
                self._fresh[key] = ("", f"UNAVAILABLE: {type(exc).__name__}: {exc}")
        return self._fresh[key]


def find_signal(field, pages):
    pattern = EVIDENCE_SIGNALS.get(field)
    if not pattern:
        return None
    hits = []
    for page in pages:
        text = normalize(page.get("text"))
        for match in re.finditer(pattern, text, re.IGNORECASE if field != "Protocol" else 0):
            hits.append((page.get("page"), text[max(0, match.start() - 80):match.end() + 80]))
    if len(hits) < SIGNAL_MINIMUM.get(field, 1):
        return None
    return {"count": len(hits), "page": hits[0][0], "snippet": hits[0][1]}


# ---------------------------------------------------------------- obligations

def select_obligation_sample(results):
    by_family = defaultdict(list)
    for result in sorted(results, key=lambda item: item["file_name"].casefold()):
        family = result["metadata"].get("document_type") or "UNCLASSIFIED"
        for index, item in enumerate(result["metadata"].get("obligation") or []):
            by_family[family].append((result["file_name"], index, item))
    families = sorted(by_family, key=lambda name: (-len(by_family[name]), name))
    quota = Counter()
    for slot in range(SAMPLE_SIZE):
        available = [name for name in families if quota[name] < len(by_family[name])]
        if not available:
            break
        quota[available[slot % len(available)]] += 1
    sample = []
    for family in families:
        items = by_family[family]
        count = quota[family]
        documents = sorted({name for name, _, _ in items}, key=str.casefold)
        chosen_documents = [
            documents[(2 * position + 1) * len(documents) // (2 * count)]
            for position in range(min(count, len(documents)))
        ]
        chosen = []
        for name in chosen_documents:
            document_items = [entry for entry in items if entry[0] == name]
            chosen.append(document_items[len(document_items) // 2])
        remaining = [entry for entry in items if entry not in chosen]
        for position in range(count - len(chosen)):
            chosen.append(remaining[(2 * position + 1) * len(remaining) // (2 * (count - len(chosen) + position))])
        sample.extend((family, *entry) for entry in chosen)
    return sample


def audit_obligation(family, file_name, index, item, source):
    checks, issues = {}, []
    page = item.get("page")
    if page is None and not file_name.lower().endswith(".docx"):
        return {"classification": "SOURCE_UNAVAILABLE", "reasons": "No source page recorded"}, {}
    raw, origin = source.fresh_page(file_name, page or 1)
    page_text = normalize(raw)
    clause = normalize(item.get("source_clause"))
    position = page_text.casefold().find(clause.casefold())
    if position >= 0:
        checks["source_located"] = "EXACT_TEXT_MATCH"
        clause_end = position + len(clause)
    else:
        compact_page = compact(page_text)
        if compact(clause) and compact(clause) in compact_page:
            checks["source_located"] = "MATCH_IGNORING_PUNCTUATION_AND_SPACING"
            prefix = re.escape(clause[:40])
            located = re.search(prefix, page_text, re.IGNORECASE)
            position = located.start() if located else -1
            clause_end = position + len(clause) if located else -1
        else:
            checks["source_located"] = "NOT_FOUND"
            checks["source_origin"] = origin
            return {
                "classification": "SOURCE_UNAVAILABLE",
                "reasons": f"Source clause not found on page {page} of {origin}",
            }, checks
    checks["source_origin"] = origin

    sentence_start = max(page_text.rfind(". ", 0, position), page_text.rfind("; ", 0, position))
    sentence_start = 0 if sentence_start < 0 else sentence_start + 2
    preceding = page_text[sentence_start:position]
    sentence_end = re.search(r"(?<!\be\.g)(?<!\bi\.e)[.;](?:\s|$)", page_text[clause_end:]) if clause_end >= 0 else None
    sentence = page_text[sentence_start:clause_end + (sentence_end.end() if sentence_end else 0)]

    party = item.get("responsible_party") or ""
    before_party = re.search(r"(\w+)\s*$", preceding)
    co_party = re.search(r"\b([A-Z][\w&-]+)\s*(?:,|\band)\s*$", preceding)
    if before_party and before_party.group(1).casefold() in {
        "by", "to", "from", "of", "with", "for", "than", "between", "against",
    }:
        checks["responsible_party"] = f"SUSPECT: preceded by '{before_party.group(1)}'"
        issues.append(("INCORRECT", f"Party '{party}' is the object of '{before_party.group(1)}', not the subject"))
    elif co_party and co_party.group(1).casefold() not in {"the", "and", "or"}:
        checks["responsible_party"] = f"INCOMPLETE: source subject also names '{co_party.group(1)}'"
        issues.append(("PARTIALLY_VERIFIED", f"Source subject is '{co_party.group(1)} and {party}'; only '{party}' recorded"))
    elif not clause.casefold().startswith(party.casefold()):
        checks["responsible_party"] = "NOT_AT_CLAUSE_START"
        issues.append(("INCORRECT", "Responsible party does not start the source clause"))
    else:
        checks["responsible_party"] = "SUBJECT_OF_CLAUSE"

    action = normalize(item.get("action"))
    action_core = action.split(" ")[0] if action else ""
    if NOT_A_DUTY.search(action):
        checks["genuine_obligation"] = "NO: right, deeming, or operative-effect wording"
        issues.append(("INCORRECT", "Clause grants a right or states legal effect, not a duty"))
    elif re.search(r"\b(?:for\s+example|e\.g\.|such\s+as|hypothetical)\b", preceding, re.I):
        checks["genuine_obligation"] = "NO: example or hypothetical context"
        issues.append(("INCORRECT", "Clause appears in an example or hypothetical context"))
    else:
        checks["genuine_obligation"] = f"OPERATIVE_DUTY_WORDING ({action_core})"

    if compact(action) not in compact(clause):
        checks["action_complete"] = "ACTION_DIFFERS_FROM_SOURCE"
        issues.append(("PARTIALLY_VERIFIED", "Action text is not contained in the source clause"))
    elif DANGLING.search(clause) or re.search(r"\b(?:[A-Z]\.){1,3}[A-Z]?$|\b(?:No|Inc|Ltd|Co|Sec)$", clause):
        checks["action_complete"] = "TRUNCATED"
        issues.append(("PARTIALLY_VERIFIED", "Clause ends mid-phrase or at an abbreviation"))
    elif len(clause) >= 700:
        checks["action_complete"] = "LENGTH_LIMIT_REACHED"
        issues.append(("PARTIALLY_VERIFIED", "Clause reached the extractor length limit"))
    elif MERGED_CLAUSE.search(action):
        checks["action_complete"] = "MULTIPLE_CLAUSES_MERGED"
        issues.append(("PARTIALLY_VERIFIED", "Action runs into another subject's clause or unrelated text"))
    else:
        checks["action_complete"] = "ENDS_AT_SENTENCE_BOUNDARY"

    recorded = item.get("reporting_timeline")
    # Only a timeline inside the clause, or one leading directly into its subject
    # ("Within 24 hours, Gilead shall ..."), belongs to this obligation.
    leading = re.search(
        r"\b(?:within|no\s+later\s+than)\s+[^,.;]{1,40},?\s*$", preceding, re.IGNORECASE
    )
    in_sentence = extract_timeline(clause)["reporting_timeline"] or (
        extract_timeline(leading.group())["reporting_timeline"] if leading else None
    )
    if recorded and recorded.casefold() not in clause.casefold():
        checks["timeline"] = f"MISMATCH: '{recorded}' not in clause"
        issues.append(("INCORRECT", "Recorded timeline is not present in the source clause"))
    elif recorded:
        recomputed = extract_timeline(clause)
        if (recomputed["timeline_value"], recomputed["timeline_unit"]) != (
            item.get("timeline_value"), item.get("timeline_unit")
        ):
            checks["timeline"] = "NORMALIZATION_DIFFERS"
            issues.append(("PARTIALLY_VERIFIED", "Timeline normalization differs from source"))
        else:
            checks["timeline"] = f"MATCHES_SOURCE: {recorded}"
    elif in_sentence:
        checks["timeline"] = f"MISSED: sentence contains '{in_sentence}'"
        issues.append(("PARTIALLY_VERIFIED", f"Timeline '{in_sentence}' in the sentence was not recorded"))
    else:
        checks["timeline"] = "NONE_IN_SOURCE_SENTENCE"

    artifacts = sorted({match.group().strip() for match in OCR_ARTIFACT.finditer(clause)})
    checks["ocr_artifacts"] = "; ".join(artifacts) if artifacts else "NONE_DETECTED"
    if artifacts:
        issues.append(("PARTIALLY_VERIFIED", f"OCR/formatting artifacts: {', '.join(artifacts)}"))

    interpretive = sorted({match.group().casefold() for match in INTERPRETIVE.finditer(sentence)})
    checks["interpretive_dependencies"] = "; ".join(interpretive) if interpretive else "NONE"

    if any(level == "INCORRECT" for level, _ in issues):
        classification = "INCORRECT"
    elif issues:
        classification = "PARTIALLY_VERIFIED"
    elif interpretive:
        classification = "MANUAL_REVIEW_REQUIRED"
        issues.append(("MANUAL_REVIEW_REQUIRED",
                       "Deterministic checks passed; meaning depends on conditions or cross-references: "
                       + ", ".join(interpretive)))
    else:
        classification = "VERIFIED"
        issues.append(("VERIFIED", "All deterministic source checks passed"))
    checks["source_sentence"] = sentence
    return {
        "classification": classification,
        "reasons": " | ".join(reason for _, reason in issues),
    }, checks


def run_obligation_audit(results, source):
    rows = []
    for family, file_name, index, item in select_obligation_sample(results):
        outcome, checks = audit_obligation(family, file_name, index, item, source)
        rows.append({
            "document": file_name,
            "document_family": family,
            "obligation_index": index,
            "page": item.get("page"),
            "responsible_party": item.get("responsible_party"),
            "action": short(item.get("action"), 600),
            "reporting_timeline": item.get("reporting_timeline") or "",
            "timeline_unit": item.get("timeline_unit") or "",
            "trigger_event": item.get("trigger_event") or "",
            "check_source_located": checks.get("source_located", ""),
            "check_responsible_party": checks.get("responsible_party", ""),
            "check_action_complete": checks.get("action_complete", ""),
            "check_timeline": checks.get("timeline", ""),
            "check_ocr_artifacts": checks.get("ocr_artifacts", ""),
            "check_genuine_obligation": checks.get("genuine_obligation", ""),
            "check_interpretive_dependencies": checks.get("interpretive_dependencies", ""),
            "classification": outcome["classification"],
            "validation_reasons": outcome["reasons"],
            "source_origin": checks.get("source_origin", ""),
            "source_evidence": short(checks.get("source_sentence") or item.get("source_clause"), 900),
            "verification_basis": "DETERMINISTIC_SOURCE_COMPARISON",
            "human_verified": "NO",
        })
    write_csv(OUTPUT / "obligation_quality_audit.csv", list(rows[0]) if rows else ["document"], rows)
    return rows


# ------------------------------------------------------------ missing fields

def applicability(config, family, field):
    rule = (config.get("families", {}).get(family) or {}).get(field, config.get("default", "APPLICABLE"))
    return rule, bool(config.get("approved"))


def obligation_definitions_diagnosis(pages, metadata):
    """Detect a definitions heading whose section never closes in the extractor."""
    heading = re.compile(r"(?im)^\s*(?:\d+\s+)?(?:GLOSSARY\s+OF\b.*|DEFINITIONS)\s*$")
    if not pages or not any(heading.search(page.get("text", "")) for page in pages):
        return None
    without_heading = [
        {"page": page.get("page"), "text": heading.sub("", page.get("text", ""))}
        for page in pages
    ]
    recovered = extract_obligations(without_heading, metadata.get("organization"))
    if not recovered:
        return None
    return (
        "Definitions heading found; extractor's definitions-section state never closes, "
        f"suppressing {len(recovered)} later operative clause(s) (first on page {recovered[0]['page']})"
    )


def run_missing_audit(results, source, config):
    rows = []
    for result in results:
        metadata = result["metadata"]
        family = metadata.get("document_type") or "UNCLASSIFIED"
        statuses = metadata.get("field_review_statuses") or {}
        pages = source.pages(result["file_name"])
        for label, key, candidate_key in FIELDS:
            if populated(metadata.get(key)):
                continue
            status = statuses.get(label, "NOT_FOUND")
            rule, approved = applicability(config, family, label)
            signal = None
            if status == "PENDING_APPROVED_MAPPING":
                classification, reason = "PENDING_APPROVED_MAPPING", "Candidate exists; no approved business mapping"
            elif status in {"REVIEW_REQUIRED", "INFERRED_REVIEW"}:
                classification, reason = "MANUAL_REVIEW_REQUIRED", (
                    metadata.get("effective_date_review_reason") if key == "effective_date" else ""
                ) or f"Existing status {status}"
            elif status == "NOT_APPLICABLE":
                classification, reason = "NOT_APPLICABLE", "Existing pipeline status NOT_APPLICABLE"
            elif key == "effective_date" and metadata.get("signature_date_review_pages"):
                classification, reason = "MANUAL_REVIEW_REQUIRED", (
                    "Signature date(s) unreadable on page(s) "
                    + ", ".join(str(page["page"]) for page in metadata["signature_date_review_pages"])
                )
            else:
                signal = find_signal(label, pages)
                diagnosis = obligation_definitions_diagnosis(pages, metadata) if key == "obligation" else None
                if diagnosis:
                    classification, reason = "POSSIBLE_EXTRACTION_FAILURE", diagnosis
                elif signal and label in {"Third Party Type", "Third Party Category",
                                          "Therapeutic Area", "Service Line Category"}:
                    classification, reason = "POSSIBLE_EXTRACTION_FAILURE", (
                        f"No candidate generated, but {signal['count']} keyword signal(s) found"
                    )
                elif signal:
                    classification, reason = "POSSIBLE_EXTRACTION_FAILURE", (
                        f"{signal['count']} keyword signal(s) found; not source-verified"
                    )
                elif rule == "NOT_APPLICABLE" and approved:
                    classification, reason = "NOT_APPLICABLE", "Approved applicability rule"
                else:
                    classification, reason = "NO_SUPPORTING_EVIDENCE_FOUND", (
                        "No keyword signal in extracted text; absence not human-verified"
                    )
            rows.append({
                "document": result["file_name"],
                "document_family": family,
                "metadata_field": label,
                "existing_status": status,
                "audit_classification": classification,
                "reason": reason,
                "applicability_rule": rule,
                "applicability_rule_approved": "YES" if approved else "NO (proposal)",
                "candidates": short(metadata.get(candidate_key) or "", 300) if populated(metadata.get(candidate_key)) else "",
                "signal_page": signal["page"] if signal else "",
                "signal_evidence": short(signal["snippet"], 300) if signal else "",
                "status_changed_by_audit": "NO",
            })
    write_csv(OUTPUT / "metadata_missing_by_family_audit.csv", list(rows[0]), rows)
    return rows


# ---------------------------------------------------- business mapping export

def run_mapping_export(results):
    mappings = load_json(ROOT / "config" / "business_metadata_mappings.json")
    rows = []
    for label, key, candidate_key in MAPPING_FIELDS:
        approved_values = set((mappings.get(key) or {}).values()) | set(mappings.get(key) or {})
        found = defaultdict(lambda: {"docs": [], "families": set(), "with_evidence": 0, "term_in_evidence": 0})
        for result in sorted(results, key=lambda item: item["file_name"].casefold()):
            metadata = result["metadata"]
            evidence = ((metadata.get("field_evidence") or {}).get(candidate_key) or {}).get("item_evidence") or {}
            for value in metadata.get(candidate_key) or []:
                record = found[value]
                record["docs"].append(result["file_name"])
                record["families"].add(metadata.get("document_type") or "UNCLASSIFIED")
                item = evidence.get(value) or {}
                if item.get("snippet"):
                    record["with_evidence"] += 1
                    terms = [term for term in re.split(r"[\s/]+", value) if len(term) > 3]
                    origin = item.get("evidence_origin")
                    sources = item.get("source_products") or []
                    if origin == "product_mapping":
                        record["term_in_evidence"] += any(
                            compact(product) in compact(item["snippet"]) for product in sources
                        )
                    else:
                        record["term_in_evidence"] += any(
                            compact(term)[:5] in compact(item["snippet"]) for term in terms
                        )
                status_key = candidate_key.replace("_candidates", "_mapping_status")
                record.setdefault("statuses", Counter())[metadata.get(status_key) or ""] += 1
        for value, record in sorted(found.items(), key=lambda item: (-len(item[1]["docs"]), item[0])):
            count = len(record["docs"])
            rows.append({
                "metadata_field": label,
                "candidate_value": value,
                "document_count": count,
                "document_families": "; ".join(sorted(record["families"])),
                "example_source_document": record["docs"][0],
                "evidence_availability": f"{record['with_evidence']}/{count} documents with snippet",
                "candidate_term_in_evidence": f"{record['term_in_evidence']}/{count}",
                "current_pipeline_statuses": "; ".join(
                    f"{status}={n}" for status, n in sorted(record["statuses"].items())
                ),
                "approval_status": "APPROVED" if value in approved_values else "NOT_APPROVED",
            })
    write_csv(OUTPUT / "business_mapping_candidates.csv", list(rows[0]), rows)
    return rows


# --------------------------------------------------------- effective dates

def run_effective_date_audit(results, source):
    rows = []
    for result in sorted(results, key=lambda item: item["file_name"].casefold()):
        metadata = result["metadata"]
        status = (metadata.get("field_review_statuses") or {}).get("Effective Date", "NOT_FOUND")
        if status not in {"NOT_FOUND", "REVIEW_REQUIRED"}:
            continue
        pages = source.pages(result["file_name"])
        reasons, relevant_pages, evidence = [], [], []
        review_pages = metadata.get("signature_date_review_pages") or []
        signature_candidates = metadata.get("signature_date_candidates") or []
        partial = [
            value for value in metadata.get("effective_date_candidates") or []
            if not any(c.get("value") == value for c in signature_candidates)
        ]
        if review_pages:
            reasons.append("UNREADABLE_SIGNATURE_DATE")
            relevant_pages += [page["page"] for page in review_pages]
            evidence.append(f"{sum(p['date_labels'] for p in review_pages)} signature date label(s) without readable dates")
        if signature_candidates:
            parsed = {d for c in signature_candidates for d in (c.get("normalized_candidates") or [])}
            if len(parsed) > 1:
                reasons.append("CONFLICTING_DATES")
            relevant_pages += [c["page"] for c in signature_candidates]
            evidence += [f"Signature date candidate '{c['original_text']}' -> {c.get('normalized_candidates')} "
                         f"(page {c['page']}): {short(c.get('snippet'), 200)}" for c in signature_candidates]
            labels = sum(len(re.findall(r"\bDat[ec]\b", normalize(p["text"]))) for p in pages
                         if p.get("page") in {c["page"] for c in signature_candidates})
            if labels > len(signature_candidates):
                reasons.append("INCOMPLETE_DATE")
                evidence.append(f"{len(signature_candidates)} readable signature date(s) for {labels} date label(s)")
        if partial:
            reasons.append("INCOMPLETE_DATE")
            evidence.append(f"Partial effective-date candidate(s): {partial}")
        labelled = []
        for page in pages:
            text = normalize(page.get("text"))
            for match in re.finditer(r"\bEffective\s+Date\b(?:\s+of\s+Agreement)?\s*:?\s*([^.;\n]{0,40})", text, re.I):
                labelled.append((page.get("page"), match.group(1), text[max(0, match.start() - 60):match.end() + 40]))
        defines_signature = any(re.search(
            r"\b(?:effective|dated)\b[^.]{0,80}\b(?:last|latest)\s+(?:date\s+of\s+)?signature|"
            r"\beffective\s+upon\s+(?:the\s+)?(?:last\s+)?(?:date\s+of\s+)?signature",
            normalize(page.get("text")), re.I) for page in pages)
        if defines_signature:
            evidence.append("Document ties its effective date to signature dates")
        failed_dates = []
        for page_number, following, snippet in labelled:
            token = re.match(r"\s*(?:Final\s+)?(\d[\w ./,-]{4,20}\d\w?)", following)
            if token and not re.search(DATE_TEXT, token.group(1)):
                failed_dates.append((page_number, token.group(1), snippet))
            elif token and re.search(r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}", token.group(1)) and (
                normalize_signature_date_candidates(token.group(1).strip()) is None
            ):
                failed_dates.append((page_number, token.group(1), snippet))
        if failed_dates:
            reasons.append("DATE_VALIDATION_FAILURE")
            relevant_pages += [page for page, _, _ in failed_dates]
            evidence += [f"Unparsed date text '{value}' (page {page}): {short(snippet, 200)}"
                         for page, value, snippet in failed_dates]
        full_dates = {
            normalize(match.group()).casefold()
            for _, following, _ in labelled
            for match in [re.search(DATE_TEXT, following)] if match
        }
        if len(full_dates) > 1:
            reasons.append("CONFLICTING_DATES")
            evidence.append(f"Different dates follow 'Effective Date' labels: {sorted(full_dates)}")
        if not labelled and not defines_signature:
            reasons.append("MISSING_EXPLICIT_EFFECTIVE_DATE")
            evidence.append("No 'Effective Date' label or signature-based definition in extracted text")
        if not reasons:
            reasons.append("NO_RELIABLE_SOURCE_EVIDENCE")
            relevant_pages += [page for page, _, _ in labelled[:3]]
            evidence += [f"'Effective Date' reference (page {page}): {short(snippet, 200)}"
                         for page, _, snippet in labelled[:2]]
        field_evidence = (metadata.get("field_evidence") or {}).get("effective_date") or {}
        if field_evidence.get("snippet"):
            relevant_pages.append(field_evidence.get("page"))
            evidence.append(f"Pipeline evidence (page {field_evidence.get('page')}): {short(field_evidence['snippet'], 250)}")
        rows.append({
            "document": result["file_name"],
            "document_family": metadata.get("document_type"),
            "effective_date_status": status,
            "primary_review_reason": reasons[0],
            "all_review_reasons": "; ".join(dict.fromkeys(reasons)),
            "pipeline_review_reason": metadata.get("effective_date_review_reason") or "",
            "relevant_pages": "; ".join(str(p) for p in dict.fromkeys(relevant_pages) if p is not None),
            "available_evidence": " | ".join(evidence),
            "status_changed_by_audit": "NO",
        })
    write_csv(OUTPUT / "effective_date_review.csv", list(rows[0]), rows)
    return rows


# --------------------------------------------------------------- regression

def malformed_date_candidate(value):
    match = re.fullmatch(r"\s*\d{1,2}\s+([A-Za-z]+)\s*", value or "")
    if not match:
        return False
    word = match.group(1).casefold()
    return len(word) < 3 or not any(month.startswith(word) for month in MONTHS)


def run_regression_audit():
    path = OUTPUT / "metadata_regression_report.csv"
    with path.open(encoding="utf-8-sig", newline="") as handle:
        source_rows = list(csv.DictReader(handle))
    rows = []
    for row in source_rows:
        change = row["change_type"]
        protected = row["metadata_field"] in PROTECTED
        if change in {"CONFIRMED_VALUE_LOST", "CONFIRMED_VALUE_CHANGED",
                      "UNCONFIRMED_VALUE_LOST", "UNCONFIRMED_VALUE_CHANGED"}:
            category = "CONFIRMED_VALUE_CHANGE" if change.startswith("CONFIRMED") else "VALUE_CHANGE_UNCONFIRMED_BASELINE"
            harm = "HIGH" if protected else "MEDIUM"
            reason = "Previously populated value changed or disappeared"
        elif change == "CANDIDATES_CHANGED":
            category = "CANDIDATE_ONLY_CHANGE"
            new = json.loads(row["new_candidates"]) if row["new_candidates"].startswith("[") else []
            bad = [value for value in new if isinstance(value, str) and malformed_date_candidate(value)]
            if bad and row["metadata_field"] == "Effective Date":
                harm, reason = "MEDIUM", f"New candidate is malformed: {bad}"
            else:
                harm, reason = "NONE", "Candidate list changed; official value unchanged"
        elif change == "STATUS_CHANGED":
            category = "STATUS_ONLY_CHANGE"
            if row["previous_status"] == "EXTRACTED":
                harm, reason = "HIGH", "Status downgraded from EXTRACTED"
            else:
                harm, reason = "NONE", f"{row['previous_status']} -> {row['new_status']} (no confirmed value affected)"
        elif change == "VALUE_ADDED":
            category = "NEWLY_ADDED_VALUE"
            if row["new_status"] == "EXTRACTED":
                harm, reason = "LOW", "New extracted value; needs source spot-check"
            else:
                harm, reason = "MEDIUM" if protected else "LOW", (
                    f"Official field populated while status is {row['new_status']}; "
                    "consumers must not treat it as confirmed"
                )
        else:
            category, harm, reason = change, "MEDIUM", "Document-level change"
        rows.append({
            "document": row["file_name"],
            "metadata_field": row["metadata_field"],
            "protected_field": "YES" if protected else "NO",
            "change_type": change,
            "audit_category": category,
            "potential_harm": harm,
            "assessment": reason,
            "previous_value": short(row["previous_value"], 200),
            "new_value": short(row["new_value"], 200),
            "previous_status": row["previous_status"],
            "new_status": row["new_status"],
            "previous_candidates": short(row["previous_candidates"], 200),
            "new_candidates": short(row["new_candidates"], 200),
        })
    write_csv(OUTPUT / "metadata_quality_regression_audit.csv", list(rows[0]), rows)
    return rows


# ------------------------------------------------------------------- report

def main():
    results = load_json(OUTPUT / "extraction_results.json")
    config = load_json(ROOT / "config" / "metadata_applicability.json")
    source = SourceText()
    processed = [result for result in results if result.get("status") == "PROCESSED"]
    print(f"Documents audited: {len(results)} (processed: {len(processed)})")
    print(f"Applicability matrix approved: {config.get('approved')}")

    obligations = run_obligation_audit(processed, source)
    print("\n1. OBLIGATION SAMPLE (deterministic checks; human_verified = NO)")
    for row in obligations:
        print(f"  {row['classification']:<23} {row['document_family']:<20} p{row['page']} "
              f"{row['document'][:38]:<38} | {row['responsible_party']} | {row['validation_reasons'][:150]}")
    print("  Totals:", dict(Counter(row["classification"] for row in obligations)))

    missing = run_missing_audit(processed, source, config)
    print("\n2. MISSING FIELDS BY FAMILY (official value empty)")
    families = Counter(r["metadata"].get("document_type") for r in processed)
    for family in sorted(families):
        counts = Counter(row["audit_classification"] for row in missing if row["document_family"] == family)
        print(f"  {family} ({families[family]} docs): {dict(sorted(counts.items()))}")
    print("  All:", dict(sorted(Counter(row["audit_classification"] for row in missing).items())))
    possible = Counter(row["metadata_field"] for row in missing
                       if row["audit_classification"] == "POSSIBLE_EXTRACTION_FAILURE")
    print("  POSSIBLE_EXTRACTION_FAILURE by field:", dict(possible.most_common()))

    mapping = run_mapping_export(processed)
    print("\n3. BUSINESS MAPPING CANDIDATES (none approved)")
    for row in mapping:
        print(f"  {row['metadata_field']:<22} {row['candidate_value']:<34} docs={row['document_count']:<3} "
              f"evidence={row['evidence_availability']:<28} term_in_evidence={row['candidate_term_in_evidence']:<6} "
              f"{row['approval_status']}")

    dates = run_effective_date_audit(processed, source)
    print("\n4. UNRESOLVED EFFECTIVE DATES")
    for row in dates:
        print(f"  {row['effective_date_status']:<16} {row['document'][:45]:<45} "
              f"{row['all_review_reasons']:<45} pages={row['relevant_pages']}")

    regression = run_regression_audit()
    print("\n5. REGRESSION AUDIT")
    print("  Categories:", dict(Counter(row["audit_category"] for row in regression)))
    print("  Harm:", dict(Counter(row["potential_harm"] for row in regression)))
    for row in regression:
        if row["potential_harm"] in {"HIGH", "MEDIUM"}:
            print(f"  {row['potential_harm']}: {row['document'][:40]} / {row['metadata_field']}: {row['assessment']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
