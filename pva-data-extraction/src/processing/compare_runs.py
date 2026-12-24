"""Compare two pipeline runs document by document.

    python -m src.processing.compare_runs output/pipeline_runs/<run_a> output/pipeline_runs/<run_b>

Use it to prove reproducibility (same inputs and code -> no differences, e.g. a live run vs its
replay) and to review the effect of a code or reference-data change before adopting it.
Documents are matched by register DocumentID plus relative path. Writes
<run_b>/comparison_vs_<run_a>.csv (one row per difference) and prints a summary.
"""

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

TRACKED = {
    "status": ("processing", "status"),
    "content_sha256": ("processing", "content_sha256"),
    "family": ("classification", "family"),
    "best_template": ("template_match", "best_template"),
    "template_status": ("template_match", "status"),
    "extraction_scope": ("extraction_scope",),
}


def _get(record, path):
    current = record
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _documents(run_dir):
    run_dir = Path(run_dir)
    path = run_dir / "results.json"
    if path.is_file():
        docs = json.loads(path.read_text(encoding="utf-8"))["documents"]
    else:
        lines = (run_dir / "results.partial.jsonl").read_text(encoding="utf-8").splitlines()
        docs = [json.loads(line) for line in lines if line.strip()]
    index = {}
    for record in docs:
        # DocumentID alone is not unique (copies in two folders, .pdf and .msg with one prefix).
        document_id = (record.get("register") or {}).get("document_id") or ""
        key = f"{document_id}|{(record.get('file') or {}).get('relative_path')}"
        if key in index:
            raise ValueError(f"Duplicate document key in {run_dir}: {key}")
        index[key] = record
    return index


def _normalized(value):
    if isinstance(value, list):
        return json.dumps(sorted(map(str, value)))
    return "" if value is None else str(value)


def compare_runs(run_a, run_b, fields=True):
    a, b = _documents(run_a), _documents(run_b)
    rows, counts = [], Counter()
    for key in sorted(set(a) | set(b), key=lambda k: (len(k), k)):
        if key not in a or key not in b:
            counts["only_in_" + ("b" if key not in a else "a")] += 1
            rows.append({"document": key, "aspect": "presence", "run_a": key in a, "run_b": key in b})
            continue
        ra, rb = a[key], b[key]
        for aspect, path in TRACKED.items():
            va, vb = _get(ra, path), _get(rb, path)
            if _normalized(va) != _normalized(vb):
                counts[aspect] += 1
                rows.append({"document": key, "aspect": aspect, "run_a": va, "run_b": vb})
        if fields:
            fa, fb = ra.get("business_metadata") or {}, rb.get("business_metadata") or {}
            for name in sorted(set(fa) | set(fb)):
                va, vb = (fa.get(name) or {}).get("value"), (fb.get(name) or {}).get("value")
                if _normalized(va) != _normalized(vb):
                    counts[f"field:{name}"] += 1
                    rows.append({"document": key, "aspect": f"field:{name}", "run_a": va, "run_b": vb})
    return {"documents_a": len(a), "documents_b": len(b), "differences": len(rows),
            "by_aspect": dict(counts.most_common())}, rows


def main(argv=None):
    parser = argparse.ArgumentParser(description="Compare two pipeline runs.")
    parser.add_argument("run_a")
    parser.add_argument("run_b")
    parser.add_argument("--no-fields", action="store_true", help="Compare statuses/classification only")
    args = parser.parse_args(argv)
    summary, rows = compare_runs(args.run_a, args.run_b, fields=not args.no_fields)
    out = Path(args.run_b) / f"comparison_vs_{Path(args.run_a).name}.csv"
    with out.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["document", "aspect", "run_a", "run_b"])
        writer.writeheader()
        for row in rows:
            writer.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v
                             for k, v in row.items()})
    print(json.dumps(summary, indent=2))
    print(f"Differences: {out}")
    return 0 if summary["differences"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
