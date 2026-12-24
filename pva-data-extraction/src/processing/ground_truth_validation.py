"""Ground-truth accuracy and delta against existing SDEA system data.

1. Create a review worksheet for the agreements of a pipeline run (one row per agreement,
   extracted value next to an empty expected value for each required field):

       python -m src.processing.ground_truth_validation init --run output/pipeline_runs/<run> \
           --out ground_truth.csv

   Reviewers fill <field>__expected (lists separated by ";") and set <field>__status to
   VALUE (expected value entered), NOT_APPLICABLE (field should be empty) or leave UNREVIEWED.

2. Score the run against the reviewed worksheet, or directly against an SDEA system export
   (.csv/.xlsx with a DocumentID or ContractID column and columns named like the business
   fields, e.g. "Third Party Type", "Country/Territory", "Effective Date", "Products"):

       python -m src.processing.ground_truth_validation validate --run output/pipeline_runs/<run> \
           --truth ground_truth.csv

   Writes <run>/validation/accuracy.json (per-field accuracy, list precision/recall) and
   <run>/validation/delta.csv (every field where extraction and truth differ = the delta to
   review against the existing SDEA information).

Comparison rules: dates compare as ISO dates; lists compare as sets of normalized items
(case, spacing and punctuation ignored); text compares normalized. Scores are exact-match
measures over reviewed fields only; unreviewed fields are excluded, never counted as correct.
"""

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import cast

from src.extraction import reference_data
from src.extraction.business_metadata import normalize_date

REQUIRED_FIELDS = ["third_party_type", "third_party_category", "country_territory", "nature_of_relationship",
                   "therapeutic_area", "service_line_category", "type_of_document", "main_business_agreement",
                   "organization", "protocol", "effective_date", "products"]
OPTIONAL_FIELDS = ["third_party_name", "agreement_title", "agreement_version", "contractual_obligations",
                   "financial_terms"]
LIST_FIELDS = {"country_territory", "therapeutic_area", "organization", "protocol", "products"}
DATE_FIELDS = {"effective_date"}
# Column names accepted in an SDEA system export, per field (compared case/punctuation-insensitively).
FIELD_ALIASES = {
    "third_party_type": ["Third Party Type", "Third-Party Type", "Partner Type"],
    "third_party_category": ["Third Party Category", "Third-Party Category", "Partner Category"],
    "country_territory": ["Country/Territory", "Country", "Territory", "Countries"],
    "nature_of_relationship": ["Nature of Relationship", "Relationship"],
    "therapeutic_area": ["Therapeutic Area", "Theraputic Area", "TA"],
    "service_line_category": ["Service Line Category", "Service Line"],
    "type_of_document": ["Type of Document", "Document Type"],
    "main_business_agreement": ["Main Business Agreement", "Business Agreement"],
    "organization": ["Organization", "Organisation", "Organizations"],
    "protocol": ["Protocol", "Protocol Number", "Protocols"],
    "effective_date": ["Effective Date", "Effective data", "EffectiveDate"],
    "products": ["Products", "Product", "Medicinal Products"],
    "third_party_name": ["Third Party Name", "Third Party", "Partner Name", "Partner"],
    "agreement_title": ["Agreement Title", "Title"],
    "agreement_version": ["Agreement Version", "Version"],
}
STATUSES = {"UNREVIEWED", "VALUE", "NOT_APPLICABLE"}


def _key(text):
    return re.sub(r"[^a-z0-9]", "", str(text or "").casefold())


def _items(value):
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        parts = value
    else:
        raw = str(value).strip()
        if raw.startswith("[") and raw.endswith("]"):
            try:
                parts = json.loads(raw.replace("'", '"'))
            except ValueError:
                parts = raw.strip("[]").split(",")
        else:
            parts = re.split(r"\s*[;|\n]\s*", raw)
    return [str(p).strip() for p in parts if str(p).strip()]


def normalize(value, name):
    """Comparable form: set for list fields, ISO date for dates, normalized text otherwise.
    Countries compare by their SDEA country-master spelling ('Vietnam' == 'Viet Nam')."""
    if name == "country_territory":
        items = _items(value)
        if len(items) == 1 and "," in items[0]:  # Register style: "Lesotho, South Africa, Eswatini".
            items = [part for part in items[0].split(",") if part.strip()]
        return {_key(reference_data.canonical_country(item)) for item in items if _key(item)}
    if name == "products":
        # Products compare by molecule: product-master names, brands and development codes of the same
        # active ingredient(s) are equal ("Biktarvy (BIC/FTC/TAF)" == "Biktarvy", "Veklury" ==
        # "Remdesivir (GS-5734)"); unknown names compare as text.
        keys = set()
        for item in _items(value):
            molecules = reference_data.molecule_keys(item)
            keys |= {_key(m) for m in molecules} if molecules else {_key(item)}
        return {k for k in keys if k}
    if name in LIST_FIELDS:
        return {_key(item) for item in _items(value) if _key(item)}
    if isinstance(value, (list, tuple)):
        value = "; ".join(map(str, value))
    text = str(value or "").strip()
    if not text:
        return ""
    if name in DATE_FIELDS:
        text = text[:10] if re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", text) else (normalize_date(text) or text)
        return text
    return _key(text)


def compare(extracted, expected, name, status="VALUE"):
    """Outcome for one field: CORRECT, PARTIAL, INCORRECT, MISSING, FALSE_POSITIVE, or UNREVIEWED."""
    if status == "UNREVIEWED":
        return "UNREVIEWED", None, None
    got, want = normalize(extracted, name), normalize(expected, name)
    if status == "NOT_APPLICABLE" or not want:
        return ("CORRECT" if not got else "FALSE_POSITIVE"), None, None
    if not got:
        return "MISSING", 0, len(want) if isinstance(want, set) else 1
    if name in LIST_FIELDS:
        hits = len(cast(set, got) & cast(set, want))  # list fields normalize to sets
        if got == want:
            return "CORRECT", hits, len(want)
        return ("PARTIAL" if hits else "INCORRECT"), hits, len(want)
    return ("CORRECT" if got == want else "INCORRECT"), None, None


# ------------------------------------------------------------------ inputs

def load_run(run_dir):
    run_dir = Path(run_dir)
    data = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
    return data["run"], data["documents"]


def agreement_records(documents):
    return [r for r in documents if r.get("extraction_scope") == "in_scope"
            and r["processing"].get("status") == "processed"]


def _ids(record):
    reg = record.get("register") or {}
    return str(reg.get("document_id") or "").strip(), str((reg.get("record") or {}).get("ContractID") or "").strip()


def _value(record, name):
    return ((record.get("business_metadata") or {}).get(name) or {}).get("value")


def read_table(path):
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            if workbook.active is None:
                raise ValueError(f"{path}: workbook has no active sheet")
            rows = workbook.active.iter_rows(values_only=True)
            headers = [str(h or "").strip() for h in next(rows, [])]
            table = [{h: ("" if v is None else v) for h, v in zip(headers, row) if h}
                     for row in rows if any(v not in (None, "") for v in row)]
        finally:
            workbook.close()
        return table
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _normalize_id(value):
    text = str(value or "").strip()
    return text[:-2] if re.fullmatch(r"\d+\.0", text) else text


def truth_index(rows):
    """Map key -> {field: (expected, status)}; key is ('doc', DocumentID) or ('contract', ContractID)."""
    if not rows:
        return {}, "none"
    headers = {_key(h): h for h in rows[0]}
    worksheet = any(h.endswith("__expected") for h in rows[0])
    id_column = headers.get("documentid")
    contract_column = headers.get("contractid")
    if not id_column and not contract_column:
        raise ValueError("Ground truth needs a DocumentID or ContractID column")
    kind = "doc" if id_column else "contract"
    index = {}
    for row in rows:
        key = (kind, _normalize_id(row.get(id_column or contract_column)))
        if not key[1]:
            continue
        values = {}
        for name in REQUIRED_FIELDS + OPTIONAL_FIELDS:
            if worksheet:
                if f"{name}__expected" not in row:
                    continue
                status = str(row.get(f"{name}__status") or "UNREVIEWED").strip().upper()
                if status not in STATUSES:
                    raise ValueError(f"{key[1]}: invalid status {status!r} for {name}")
                values[name] = (row.get(f"{name}__expected"), status)
            else:
                column = next((headers[_key(a)] for a in [name] + FIELD_ALIASES.get(name, [])
                               if _key(a) in headers), None)
                if column is not None:
                    # A system export states the recorded value; a blank means "not recorded".
                    values[name] = (row.get(column), "VALUE" if str(row.get(column) or "").strip()
                                    else "NOT_APPLICABLE")
        if key in index:
            raise ValueError(f"Duplicate ground-truth row for {key[0]} {key[1]}")
        index[key] = values
    return index, ("worksheet" if worksheet else "system_export")


# ------------------------------------------------------------------ actions

def initialize(run_dir, out_path, fields=None):
    out_path = Path(out_path)
    if out_path.exists():
        raise FileExistsError(f"{out_path} exists; refusing to overwrite reviewed values")
    _, documents = load_run(run_dir)
    fields = fields or REQUIRED_FIELDS
    columns = ["DocumentID", "ContractID", "file_name", "location_url"]
    for name in fields:
        columns += [f"{name}__extracted", f"{name}__expected", f"{name}__status"]
    records = agreement_records(documents)
    with out_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for record in records:
            doc_id, contract = _ids(record)
            row = {"DocumentID": doc_id, "ContractID": contract, "file_name": record["file"].get("file_name"),
                   "location_url": record["file"].get("location_url")}
            for name in fields:
                value = _value(record, name)
                row[f"{name}__extracted"] = "; ".join(map(str, value)) if isinstance(value, list) else (value or "")
                row[f"{name}__expected"] = ""
                row[f"{name}__status"] = "UNREVIEWED"
            writer.writerow(row)
    print(f"Created {out_path} with {len(records)} agreements. Fill <field>__expected and set <field>__status.")
    return len(records)


def validate(run_dir, truth_path, out_dir=None):
    run_info, documents = load_run(run_dir)
    index, truth_kind = truth_index(read_table(truth_path))
    out_dir = Path(out_dir) if out_dir else Path(run_dir) / "validation"
    out_dir.mkdir(parents=True, exist_ok=True)

    outcomes = defaultdict(Counter)
    list_hits = defaultdict(lambda: {"tp": 0, "extracted": 0, "expected": 0})
    by_review_status = defaultdict(Counter)
    delta, matched = [], 0
    for record in agreement_records(documents):
        doc_id, contract = _ids(record)
        truth = index.get(("doc", doc_id)) or index.get(("contract", contract))
        if truth is None:
            continue
        matched += 1
        for name, (expected, status) in truth.items():
            extracted = _value(record, name)
            outcome, _, _ = compare(extracted, expected, name, status)
            outcomes[name][outcome] += 1
            review_status = ((record.get("business_metadata") or {}).get(name) or {}).get("review_status")
            if outcome != "UNREVIEWED":
                by_review_status[review_status][outcome] += 1
            if name in LIST_FIELDS and outcome not in ("UNREVIEWED",):
                got, want = normalize(extracted, name), normalize(expected, name)
                list_hits[name]["tp"] += len(cast(set, got) & cast(set, want))
                list_hits[name]["extracted"] += len(got)
                list_hits[name]["expected"] += len(want)
            if outcome not in ("CORRECT", "UNREVIEWED"):
                shown = "; ".join(map(str, extracted)) if isinstance(extracted, list) else (extracted or "")
                delta.append({"DocumentID": doc_id, "ContractID": contract,
                              "file_name": record["file"].get("file_name"), "field": name, "outcome": outcome,
                              "extracted": shown, "expected": expected or "",
                              "extraction_review_status": review_status or ""})

    def metrics(counter, name):
        scored = sum(v for k, v in counter.items() if k != "UNREVIEWED")
        result = {"scored": scored, **{k: counter.get(k, 0) for k in
                                       ("CORRECT", "PARTIAL", "INCORRECT", "MISSING", "FALSE_POSITIVE", "UNREVIEWED")},
                  "accuracy_percent": round(100 * counter["CORRECT"] / scored, 1) if scored else None}
        if name in list_hits:
            h = list_hits[name]
            result["item_precision_percent"] = round(100 * h["tp"] / h["extracted"], 1) if h["extracted"] else None
            result["item_recall_percent"] = round(100 * h["tp"] / h["expected"], 1) if h["expected"] else None
        return result

    report = {
        "run": {"started_at_utc": run_info.get("started_at_utc"), "source": run_info.get("source"),
                "code": (run_info.get("manifest") or {}).get("code")},
        "truth_file": Path(truth_path).name,
        "truth_kind": truth_kind,
        "agreements_in_run": len(agreement_records(documents)),
        "agreements_with_truth": matched,
        "by_field": {name: metrics(outcomes[name], name) for name in REQUIRED_FIELDS + OPTIONAL_FIELDS
                     if outcomes[name]},
        "accuracy_by_extraction_review_status": {
            status or "none": metrics(counter, "") for status, counter in sorted(by_review_status.items(),
                                                                                key=lambda i: str(i[0]))},
        "note": ("Exact-match accuracy over scored fields only; UNREVIEWED fields are excluded. Lists: PARTIAL means "
                 "some but not all items match; item precision/recall are micro-averaged over list items."),
    }
    (out_dir / "accuracy.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    with (out_dir / "delta.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["DocumentID", "ContractID", "file_name", "field", "outcome",
                                                    "extracted", "expected", "extraction_review_status"])
        writer.writeheader()
        writer.writerows(delta)

    print(f"Agreements with ground truth: {matched} of {report['agreements_in_run']} ({truth_kind})")
    for name, m in report["by_field"].items():
        accuracy = f"{m['accuracy_percent']}%" if m["accuracy_percent"] is not None else "n/a"
        extra = ""
        if "item_recall_percent" in m:
            extra = f" precision={m['item_precision_percent']}% recall={m['item_recall_percent']}%"
        print(f"  {name:26} scored={m['scored']:4} accuracy={accuracy}{extra}")
    print(f"Delta rows: {len(delta)}  ->  {out_dir / 'delta.csv'}")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description="Ground-truth accuracy and SDEA delta report.")
    sub = parser.add_subparsers(dest="action", required=True)
    init = sub.add_parser("init", help="Create a review worksheet for the run's agreements")
    init.add_argument("--run", required=True)
    init.add_argument("--out", required=True)
    init.add_argument("--all-fields", action="store_true", help="Include optional fields too")
    check = sub.add_parser("validate", help="Score the run against a worksheet or SDEA system export")
    check.add_argument("--run", required=True)
    check.add_argument("--truth", required=True)
    check.add_argument("--out", help="Output folder (default: <run>/validation)")
    args = parser.parse_args(argv)
    if args.action == "init":
        initialize(args.run, args.out, REQUIRED_FIELDS + OPTIONAL_FIELDS if args.all_fields else None)
    else:
        validate(args.run, args.truth, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
