"""Accuracy of a pipeline run against the SDEA system data (no re-extraction, reads results.json only).

Compares each registered agreement with the contract's SDEA values in config/reference_data:
    class (contract_classes.json)       classifier family and template family
    organization (contract_master.json) third party name (same company written differently counts)
    protocol (contract_master.json)     CTSRP protocol numbers (spacing / leading zeros ignored)
    version (contract_master.json)      version of the contract's newest agreement = current version
    products (contract_products.json)   by molecule (brand = INN = development code)
    countries (contract_locations.json) by SDEA country-master name

    python -m src.processing.register_accuracy --run output/pipeline_runs/<run>
    python -m src.processing.register_accuracy --run <new run> --compare <previous run>

Writes <run>/register_accuracy.json and <run>/register_accuracy_differences.csv (one row per
agreement and field that does not match, for review).
"""

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from src.extraction import reference_data
from src.extraction.business_metadata import same_organization

FIELDS = ["class", "template_class", "organization", "protocol", "version", "products", "countries"]


def _register(record):
    return ((record.get("register") or {}).get("record")) or {}


def _value(record, name):
    data = ((record.get("business_metadata") or {}).get(name)) or {}
    return data.get("value")


def family_class(family):
    if not family:
        return None
    if family.startswith("CTSRP") or family in ("ACRD", "WORK_ORDER"):
        return "CTSRP"
    if family.startswith(("PVA", "SDEA")):
        return "PVA"
    return None


def _set_outcome(got, expected):
    if not expected:
        return "not_registered"
    if not got:
        return "missing"
    return "match" if got == expected else "partial" if got & expected else "differs"


def agreements_by_contract(documents):
    contracts = defaultdict(list)
    for record in documents:
        reg = _register(record)
        contract = re.sub(r"\.0$", "", str(reg.get("ContractID") or "").strip())
        if (contract and str(reg.get("DocumentType") or "").strip().casefold() == "agreement"
                and (record.get("processing") or {}).get("status") == "processed"):
            contracts[contract].append(record)
    return contracts


def score(documents):
    outcomes = defaultdict(Counter)
    differences = []

    def note(contract, record, name, outcome, expected, got):
        outcomes[name][outcome] += 1
        if outcome not in ("match", "not_registered"):
            differences.append({"contract_id": contract, "file_name": (record.get("file") or {}).get("file_name"),
                                "field": name, "outcome": outcome, "registered": expected, "extracted": got})

    for contract, records in agreements_by_contract(documents).items():
        info = reference_data.contract_info(contract)
        expected_class = reference_data.contract_class(contract, _register(records[0]).get("Classtype"))
        newest = max(records, key=lambda r: str(_register(r).get("CreationDate") or ""))
        for record in records:
            classification = record.get("classification") or {}
            if expected_class:
                fam = classification.get("family")
                got = family_class(fam)
                note(contract, record, "class", "match" if got == expected_class else "missing" if not got
                     else "differs", expected_class, fam)
                tfam = (record.get("template_match") or {}).get("template_family")
                if tfam:
                    note(contract, record, "template_class", "match" if family_class(tfam) == expected_class
                         else "differs", expected_class, tfam)

            if info.get("organization"):
                org = _value(record, "third_party_name") or next(
                    (o for o in (_value(record, "organization") or []) if "gilead" not in str(o).lower()), None)
                note(contract, record, "organization", "missing" if not org else
                     "match" if same_organization(org, info["organization"]) else "differs", info["organization"], org)

            protocols = reference_data.registered_protocols(info.get("protocol_number"))
            if protocols:
                got = [str(p) for p in (_value(record, "protocol") or [])]
                hit = any(reference_data.find_protocol(g, p) for g in got for p in protocols)
                note(contract, record, "protocol", "missing" if not got else "match" if hit else "differs",
                     info["protocol_number"], got)

            registered = reference_data.contract_products(contract)
            expected = {reference_data.product_molecule(b) for row in registered for b in row.get("products", [])}
            values = _value(record, "products") or []
            got = {m for v in values for m in reference_data.molecule_keys(v)}
            note(contract, record, "products", _set_outcome(got, expected),
                 [row["name"] for row in registered], values)

            countries, _ = reference_data.contract_countries(contract)
            values = _value(record, "country_territory") or []
            got = {reference_data.canonical_country(v) for v in values}
            note(contract, record, "countries", _set_outcome(got, set(countries)), countries, values)

        if info.get("version"):
            version = str(_value(newest, "agreement_version") or "")
            number = re.search(r"\d+", version)
            outcome = ("missing" if not version else
                       "match" if number and int(number.group()) == int(re.sub(r"\D", "", info["version"]) or -1)
                       else "differs")
            note(contract, newest, "version", outcome, info["version"], version)

    summary = {}
    for name in FIELDS:
        counter = outcomes.get(name, Counter())
        scored = sum(n for k, n in counter.items() if k != "not_registered")
        summary[name] = {"counts": dict(counter), "scored": scored,
                         "match_percent": round(100 * counter.get("match", 0) / scored, 1) if scored else None}
    return summary, differences


def main(argv=None):
    parser = argparse.ArgumentParser(description="Score a run against the SDEA system data.")
    parser.add_argument("--run", required=True, help="Pipeline run folder")
    parser.add_argument("--compare", help="Earlier run folder to compare with")
    args = parser.parse_args(argv)

    def load(run):
        return json.loads((Path(run) / "results.json").read_text(encoding="utf-8"))["documents"]

    summary, differences = score(load(args.run))
    previous = score(load(args.compare))[0] if args.compare else None
    run_dir = Path(args.run)
    (run_dir / "register_accuracy.json").write_text(json.dumps({"summary": summary, "previous": previous}, indent=1),
                                                     encoding="utf-8")
    with (run_dir / "register_accuracy_differences.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["contract_id", "file_name", "field", "outcome", "registered",
                                                    "extracted"])
        writer.writeheader()
        for row in differences:
            writer.writerow({k: (json.dumps(v, ensure_ascii=False) if isinstance(v, list) else v)
                             for k, v in row.items()})
    header = f"{'field':16} {'match %':>8} {'scored':>7}" + (f" {'previous %':>11}" if previous else "")
    print(header)
    for name in FIELDS:
        item = summary[name]
        line = f"{name:16} {str(item['match_percent']):>8} {item['scored']:>7}"
        if previous:
            line += f" {str(previous[name]['match_percent']):>11}"
        print(line + "   " + ", ".join(f"{k}={v}" for k, v in sorted(item["counts"].items())))
    print(f"\nDifferences for review: {run_dir / 'register_accuracy_differences.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
