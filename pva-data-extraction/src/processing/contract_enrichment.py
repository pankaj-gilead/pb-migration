"""Fill gaps in an agreement's metadata from the other documents of the same contract.

The register links every document to a ContractID, and each contract has one agreement plus
supporting documents (Medicinal Products and Territories List, agreement summaries, contact
lists, notifications). Distributor PVAs, for example, list their products and territories in
the MPTL, not in the agreement body.

For an agreement field that is still missing after extraction, the value is taken from a
sibling document of the same contract, preferring MPTL > summary > other documents, and only
when the sibling's value was stated in its text (explicit/normalized). Such values are always
`inferred`, carry the sibling's file name and evidence, and require review.
"""

from collections import defaultdict
from datetime import date

from src.extraction import reference_data
from src.extraction.business_metadata import field, review_summary

ENRICHABLE_FIELDS = ("products", "country_territory", "therapeutic_area", "third_party_name", "active_ingredients")
# Fields read from supporting (out-of-scope) documents.
SUPPORTING_FIELDS = ("products", "country_territory", "therapeutic_area", "third_party_name",
                     "effective_date", "type_of_document", "active_ingredients")
SIBLING_PRIORITY: dict[str | None, int] = {"MPTL": 0, "PVA_NOTIFICATION": 1, "AGREEMENT_SUMMARY": 2}
DERIVED = {"product_names": "products"}
SAME_DATE_DAYS = 31
# Inferred agreement values that a stated value in a same-contract document should replace.
WEAK_METHODS = ("third_party_country_of_incorporation", "third_party_address_country", "partner_address_country",
                "filename_territory")


def _iso(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def document_date(record):
    """Effective date of a document (supporting_metadata or business_metadata)."""
    data = (record.get("supporting_metadata") or record.get("business_metadata") or {}).get("effective_date") or {}
    return _iso(data.get("value"))


def scope_documents(agreement_date, siblings):
    """Same-contract documents that describe the agreement's scope AS OF its effective date.

    1. documents effective within SAME_DATE_DAYS of the agreement (e.g. the notification that announced it),
    2. MPTLs effective before the agreement (latest first).
    Later documents (e.g. a 2024 MPTL for a 2018 agreement) describe a later scope and are excluded;
    see current_scope_document(). Without an agreement date, MPTLs then summaries (latest first) are used.
    """
    def priority(record):
        return SIBLING_PRIORITY.get((record.get("classification") or {}).get("family"), 9)

    if agreement_date is None:
        return sorted(siblings, key=lambda r: (priority(r), -(document_date(r) or date.min).toordinal()))
    same = [s for s in siblings if document_date(s) and abs((document_date(s) - agreement_date).days) <= SAME_DATE_DAYS]
    earlier = [s for s in siblings if s not in same and (s.get("classification") or {}).get("family") == "MPTL"
               and document_date(s) and document_date(s) < agreement_date]
    undated = [s for s in siblings if (s.get("classification") or {}).get("family") == "MPTL" and not document_date(s)]
    return (sorted(same, key=priority) + sorted(earlier, key=lambda s: document_date(s) or date.min, reverse=True)
            + undated)


def current_scope_document(siblings):
    """The latest MPTL of the contract (its current product/territory scope), or None."""
    mptls = [s for s in siblings if (s.get("classification") or {}).get("family") == "MPTL"]
    return max(mptls, key=lambda r: document_date(r) or date.min, default=None)


def _contract_id(record):
    return str(((record.get("register") or {}).get("record") or {}).get("ContractID") or "").strip() or None


def _sibling_fields(record):
    return record.get("supporting_metadata") or {}


def _is_stated(data):
    return (bool(data) and data.get("value") not in (None, "", [])
            and data.get("value_type") in ("explicit", "normalized"))


def enrich_from_contract(records, refresh=None):
    """Mutates in-scope agreement records; returns the number of fields filled.

    refresh(record): optional callback to recompute derived data (template field map, summaries).
    """
    by_contract = defaultdict(list)
    for record in records:
        contract = _contract_id(record)
        # Supporting documents skipped as unchanged (incremental runs) still carry the
        # supporting_metadata restored from the processing state.
        usable = record["processing"].get("status") == "processed" or (
            record["processing"].get("status") == "skipped_unchanged" and record.get("supporting_metadata"))
        if contract and usable:
            by_contract[contract].append(record)

    filled = 0
    for contract, group in by_contract.items():
        all_siblings = [r for r in group if r.get("extraction_scope") == "out_of_scope"]
        if not all_siblings:
            continue
        for record in group:
            fields = record.get("business_metadata") or {}
            if record.get("extraction_scope") != "in_scope" or not fields:
                continue
            agreement_date = _iso((fields.get("effective_date") or {}).get("value"))
            siblings = scope_documents(agreement_date, all_siblings)
            changed = []
            for name in ENRICHABLE_FIELDS:
                current = fields.get(name, {})
                replace_weak = name == "country_territory" and current.get("method") in WEAK_METHODS
                if current.get("value") not in (None, "", []) and not replace_weak:
                    continue
                source = next((s for s in siblings if _is_stated(_sibling_fields(s).get(name))), None)
                if source is None:
                    continue
                data = _sibling_fields(source)[name]
                source_date = document_date(source)
                fields[name] = field(
                    data["value"], "inferred", "related_document",
                    f"{source['file']['file_name']}: {data.get('evidence') or ''}"[:300],
                    f"contract_sibling:{(source.get('classification') or {}).get('family')}",
                    "medium" if data.get("confidence") in ("high", "medium") else "low",
                    note=f"From {source['file']['file_name']} (same ContractID {contract}"
                         + (f", effective {source_date.isoformat()}" if source_date else "") + ")")
                changed.append(name)
            if "products" in changed and fields.get("therapeutic_area", {}).get("value") in (None, "", []):
                products = reference_data.find_products("; ".join(map(str, fields["products"]["value"])))
                areas = list(dict.fromkeys(p["therapeutic_area"] for p in products if p.get("therapeutic_area")))
                if areas:
                    fields["therapeutic_area"] = field(areas, "inferred", "reference_mapping",
                                                       "Products from related document: " +
                                                       ", ".join(p["value"] for p in products[:5]),
                                                       "product_therapeutic_area_mapping", "low")
                    changed.append("therapeutic_area")
            for derived, base in DERIVED.items():
                if base in changed and derived in fields:
                    fields[derived] = dict(fields[base])
            if fields.get("active_ingredients", {}).get("value") in (None, "", []) and \
                    fields.get("products", {}).get("value"):
                found = reference_data.find_products("; ".join(map(str, fields["products"]["value"])))
                ingredients = list(dict.fromkeys(p["ingredient"] for p in found))
                if ingredients:
                    fields["active_ingredients"] = field(
                        ingredients, "inferred", "reference_mapping",
                        "Products: " + ", ".join(p["value"] for p in found[:6]), "product_catalog_ingredient", "low")
                    changed.append("active_ingredients")
            if changed:
                filled += len(changed)
                record["contract_enrichment"] = {"contract_id": contract, "fields": changed}
                record["review"] = {**(record.get("review") or {}), **review_summary(fields)}
                if refresh is not None:
                    refresh(record)
    return filled


def supporting_metadata(fields):
    """The subset of a supporting document's fields kept for contract enrichment."""
    return {name: fields[name] for name in SUPPORTING_FIELDS if name in fields}
