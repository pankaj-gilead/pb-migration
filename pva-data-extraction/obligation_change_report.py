"""Compare obligation records between a baseline and the current bulk results.

Writes output/obligation_change_report.csv. Read-only with respect to extraction.
"""

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

from src.extraction.obligation_extractor import NON_DUTY


ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "output"


def compact(value):
    return re.sub(r"[^a-z0-9]+", "", (value or "").casefold())


def load(path):
    with path.open(encoding="utf-8") as handle:
        return {item["file_name"]: item for item in json.load(handle)}


def compare_document(name, old, new):
    rows = []
    new_keys = {(item["page"], compact(item["source_clause"])): item for item in new}
    old_keys = {(item["page"], compact(item["source_clause"])): item for item in old}
    matched_new = set()
    for key, item in old_keys.items():
        if key in new_keys:
            matched_new.add(key)
            current = new_keys[key]
            change = "UNCHANGED" if (
                current["responsible_party"], current.get("reporting_timeline")
            ) == (item["responsible_party"], item.get("reporting_timeline")) else "MODIFIED"
            rows.append((change, item, current, "Party or timeline changed" if change == "MODIFIED" else ""))
            continue
        page, text = key
        same_page = [
            (other_key, other) for other_key, other in new_keys.items()
            if other_key[0] == page and other_key not in matched_new
        ]
        # A new record whose clause overlaps the old one is a modification (split,
        # boundary or party change), not a loss.
        overlap = [
            (other_key, other) for other_key, other in same_page
            if other_key[1] and (other_key[1] in text or text in other_key[1]
                                 or other_key[1][-60:] in text)
        ]
        if overlap:
            other_key, other = max(overlap, key=lambda entry: len(entry[1]))
            matched_new.add(other_key)
            rows.append(("MODIFIED", item, other, "Clause boundary or responsible party changed"))
            continue
        action = re.sub(r"^\S+(?:\s+(?:and|or)\s+\S+)*\s+", "", item.get("action") or "")
        verb = re.match(r"(?:shall|will)\s+\w+(?:\s+\w+){0,2}", item.get("action") or "", re.I)
        if verb and NON_DUTY.match(verb.group()):
            rows.append(("REMOVED", item, None, "Excluded as right/legal-effect wording, not a duty"))
        elif any(text and text in compact(other["source_clause"]) for other in new):
            rows.append(("REMOVED", item, None, "Duplicate of a retained record"))
        else:
            rows.append(("REMOVED", item, None, "POTENTIALLY_HARMFUL: source text not covered by any new record"))
    for key, item in new_keys.items():
        if key not in matched_new and key not in old_keys:
            rows.append(("ADDED", None, item, ""))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    args = parser.parse_args()
    baseline = load(args.baseline)
    current = load(OUTPUT / "extraction_results.json")
    columns = [
        "document", "document_family", "change", "assessment", "page",
        "previous_party", "new_party", "previous_timeline", "new_timeline",
        "new_timeline_resolution", "new_normalization_status", "new_review_reasons",
        "previous_clause", "new_clause",
    ]
    out_rows = []
    totals = Counter()
    per_document = []
    for name in sorted(set(baseline) | set(current), key=str.casefold):
        old = (baseline.get(name, {}).get("metadata") or {}).get("obligation") or []
        new = (current.get(name, {}).get("metadata") or {}).get("obligation") or []
        family = (current.get(name) or baseline.get(name) or {}).get("metadata", {}).get("document_type")
        changes = compare_document(name, old, new)
        counts = Counter(change for change, *_ in changes)
        totals.update(counts)
        per_document.append((name, family, len(old), len(new), counts))
        for change, before, after, assessment in changes:
            if change == "UNCHANGED":
                continue
            out_rows.append({
                "document": name,
                "document_family": family,
                "change": change,
                "assessment": assessment,
                "page": (after or before)["page"],
                "previous_party": before["responsible_party"] if before else "",
                "new_party": after["responsible_party"] if after else "",
                "previous_timeline": (before or {}).get("reporting_timeline") or "",
                "new_timeline": (after or {}).get("reporting_timeline") or "",
                "new_timeline_resolution": (after or {}).get("timeline_resolution") or "",
                "new_normalization_status": (after or {}).get("normalization_status") or "",
                "new_review_reasons": "; ".join((after or {}).get("review_reasons") or []),
                "previous_clause": (before or {}).get("source_clause") or "",
                "new_clause": (after or {}).get("source_clause") or "",
            })
    with (OUTPUT / "obligation_change_report.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(out_rows)
    print(f"Obligations: {sum(r[2] for r in per_document)} -> {sum(r[3] for r in per_document)}")
    print("Changes:", dict(totals))
    for name, family, before, after, counts in per_document:
        if before != after or counts.get("MODIFIED") or counts.get("REMOVED"):
            print(f"  {name[:45]:<45} {family or '':<22} {before:>3} -> {after:<3} {dict(counts)}")
    harmful = [row for row in out_rows if row["assessment"].startswith("POTENTIALLY_HARMFUL")]
    print(f"Potentially harmful removals: {len(harmful)}")
    for row in harmful:
        print(f"  {row['document'][:40]} p{row['page']}: {row['previous_clause'][:160]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
