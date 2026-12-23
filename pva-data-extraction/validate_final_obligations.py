"""Validate obligation changes between a bulk baseline snapshot and current results.

Read-only: compares output/snapshots/<baseline>/extraction_results.json with
output/extraction_results.json, checks each current obligation against its
source page, and writes:
  output/final_obligation_regression_report.csv
  output/final_obligation_quality_summary.csv
It never runs or modifies extraction. Results are deterministic checks, not
human review.
"""

import argparse
import csv
import difflib
import json
import re
import sys
from collections import Counter
from pathlib import Path

from pypdf import PdfReader

from config.settings import OUTPUT_FOLDER
from src.extraction.metadata_extractor import get_document_text
from src.extraction.obligation_extractor import extract_timeline


ROOT = Path(__file__).resolve().parent
OUTPUT = OUTPUT_FOLDER
DEFAULT_BASELINE = OUTPUT / "snapshots" / "bulk_before_20261221_213425" / "extraction_results.json"
LEGACY_KEYS = (
    "responsible_party", "action", "reporting_timeline", "timeline_value",
    "timeline_unit", "trigger_event", "reporting_table_reference",
    "source_clause", "page", "extraction_status",
)
DUTY = re.compile(
    r"\b(?:shall|must|agrees?\s+to|(?:is|are)\s+required\s+to|"
    r"(?:is|are|will\s+be)\s+responsible\s+for|will\s+\w+)\b",
    re.IGNORECASE,
)
CONDITIONAL = re.compile(r"\b(?:if|unless|where|should|in\s+the\s+event|subject\s+to|provided\s+that)\b", re.I)
DANGLING = re.compile(
    r"\b(?:and|or|the|to|of|by|with|a|an|in|for|as|such|any|its|their|that|this|"
    r"than|including|between)$",
    re.IGNORECASE,
)
ENTITY_OCR = re.compile(r"\b(?:[l1]nc|L[1I]mited|Lirnited|Gi[1I]ead|Gilcad|Ltcl)\b")
ODD_SYMBOL = re.compile(r"[\ufffd\uf0b7\uf0a7\u2022\u25aa|\u00a6~^]")


def normalization_corruption(item):
    """Describe changes normalization made that it is not allowed to make.

    Legitimate normalization only deletes whole header/footer lines, "Page N of M",
    section-number runs, and spaces before punctuation. Replaced or inserted
    tokens are corruption; a single deleted token is reported for review.
    """
    source = re.sub(r"\s+([,;:.])", r"\1", normalize(item.get("source_clause"))).split()
    created, single_deletions = [], []
    for field in ("normalized_clause",):
        target = normalize(item.get(field)).split()
        matcher = difflib.SequenceMatcher(None, source, target, autojunk=False)
        for op, i1, i2, j1, j2 in matcher.get_opcodes():
            if op in {"replace", "insert"}:
                created.append(" ".join(target[j1:j2]) or "(deleted)")
            elif op == "delete" and i2 - i1 == 1:
                if i1 > 0 and re.fullmatch(r"(?:Sections?|Tables?|Appendix|Annex|Clause|Schedule)", source[i1 - 1], re.I):
                    created.append(f"cross-reference number '{source[i1]}' deleted after '{source[i1 - 1]}'")
                else:
                    single_deletions.append(source[i1])
    action = normalize(item.get("action")).split()
    if action and " ".join(action) not in " ".join(normalize(item.get("normalized_clause")).split()):
        created.append("action differs from normalized_clause")
    return created, single_deletions


def compact(value):
    return re.sub(r"[^a-z0-9]+", "", (value or "").casefold())


def normalize(value):
    return re.sub(r"\s+", " ", value or "").strip()


def load(path):
    with path.open(encoding="utf-8") as handle:
        return {item["file_name"]: item for item in json.load(handle)}


class Source:
    """Page text: fresh embedded text from the original PDF/DOCX, else the
    pipeline's cached Windows OCR text for image-only pages."""

    def __init__(self):
        self.cache = {}

    def page(self, file_name, page):
        key = (file_name, page)
        if key in self.cache:
            return self.cache[key]
        path = ROOT / "documents" / file_name
        text, origin = "", "UNAVAILABLE"
        try:
            if path.suffix.lower() == ".docx":
                text, origin = get_document_text(str(path)), "original DOCX"
            else:
                embedded = PdfReader(str(path)).pages[page - 1].extract_text() or ""
                if embedded.strip():
                    text, origin = embedded, "original PDF embedded text"
                else:
                    cache = OUTPUT / "text_cache" / f"{path.stem}.pages.json"
                    with cache.open(encoding="utf-8") as handle:
                        pages = {item["page"]: item["text"] for item in json.load(handle)}
                    text, origin = pages.get(page, ""), "pipeline Windows OCR text (image-only page)"
        except Exception as exc:
            origin = f"UNAVAILABLE: {type(exc).__name__}: {exc}"
        self.cache[key] = (normalize(text), origin)
        return self.cache[key]


def source_check(item, file_name, source):
    """Return (status, reasons, evidence, origin) for one current obligation."""
    text, origin = source.page(file_name, item.get("page") or 1)
    clause = normalize(item.get("source_clause"))
    reasons = []
    position = text.casefold().find(clause.casefold())
    if position < 0:
        compact_text, compact_clause = compact(text), compact(clause)
        if compact_clause and compact_clause in compact_text:
            position = -2
        else:
            return "SOURCE_NOT_FOUND", ["Source clause not found on the recorded page"], "", origin
    if position >= 0:
        preceding = text[max(0, position - 160):position]
        end = position + len(clause)
        following = text[end:end + 80]
        evidence = text[max(0, position - 120):end + 60]
    else:
        preceding, following, evidence = "", "", clause
    party = item.get("responsible_party") or ""
    if not clause.casefold().startswith(party.casefold()):
        reasons.append("Responsible party does not start the source clause")
    co_party = re.search(r"\b([A-Z][\w&-]+)\s+(?:and|&)\s*$", preceding)
    if co_party and co_party.group(1).casefold() not in {"the", "and", "or", "if", "when", "where"}:
        reasons.append(f"Possible omitted co-party '{co_party.group(1)}' before the subject")
    before = re.search(r"(\w+)\s*$", preceding)
    if before and before.group(1).casefold() in {"by", "to", "from", "of", "with", "for", "than"}:
        reasons.append(f"Party follows '{before.group(1)}' and may not be the actor")
    if compact(item.get("action")) not in compact(item.get("normalized_clause") or clause):
        reasons.append("Action text not contained in the clause")
    recorded = item.get("reporting_timeline")
    if recorded and recorded.casefold() not in clause.casefold() and recorded.casefold() not in preceding.casefold():
        reasons.append(f"Recorded timeline '{recorded}' not in source sentence")
    elif not recorded and extract_timeline(clause)["reporting_timeline"]:
        reasons.append("Timeline present in clause but not recorded")
    # OCR truncation and artifact checks (flag only; text is never rewritten).
    if DANGLING.search(clause) or re.search(r"\b(?:[A-Z]\.){1,3}[A-Z]?$|\b(?:No|Inc|Ltd|Co|Sec)$", clause):
        reasons.append("OCR_TRUNCATION: clause ends mid-phrase")
    elif position >= 0 and not following.strip():
        reasons.append("OCR_TRUNCATION: clause ends at page end without punctuation")
    if "PAGE_HEADER_OR_NUMBER_REMOVED" in (item.get("ocr_flags") or []):
        reasons.append("OCR: page header/number inside clause (removed only in normalized_clause)")
    if ODD_SYMBOL.search(clause):
        reasons.append("OCR: unrecognized symbol in clause")
    if re.search(r"\b(\w{3,})\s+\1\b", clause, re.I):
        reasons.append("OCR: repeated word")
    if ENTITY_OCR.search(clause):
        reasons.append("OCR: possibly broken legal entity name")
    for flag in item.get("ocr_flags") or []:
        if flag in {"POSSIBLE_BROKEN_WORD", "DIGIT_INSIDE_WORD", "UNREADABLE_CHARACTER", "IRREGULAR_PUNCTUATION"}:
            reasons.append(f"OCR: {flag}")
    if item.get("timeline_resolution") == "TABLE_REFERENCE_REVIEW_REQUIRED":
        reasons.append(f"Unresolved table reference: {item.get('reporting_table_reference')}")
    elif not recorded and re.search(r"\b(?:following\s+schedule|as\s+follows|set\s+out\s+below)\s*$", clause, re.I):
        reasons.append("Unresolved table reference: timeline is in a following schedule/list")
    action_text = normalize(item.get("action"))
    if re.match(r"(?:shall|will)\s+have\s+(?!to\b)", action_text, re.I):
        reasons.append("NOT_A_DUTY?: 'shall have ...' states authority or possession, not an action")
    if re.match(r"agrees?\s+to\s+enter\s+into\s+this\b|agrees?\s+as\s+follows\b", action_text, re.I):
        reasons.append("NOT_A_DUTY?: recital/background wording")
    if CONDITIONAL.search(preceding[-80:] + " " + clause):
        reasons.append("Conditional or contextual wording; meaning needs review")
    created, single_deletions = normalization_corruption(item)
    if created:
        reasons.append(
            "REGRESSION: normalized_clause/action changed source wording: "
            + " | ".join(created[:6])
        )
    if single_deletions:
        reasons.append("Normalization deleted single token(s): " + " ".join(single_deletions[:8]))
    reasons = list(dict.fromkeys(reasons))
    if created:
        return "NORMALIZATION_CORRUPTED", reasons, evidence, origin
    blocking = [r for r in reasons if not r.startswith(("Unresolved table", "Conditional", "OCR: page header"))]
    status = "SOURCE_SUPPORTED_REVIEW_REQUIRED" if blocking else "SOURCE_SUPPORTED"
    return status, reasons, evidence, origin


def legacy_view(item):
    return {key: item.get(key) for key in LEGACY_KEYS}


def classify_pair(old, new):
    if legacy_view(old) == legacy_view(new):
        return "SCHEMA_ONLY_CHANGE", "Only new fields were added; all original fields identical"
    labels = []
    if normalize(old["source_clause"]).casefold() != normalize(new["source_clause"]).casefold():
        labels.append("FORMATTING_ONLY_CHANGE")
    if old.get("responsible_party") != new.get("responsible_party"):
        labels.append("RESPONSIBLE_PARTY_CORRECTED")
    if compact(old.get("action")) != compact(new.get("action")):
        labels.append("ACTION_CHANGED")
    if (old.get("reporting_timeline"), old.get("timeline_value"), old.get("timeline_unit")) != (
        new.get("reporting_timeline"), new.get("timeline_value"), new.get("timeline_unit")
    ) or old.get("reporting_table_reference") != new.get("reporting_table_reference"):
        labels.append("TIMELINE_CHANGED")
    if not labels:
        labels.append("FORMATTING_ONLY_CHANGE")
    meaningful = [label for label in labels if label != "FORMATTING_ONLY_CHANGE"]
    return (meaningful[0] if meaningful else labels[0]), "; ".join(labels)


def compare_document(name, old_items, new_items, source):
    rows = []
    old_left = list(enumerate(old_items))
    new_left = list(enumerate(new_items))

    def take(collection, index):
        for position, (item_index, _) in enumerate(collection):
            if item_index == index:
                return collection.pop(position)[1]
        return None

    # 1. Exact page + clause (safe normalization only).
    for old_index, old in list(old_left):
        match = next((
            (index, item) for index, item in new_left
            if item.get("page") == old.get("page")
            and compact(item["source_clause"]) == compact(old["source_clause"])
        ), None)
        if match:
            take(old_left, old_index)
            take(new_left, match[0])
            classification, detail = classify_pair(old, match[1])
            rows.append((classification, detail, old, [match[1]], None))

    # 2. One old record now split into several, or extended at its start
    #    (added co-party) or end.
    for old_index, old in list(old_left):
        old_key = compact(old["source_clause"])
        pieces = [
            (index, item) for index, item in new_left
            if item.get("page") == old.get("page") and compact(item["source_clause"])
            and compact(item["source_clause"]) in old_key
        ]
        extended = [
            (index, item) for index, item in new_left
            if item.get("page") == old.get("page") and old_key and old_key in compact(item["source_clause"])
        ]
        if extended:
            index, item = extended[0]
            take(old_left, old_index)
            take(new_left, index)
            if compact(item["source_clause"]).endswith(old_key) and item["responsible_party"] != old["responsible_party"]:
                rows.append(("RESPONSIBLE_PARTY_CORRECTED", "Clause now starts at the full subject", old, [item], None))
            else:
                rows.append(("CLAUSE_MERGED", "Current clause contains the previous clause plus more text", old, [item], None))
            continue
        if pieces:
            take(old_left, old_index)
            for index, _ in pieces:
                take(new_left, index)
            covered = old_key
            for _, item in pieces:
                covered = covered.replace(compact(item["source_clause"]), " ", 1)
            remainder = normalize(old["source_clause"])
            for _, item in pieces:
                remainder = remainder.replace(normalize(item["source_clause"]), " | ")
            rows.append(("CLAUSE_SPLIT", f"Previous clause split into {len(pieces)} record(s)",
                         old, [item for _, item in pieces], remainder))

    # 3. Possible matches by similarity (identification only).
    for old_index, old in list(old_left):
        candidates = [
            (difflib.SequenceMatcher(None, compact(old["source_clause"]), compact(item["source_clause"])).ratio(), index, item)
            for index, item in new_left if item.get("page") == old.get("page")
        ]
        best = max(candidates, default=None, key=lambda entry: entry[0])
        if best and best[0] >= 0.85:
            take(old_left, old_index)
            take(new_left, best[1])
            rows.append(("UNRESOLVED_DIFFERENCE", f"Possible match (similarity {best[0]:.2f}); not proven equivalent",
                         old, [best[2]], None))

    for _, old in old_left:
        rows.append(("OBLIGATION_REMOVED", "", old, [], None))
    for _, item in new_left:
        rows.append(("OBLIGATION_ADDED", "", None, [item], None))
    return rows


def assess(classification, old, new_items, remainder, name, source):
    """Return (validation status, review reason, evidence, page)."""
    page = (new_items[0] if new_items else old).get("page")
    if not new_items:
        text, origin = source.page(name, old.get("page") or 1)
        action = old.get("action") or ""
        if re.match(r"(?:shall|will)\s+(?:have\s+the\s+right|be\s+entitled)", action, re.I):
            return ("REMOVAL_SUPPORTED",
                    "Source wording grants a right ('shall have the right'/'be entitled'); not a duty",
                    normalize(old["source_clause"]), page)
        if re.match(r"agrees?\s+to\s+enter\s+into\s+(?:this|the)\b|agrees?\s+as\s+follows\b", action, re.I):
            return ("REMOVAL_SUPPORTED",
                    "Introductory recital ('agree to enter into this ...'); no specific duty",
                    normalize(old["source_clause"]), page)
        return ("REVIEW_REQUIRED", "Removed record with no replacement; check source", normalize(old["source_clause"]), page)
    results = [source_check(item, name, source) for item in new_items]
    statuses = [status for status, *_ in results]
    reasons = [reason for _, item_reasons, *_ in results for reason in item_reasons]
    evidence = " || ".join(result[2] for result in results)
    if classification == "CLAUSE_SPLIT" and remainder:
        leftovers = [
            normalize(part) for part in remainder.split("|")
            if DUTY.search(part) and len(compact(part)) > 15
        ]
        for part in leftovers:
            reasons.append(f"Text dropped by split contains duty wording without a recognized party: '{part[:160]}'")
    if classification == "RESPONSIBLE_PARTY_CORRECTED":
        for item in new_items:
            clause = normalize(item["source_clause"])
            for party in item.get("responsible_parties") or [item["responsible_party"]]:
                if party.casefold() not in clause[:len(item["responsible_party"]) + 5].casefold():
                    reasons.append(f"Party '{party}' not in the clause subject")
    if "SOURCE_NOT_FOUND" in statuses:
        status = "SOURCE_NOT_FOUND"
    elif "NORMALIZATION_CORRUPTED" in statuses:
        status = "REGRESSION_NORMALIZATION_CORRUPTED"
    elif any(reason.startswith(("Text dropped", "Party '")) for reason in reasons) or (
        "SOURCE_SUPPORTED_REVIEW_REQUIRED" in statuses
    ):
        status = "SOURCE_SUPPORTED_REVIEW_REQUIRED"
    elif classification == "UNRESOLVED_DIFFERENCE":
        status = "REVIEW_REQUIRED"
    else:
        status = "SOURCE_SUPPORTED"
    return status, "; ".join(dict.fromkeys(reasons)), evidence, page


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    args = parser.parse_args()
    if not args.baseline.is_file():
        print(f"BASELINE UNAVAILABLE: {args.baseline}; regression comparison not performed")
        return 1
    baseline, current = load(args.baseline), load(OUTPUT / "extraction_results.json")
    source = Source()
    rows, per_doc = [], []
    for name in sorted(set(baseline) | set(current), key=str.casefold):
        old_items = ((baseline.get(name) or {}).get("metadata") or {}).get("obligation") or []
        new_items = ((current.get(name) or {}).get("metadata") or {}).get("obligation") or []
        doc_rows = compare_document(name, old_items, new_items, source)
        per_doc.append((name, len(old_items), len(new_items), Counter(r[0] for r in doc_rows)))
        for classification, detail, old, new, remainder in doc_rows:
            status, reason, evidence, page = assess(classification, old, new, remainder, name, source)
            rows.append({
                "document": name,
                "document_family": ((current.get(name) or baseline.get(name))["metadata"]).get("document_type"),
                "change_classification": classification,
                "change_detail": detail,
                "source_page": page,
                "previous_party": (old or {}).get("responsible_party", ""),
                "current_party": " || ".join(item["responsible_party"] for item in new),
                "previous_obligation": normalize((old or {}).get("source_clause", "")),
                "current_obligation": " || ".join(normalize(item["source_clause"]) for item in new),
                "previous_timeline": (old or {}).get("reporting_timeline") or "",
                "current_timeline": " || ".join(item.get("reporting_timeline") or "" for item in new),
                "source_evidence": evidence[:1200],
                "source_origin": "; ".join(dict.fromkeys(source.page(name, item.get("page") or 1)[1] for item in new))
                if new else "",
                "validation_status": status,
                "review_reason": reason,
                "human_verified": "NO",
            })
    columns = list(rows[0])
    with (OUTPUT / "final_obligation_regression_report.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)

    classifications = Counter(row["change_classification"] for row in rows)
    current_items = [
        (name, item) for name, result in current.items()
        for item in (result.get("metadata") or {}).get("obligation") or []
    ]
    checks = [source_check(item, name, source) for name, item in current_items]
    status_counts = Counter(status for status, *_ in checks)
    issue_counts = Counter(
        "REGRESSION: normalization changed source wording" if reason.startswith("REGRESSION")
        else "Normalization deleted single token(s)" if reason.startswith("Normalization deleted")
        else reason.split(":")[0] + ": " + reason.split(":")[1].split("'")[0].strip()
        if reason.startswith(("NOT_A_DUTY", "OCR_TRUNCATION")) else
        reason.split(":")[0] if reason.startswith(("OCR", "Unresolved table"))
        else reason.split("'")[0].strip()
        for _, reasons, *_ in checks for reason in reasons
    )
    added = [row for row in rows if row["change_classification"] == "OBLIGATION_ADDED"]
    removed = [row for row in rows if row["change_classification"] == "OBLIGATION_REMOVED"]
    summary = [
        ("Total documents", len(current)),
        ("Documents with obligation candidates (baseline)", sum(1 for _, b, _, _ in per_doc if b)),
        ("Documents with obligation candidates (current)", sum(1 for _, _, a, _ in per_doc if a)),
        ("Total obligation candidates (baseline)", sum(b for _, b, _, _ in per_doc)),
        ("Total obligation candidates (current)", len(current_items)),
        ("Source-supported candidates (deterministic, no open issues)", status_counts["SOURCE_SUPPORTED"]),
        ("Source-supported candidates with review issues", status_counts["SOURCE_SUPPORTED_REVIEW_REQUIRED"]),
        ("Source clause not found", status_counts["SOURCE_NOT_FOUND"]),
        ("Candidates with corrupted normalized_clause/action (regression)", status_counts["NORMALIZATION_CORRUPTED"]),
        ("Documents with corrupted normalized_clause/action", len({
            name for (name, _), (status, *_) in zip(current_items, checks) if status == "NORMALIZATION_CORRUPTED"
        })),
        ("Candidates requiring review (pipeline extraction_status)",
         sum(1 for _, item in current_items if item.get("extraction_status") == "REVIEW_REQUIRED")),
        ("Schema-only changes", classifications["SCHEMA_ONLY_CHANGE"]),
        ("Formatting-only changes", classifications["FORMATTING_ONLY_CHANGE"]),
        ("Responsible-party corrections", classifications["RESPONSIBLE_PARTY_CORRECTED"]),
        ("Clause splits", classifications["CLAUSE_SPLIT"]),
        ("Clause merges", classifications["CLAUSE_MERGED"]),
        ("Action changes", classifications["ACTION_CHANGED"]),
        ("Timeline changes", classifications["TIMELINE_CHANGED"]),
        ("Genuine additions (source-supported, no open issues)",
         sum(1 for row in added if row["validation_status"] == "SOURCE_SUPPORTED")),
        ("Additions with corrupted normalized text",
         sum(1 for row in added if row["validation_status"] == "REGRESSION_NORMALIZATION_CORRUPTED")),
        ("Additions with review issues", sum(1 for row in added if row["validation_status"] not in {
            "SOURCE_SUPPORTED", "REGRESSION_NORMALIZATION_CORRUPTED"})),
        ("Genuine removals (removal supported by source wording)",
         sum(1 for row in removed if row["validation_status"] == "REMOVAL_SUPPORTED")),
        ("Removals requiring review", sum(1 for row in removed if row["validation_status"] != "REMOVAL_SUPPORTED")),
        ("Unresolved differences", classifications["UNRESOLVED_DIFFERENCE"]),
        ("Human-verified records", 0),
    ]
    with (OUTPUT / "final_obligation_quality_summary.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Metric", "Value"])
        writer.writerows(summary)

    print(f"Baseline: {args.baseline}")
    for metric, value in summary:
        print(f"  {metric}: {value}")
    print("\nChange classifications:", dict(classifications))
    print("Validation statuses:", dict(Counter((row["change_classification"], row["validation_status"]) for row in rows
                                            if row["change_classification"] != "SCHEMA_ONLY_CHANGE")))
    print("\nIssues across current candidates:")
    for issue, count in issue_counts.most_common():
        print(f"  {count:>4}  {issue}")
    print("\nNon-schema changes:")
    for row in rows:
        if row["change_classification"] not in {"SCHEMA_ONLY_CHANGE", "OBLIGATION_ADDED"}:
            print(f"  {row['change_classification']:<28} {row['validation_status']:<33} {row['document'][:32]} p{row['source_page']}")
            print(f"      prev: {row['previous_obligation'][:150]}")
            print(f"      curr: {row['current_obligation'][:150]}")
            if row["review_reason"]:
                print(f"      review: {row['review_reason'][:300]}")
    print("\nAdditions by document and status:")
    for (name, status), count in sorted(Counter((row["document"], row["validation_status"]) for row in added).items()):
        print(f"  {count:>3}  {status:<33} {name[:50]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
