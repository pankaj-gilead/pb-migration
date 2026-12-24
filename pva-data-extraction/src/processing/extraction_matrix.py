"""Data extraction matrix: one row per agreement (contract), as in the SDEA system.

Columns (minimum required by the business):
    Agreement | Medicinal Products and Territories List | Contact List | Supporting Documents |
    Organization | Type | Version | Effective Date | Products | Countries (of Third Party) | Summary

Documents are grouped by the register's ContractID. Each value cell keeps the extracted value, a
display text, where it came from (agreement text, file name, MPTL, contact list, ...), the evidence
and whether it needs review. The register's agreement is the row; MPTLs, contact lists, agreement
summaries and other supporting documents (notifications, memos, letters of intent, ACRDs) are linked.

    python -m src.processing.extraction_matrix --run output/pipeline_runs/<run>

Writes <run>/extraction_matrix.json and <run>/extraction_matrix.csv. The pipeline writes them
automatically at the end of every run that uses a register.
"""

import argparse
import csv
import json
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

from src.extraction import reference_data
from src.processing.contract_enrichment import _iso, current_scope_document, document_date, scope_documents

MATRIX_FIELDS = ["organization", "type", "version", "effective_date", "products", "countries"]
FIELD_LABELS = {"organization": "Organization", "type": "Type", "version": "Version",
                "effective_date": "Effective Date", "products": "Products", "countries": "Countries (of Third Party)"}
DOCUMENT_COLUMNS = ["agreement", "mptl", "contact_lists", "supporting", "summaries"]
MULTIPLE_COUNTRIES = 4  # Shown as "Multiple Countries" (full list in the tooltip / CSV), as in the SDEA system.
ROLE_LABELS = {"Distributor": "Distributor", "Contract Research Organization (CRO)": "CRO"}


def _register(record):
    return ((record.get("register") or {}).get("record")) or {}


def _bm(record, name):
    return ((record.get("business_metadata") or {}).get(name)) or {}


def _has(value):
    return value not in (None, "", [])


def cell(value=None, display=None, source=None, review=False, evidence=None, note=None):
    if not _has(value):
        return {"value": None, "display": "", "source": None, "review": False, "evidence": None, "note": note}
    return {"value": value, "display": display if display is not None else str(value), "source": source,
            "review": bool(review), "evidence": evidence, "note": note}


def _from_field(data, source):
    """Matrix cell from a business_metadata field."""
    return cell(data.get("value"), None, source, data.get("review_status") != "accepted", data.get("evidence"),
                data.get("note"))


def _document(record):
    info = record.get("file") or {}
    reg = record.get("register") or {}
    return {"document_id": reg.get("document_id"), "name": info.get("file_name"),
            "url": info.get("location_url"), "relative_path": info.get("relative_path"),
            "status": (record.get("processing") or {}).get("status"),
            "family": (record.get("classification") or {}).get("family"),
            "created": _register(record).get("CreationDate")}


def _sort_key(record):
    created = str(_register(record).get("CreationDate") or "")
    doc_id = str((record.get("register") or {}).get("document_id") or "")
    return (created, int(doc_id) if doc_id.isdigit() else 0)


def _category(record):
    register_type = str(_register(record).get("DocumentType") or "").strip().casefold()
    family = (record.get("classification") or {}).get("family")
    if register_type == "agreement":
        return "agreement"
    if register_type == "medicinal product" or family == "MPTL":
        return "mptl"
    if register_type == "contact list" or (family or "").endswith("_CONTACT_LIST"):
        return "contact_lists"
    if family == "AGREEMENT_SUMMARY":
        return "summaries"
    return "supporting"


def _supporting(record, name):
    return ((record.get("supporting_metadata") or {}).get(name)) or {}


def _source_label(source):
    """Extractor source -> matrix wording: document_text -> agreement, filename -> file name."""
    source = source or "document_text"
    return (source.replace("document_text", "agreement").replace("filename", "file name")
            .replace("related_document", "related document"))


def _iso_display(value):
    if not value:
        return ""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value)):
        return date.fromisoformat(str(value)).strftime("%d %b %Y")
    return str(value)


# ------------------------------------------------------------------ fields

_NOT_ORGANIZATION = re.compile(r"^(?:termination|letter|contract|executed|signed|final|draft|agreement|amendment|"
                               r"memo|memorandum|notification|appendix|safety|clinical|"
                               r"the|and|or|between|by|of|with)\b",
                               re.IGNORECASE)


def _plausible_organization(value):
    """Rejects file-name fragments ('Termination letter'), connectives ('and') and product names ('Cobicistat')."""
    text = str(value or "").strip()
    if len(text) < 2 or _NOT_ORGANIZATION.match(text) or not re.match(r"[A-Z0-9]", text):
        return False
    products = reference_data.find_products(text)
    return not (products and products[0]["start"] == 0 and products[0]["end"] >= len(text) - 1)


def organization_cell(agreement, file_partner=None, siblings=()):
    data = _bm(agreement, "third_party_name")
    if _has(data.get("value")) and _plausible_organization(data["value"]):
        return _from_field(data, "agreement")
    orgs = [o for o in (_bm(agreement, "organization").get("value") or [])
            if not re.search(r"gilead|kite", o, re.I) and _plausible_organization(o)]
    if orgs:
        return cell(orgs[0], None, "agreement", True, _bm(agreement, "organization").get("evidence"))
    for sibling in siblings:  # Contact lists and MPTLs of the same contract name the partner too.
        sdata = _supporting(sibling, "third_party_name")
        if _has(sdata.get("value")) and sdata.get("value_type") in ("explicit", "normalized") \
                and _plausible_organization(sdata["value"]):
            label = "Contact list" if (sibling.get("classification") or {}).get("family", "").endswith("CONTACT_LIST") \
                else "MPTL"
            return cell(sdata["value"], None, f"{label}: {(sibling.get('file') or {}).get('file_name')}", True,
                        sdata.get("evidence"))
    if file_partner and _plausible_organization(file_partner):
        return cell(file_partner, None, "file name", True, (agreement.get("file") or {}).get("file_name"))
    return cell(note="Not found in the agreement or its file name")


def type_cell(agreement, classtype):
    """'Distributor (PVA)', 'Partner (PVA)', 'CRO (CTSRP)'."""
    data = _bm(agreement, "third_party_type")
    template = str((agreement.get("template_match") or {}).get("best_template") or "")
    role, source, review = None, None, True
    if _has(data.get("value")):
        role, source = ROLE_LABELS.get(data["value"], "Partner"), "agreement"
        review = data.get("review_status") != "accepted"
    elif re.search(r"(?<!Non-)Distributor", template):
        role, source = "Distributor", "closest template"
    elif classtype or template:
        role, source = ("CRO" if (classtype or "").upper() == "CTSRP" else "Partner"), "register class"
    if role is None:
        return cell(note="Third party type not determined")
    if re.search(r"Non-Distributor|Abbreviated", template) and role == "Distributor" and source != "agreement":
        role = "Partner"
    display = f"{role} ({classtype})" if classtype else role
    # Distributor (text + Distributor model template) and CRO (CTSRP text naming the CRO) are reliable.
    if source == "agreement" and ((role == "Distributor" and re.search(r"(?<!Non-)Distributor", template))
                                  or (role == "CRO" and (classtype or "").upper() == "CTSRP")):
        review = False
    return cell(display, display, source, review, data.get("evidence"))


def version_cell(agreement):
    data = _bm(agreement, "agreement_version")
    if not _has(data.get("value")):
        doc_type = _bm(agreement, "type_of_document").get("value")
        name = (agreement.get("file") or {}).get("file_name") or ""
        if doc_type == "Termination Document" or re.search(r"terminat", name, re.IGNORECASE):
            return cell("N/A", "N/A", "document type", False, None, "Termination letters have no version")
        return cell(note="No version stated in the agreement or its file name")
    value = str(data["value"]).strip()
    if re.fullmatch(r"\d+", value):
        value += ".0"
    return cell(value, value, "agreement" if data.get("source") == "document_text" else "file name",
                data.get("review_status") != "accepted", data.get("evidence"))


def effective_date_cell(agreement, siblings=()):
    data = _bm(agreement, "effective_date")
    if _has(data.get("value")):
        source, note = _source_label(data.get("source")), data.get("note")
        if data.get("source") != "document_text":
            # "Effective Date" is often defined as the latest signature date; a notification of the same
            # contract stating the same date is independent support.
            stated = str(data["value"])[:10]
            confirming = next((s for s in siblings if document_date(s) and str(document_date(s)) == stated
                               and (s.get("classification") or {}).get("family") != "MPTL"), None)
            if confirming is not None:
                source = f"{source}; confirmed by {(confirming.get('file') or {}).get('file_name')}"
                note = "Supported by an agreement notification; signature date not verified"
        return cell(data["value"], _iso_display(data["value"]), source,
                    data.get("review_status") != "accepted", data.get("evidence"), note)
    executed = _bm(agreement, "execution_date")
    if _has(executed.get("value")):
        return cell(executed["value"], _iso_display(executed["value"]), "execution date", True,
                    executed.get("evidence"), "No effective date stated; execution date shown")
    file_date = _file_name_date((agreement.get("file") or {}).get("file_name") or "")
    if file_date:
        return cell(file_date, _iso_display(file_date), "file name", True,
                    (agreement.get("file") or {}).get("file_name"),
                    "No effective date stated; date in the file name shown")
    return cell(note="No effective date stated")


def _file_name_date(file_name):
    """Last date written in a file name: '..._24Aug11.pdf', '... 09Mar09', '20220217_...'."""
    from src.extraction.business_metadata import DATE, MONTHS, normalize_date
    name = re.sub(r"^\d+_", "", re.sub(r"\.[A-Za-z0-9]{2,4}$", "", file_name)).replace("_", " ")
    compact = r"\d{1,2}[\s-]?" + MONTHS + r"[a-z]*\.?[\s-]?(?:\d{4}|\d{2})(?!\d)"
    candidates = [normalize_date(m.group(0).replace("-", " "))
                  for m in re.finditer(r"(?<![\dA-Za-z])(?:" + DATE + "|" + compact + r")", name, re.IGNORECASE)]
    for m in re.finditer(r"(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)", name):
        try:
            candidates.append(date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat())
        except ValueError:
            pass
    candidates = [c for c in candidates if c]
    return candidates[-1] if candidates else None


def _doc_label(record):
    family = (record.get("classification") or {}).get("family") or ""
    label = "MPTL" if family == "MPTL" else "ACRD" if family == "ACRD" else \
        "Contact list" if family.endswith("CONTACT_LIST") else "Related document"
    eff = document_date(record)
    effective = f" (effective {eff.isoformat()})" if eff else ""
    return f"{label}: {(record.get('file') or {}).get('file_name')}{effective}"


def products_cell(agreement, scope_docs, current_mptl=None):
    """Products as of the agreement's effective date: the MPTL in force on that date (a PVA lists its
    products in the MPTL; the agreement text often names only one or two), else the agreement text, else a
    same-contract document from that date (announcing notification). A later MPTL is used only as a
    labelled fallback, because it describes a later scope."""
    data = _bm(agreement, "products")
    for doc in scope_docs:
        sdata = _supporting(doc, "products")
        if ((doc.get("classification") or {}).get("family") == "MPTL" and _has(sdata.get("value"))
                and sdata.get("value_type") in ("explicit", "normalized")
                and len(sdata["value"]) >= len(data.get("value") or [])):
            return _products(sdata["value"], _doc_label(doc), False, sdata.get("evidence"),
                             "Medicinal Products and Territories List in force on the agreement date")
    if _has(data.get("value")) and data.get("source") == "document_text":
        return _products(data["value"], _source_label(data.get("source")),
                         data.get("review_status") != "accepted", data.get("evidence"))
    for doc in scope_docs:
        sdata = _supporting(doc, "products")
        if _has(sdata.get("value")) and sdata.get("value_type") in ("explicit", "normalized"):
            return _products(sdata["value"], _doc_label(doc), True, sdata.get("evidence"))
    if _has(data.get("value")):
        return _products(data["value"], _source_label(data.get("source")), True, data.get("evidence"),
                         data.get("note"))
    if current_mptl is not None and _has(_supporting(current_mptl, "products").get("value")):
        sdata = _supporting(current_mptl, "products")
        return _products(sdata["value"], _doc_label(current_mptl), True, sdata.get("evidence"),
                         "Current MPTL scope; no document states the products as of the agreement date")
    return cell(note="No product named in the agreement or in a document of the agreement's date")


def _products(values, source, review, evidence, note=None):
    values = [str(v) for v in values]
    display = ", ".join(reference_data.product_display(v) for v in values)
    return cell(values, display, source, review, evidence, note)


def _countries(values, source, review, evidence, note=None):
    values = list(values)
    display = "Multiple Countries" if len(values) >= MULTIPLE_COUNTRIES else ", ".join(values)
    return cell(values, display, source, review, evidence, note)


def countries_cell(agreement, scope_docs, contact_lists, acrds=(), current_mptl=None):
    data = _bm(agreement, "country_territory")
    candidates = []
    if data.get("source") == "document_text":
        candidates.append(("agreement", data))
    candidates += [(_doc_label(d), _supporting(d, "country_territory")) for d in scope_docs]
    # CTSRPs: "CRO Allocated Countries as defined in the applicable ACRD".
    candidates += [(_doc_label(a), _supporting(a, "country_territory")) for a in acrds]
    if data.get("source") != "document_text":
        candidates.append((_source_label(data.get("source")), data))
    candidates += [(_doc_label(c), _supporting(c, "country_territory")) for c in contact_lists]
    # Prefer an explicit statement wherever it is; fall back to inferred values (e.g. addressee country).
    for wanted in (("explicit", "normalized"), ("inferred",)):
        for source, cdata in candidates:
            if _has(cdata.get("value")) and cdata.get("value_type") in wanted:
                review = source != "agreement" or cdata.get("review_status") != "accepted"
                return _countries(cdata["value"], source, review, cdata.get("evidence"), cdata.get("note"))
    if current_mptl is not None and _has(_supporting(current_mptl, "country_territory").get("value")):
        sdata = _supporting(current_mptl, "country_territory")
        return _countries(sdata["value"], _doc_label(current_mptl), True, sdata.get("evidence"),
                          "Current MPTL scope; no document states the territory as of the agreement date")
    return cell(note="No country or territory found in the agreement or the documents of its contract")


def _registered_summary(contract, agreement):
    """SDEA system values of the contract (contract_master.json) and how the agreement compares."""
    info = reference_data.contract_info(contract)
    if not info:
        return None
    from src.extraction.business_metadata import same_organization
    org = _bm(agreement, "third_party_name").get("value")
    protocol_check = _bm(agreement, "protocol").get("register_check") or {}
    return {
        "organization": info.get("organization"),
        "organization_check": ("match" if same_organization(org, info.get("organization")) else
                               "missing" if not org else "differs"),
        "type": info.get("type_name"),
        "version": info.get("version"),
        "protocol": info.get("protocol_number"),
        "protocol_check": (None if not info.get("protocol_number") else
                           "match" if protocol_check.get("extracted_matches") else
                           "not checked" if not protocol_check else "differs"),
        "study_title": info.get("study_title"),
        "study_name": info.get("study_name"),
        "active": info.get("active"),
        "summary": info.get("summary"),
    }


def registered_products_cell(contract, agreement, products):
    """Products registered for the contract in the SDEA system, and how the extracted products compare."""
    registered = reference_data.contract_products(contract)
    if not registered:
        return cell(note="No products registered for this contract"), "not_registered"
    check = _bm(agreement, "products").get("register_check") or {}
    found = list(dict.fromkeys((check.get("found_in_document") or []) + (check.get("found_in_file_name") or [])))
    names = [row["name"] for row in registered]
    missing = [n for n in names if n not in found]
    note = "; ".join(filter(None, [f"Named in the agreement: {', '.join(found)}" if found else
                                   "None named in the agreement",
                                   f"not named: {', '.join(missing)}" if missing and found else None]))
    result = cell(names, ", ".join(names), "SDEA system (ContractProduct)", False, None, note)
    expected = {reference_data.product_molecule(b) for row in registered for b in row.get("products", [])}
    extracted = {m for value in (products.get("value") or []) for m in reference_data.molecule_keys(value)}
    if not products.get("value"):
        status = "missing"
    elif extracted == expected:
        status = "match"
    elif extracted & expected:
        status = "partial"
    else:
        status = "mismatch"
    return result, status


def registered_countries_cell(contract, agreement, countries):
    """Countries registered for the contract in the SDEA system, and how the extracted countries compare."""
    registered, regions = reference_data.contract_countries(contract)
    if not registered and not regions:
        return cell(note="No countries registered for this contract"), "not_registered"
    check = _bm(agreement, "country_territory").get("register_check") or {}
    found = list(dict.fromkeys((check.get("found_in_document") or []) + (check.get("found_in_file_name") or [])))
    missing = [n for n in registered if n not in found]
    note = "; ".join(filter(None, [f"Named in the agreement: {', '.join(found)}" if found else
                                   "None named in the agreement",
                                   f"not named: {', '.join(missing)}" if missing and found else None]))
    values = registered + regions
    result = _countries(values, "SDEA system (ContractLocation)", False, None, note)
    extracted = {reference_data.canonical_country(v) for v in (countries.get("value") or [])}
    expected = set(registered)
    if not extracted:
        status = "missing"
    elif not expected:
        status = "region_only"
    elif extracted == expected:
        status = "match"
    elif extracted & expected:
        status = "partial"
    else:
        status = "mismatch"
    return result, status


def current_scope_cells(current_mptl):
    """Products and territories of the latest MPTL (the contract's current scope)."""
    if current_mptl is None:
        empty = cell(note="No MPTL for this contract")
        return empty, dict(empty)
    products = _supporting(current_mptl, "products")
    countries = _supporting(current_mptl, "country_territory")
    label = _doc_label(current_mptl)
    return (_products(products["value"], label, True, products.get("evidence")) if _has(products.get("value"))
            else cell(note="The latest MPTL names no product"),
            _countries(countries["value"], label, True, countries.get("evidence")) if _has(countries.get("value"))
            else cell(note="The latest MPTL names no country"))


# The business's required fields (meeting of 27 Nov) plus obligations, shown in the UI "All Fields" tab.
REQUIRED_FIELDS = ["third_party_type", "third_party_category", "country_territory", "nature_of_relationship",
                   "therapeutic_area", "service_line_category", "type_of_document", "main_business_agreement",
                   "organization", "protocol", "effective_date", "products", "active_ingredients",
                   "agreement_title", "contractual_obligations", "safety_reporting_timelines",
                   "termination_conditions", "regulatory_responsibilities", "financial_terms"]


NARRATIVE_FIELDS = {"contractual_obligations", "safety_reporting_timelines", "termination_conditions",
                    "regulatory_responsibilities"}


def required_cells(record):
    cells = {}
    for name in REQUIRED_FIELDS:
        data = _bm(record, name)
        value = data.get("value")
        if _has(value):
            if name in NARRATIVE_FIELDS and isinstance(value, list):
                # Keep the matrix light: full clauses stay in results.json / the Agreement Details tab.
                value = [str(v)[:260] for v in value[:12]]
            display = "; ".join(map(str, value)) if isinstance(value, list) else str(value)
            cells[name] = cell(value, display, _source_label(data.get("source")),
                               data.get("review_status") != "accepted",
                               None if name in NARRATIVE_FIELDS else data.get("evidence"), data.get("note"))
        else:
            cells[name] = cell(note=data.get("note") or "Not found in the agreement")
    return cells


# ------------------------------------------------------------------ matrix

def build_matrix(records):
    by_sha = {}
    for record in records:
        sha = (record.get("processing") or {}).get("content_sha256")
        if sha and (record.get("processing") or {}).get("status") == "processed":
            by_sha.setdefault(sha, record)

    contracts = defaultdict(lambda: defaultdict(list))
    for record in records:
        contract = str(_register(record).get("ContractID") or "").strip()
        if contract:
            contracts[contract][_category(record)].append(record)

    rows = []
    for contract, groups in contracts.items():
        agreements = sorted(groups.get("agreement", []), key=_sort_key, reverse=True)
        if not agreements:
            continue
        for agreement in agreements:
            rows.append(_row(contract, agreement, agreements, groups, by_sha))
    rows.sort(key=lambda r: (r["organization"]["display"].casefold() or "~", r["contract_id"]))
    return rows


def _row(contract, agreement, agreements, groups, by_sha):
    source_record, note = agreement, None
    processing = agreement.get("processing") or {}
    if processing.get("status") == "duplicate_content":
        original = by_sha.get(processing.get("content_sha256"))
        if original is not None:
            source_record = original
            note = f"Identical to {(original.get('file') or {}).get('file_name')}; values taken from it"
    elif processing.get("status") != "processed":
        note = f"Agreement not processed: {processing.get('status')} {processing.get('reason') or ''}".strip()

    mptls = sorted(groups.get("mptl", []), key=_sort_key, reverse=True)
    contact_lists = sorted(groups.get("contact_lists", []), key=_sort_key, reverse=True)
    classtype = reference_data.contract_class(contract, _register(agreement).get("Classtype"))
    from src.extraction.business_metadata import _file_name_partner  # file-name company fallback
    agreement_file = (agreement.get("file") or {}).get("file_name") or ""
    file_partner = _file_name_partner(re.sub(r"\.[A-Za-z0-9]{2,4}$", "", agreement_file))
    siblings = [r for r in mptls + groups.get("supporting", []) + groups.get("summaries", [])
                if (r.get("processing") or {}).get("status") == "processed"]
    scope_docs = scope_documents(_iso((_bm(source_record, "effective_date")).get("value")), siblings)
    current_mptl = current_scope_document(siblings)
    acrds = sorted((r for r in groups.get("supporting", []) if (r.get("classification") or {}).get("family") == "ACRD"),
                   key=_sort_key, reverse=True)

    fields = {
        "organization": organization_cell(source_record, file_partner, contact_lists + mptls),
        "type": type_cell(source_record, classtype),
        "version": version_cell(source_record),
        "effective_date": effective_date_cell(source_record, siblings),
        "products": products_cell(source_record, scope_docs, current_mptl),
        "countries": countries_cell(source_record, scope_docs, contact_lists, acrds, current_mptl),
    }
    products_now, countries_now = current_scope_cells(current_mptl)
    countries_registered, countries_check = registered_countries_cell(contract, source_record, fields["countries"])
    products_registered, products_check = registered_products_cell(contract, source_record, fields["products"])
    other_agreements = [a for a in agreements if a is not agreement]
    return {
        "contract_id": contract,
        "class": classtype,
        "agreement": _document(agreement),
        "mptl": [_document(r) for r in mptls],
        "contact_lists": [_document(r) for r in contact_lists],
        "summaries": [_document(r) for r in sorted(groups.get("summaries", []), key=_sort_key, reverse=True)],
        "supporting": [_document(r) for r in sorted(groups.get("supporting", []) + other_agreements,
                                                    key=_sort_key, reverse=True)],
        "template": (source_record.get("template_match") or {}).get("best_template"),
        "template_status": (source_record.get("template_match") or {}).get("status"),
        "family": (source_record.get("classification") or {}).get("family"),
        "classifier_family": (source_record.get("classification") or {}).get("classifier_family"),
        "class_check": (source_record.get("classification") or {}).get("class_check"),
        "note": note,
        **fields,
        "products_current": products_now,
        "countries_current": countries_now,
        "countries_registered": countries_registered,
        "countries_check": countries_check,
        "products_registered": products_registered,
        "products_check": products_check,
        "registered": _registered_summary(contract, source_record),
        "required": required_cells(source_record),
        "complete": all(_has(fields[name]["value"]) for name in MATRIX_FIELDS),
        "needs_review": sorted(name for name in MATRIX_FIELDS if fields[name]["review"]),
    }


def coverage(rows):
    total = len(rows)
    result = {"agreements": total, "complete_rows": sum(r["complete"] for r in rows), "fields": {}}
    for name in MATRIX_FIELDS:
        filled = sum(_has(r[name]["value"]) for r in rows)
        review = sum(r[name]["review"] for r in rows)
        sources = defaultdict(int)
        for r in rows:
            if _has(r[name]["value"]):
                sources[re.sub(r"[:;].*", "", r[name]["source"] or "").strip().capitalize()] += 1
        result["fields"][name] = {"label": FIELD_LABELS[name], "filled": filled, "missing": total - filled,
                                  "needs_review": review, "accepted": filled - review,
                                  "percent": round(100 * filled / total, 1) if total else 0.0,
                                  "sources": dict(sources)}
    return result


def write_matrix(run_dir, records, run_info=None):
    run_dir = Path(run_dir)
    rows = build_matrix(records)
    payload = {"run": {k: (run_info or {}).get(k) for k in ("started_at_utc", "source", "site_url", "library")},
               "coverage": coverage(rows), "rows": rows}
    (run_dir / "extraction_matrix.json").write_text(json.dumps(payload, indent=1, ensure_ascii=False, default=str),
                                                    encoding="utf-8")
    columns = (["ContractID", "Class", "Agreement", "Agreement URL", "Medicinal Products and Territories List",
                "Contact List", "Supporting Documents", "Summary"] + [FIELD_LABELS[n] for n in MATRIX_FIELDS] +
               [f"{FIELD_LABELS[n]} - source" for n in MATRIX_FIELDS] +
               ["Products (registered)", "Products check", "Countries (registered)", "Countries check",
                "Needs review", "Complete", "Note"])
    with (run_dir / "extraction_matrix.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)

        def names(docs):
            return "; ".join(d["name"] or "" for d in docs)

        for r in rows:
            values = []
            for n in MATRIX_FIELDS:
                value = r[n]["value"]
                values.append("; ".join(map(str, value)) if isinstance(value, list) else (r[n]["display"] or ""))
            documents = [names(r["mptl"]), names(r["contact_lists"]), names(r["supporting"]), names(r["summaries"])]
            writer.writerow([r["contract_id"], r["class"], r["agreement"]["name"], r["agreement"]["url"] or ""]
                            + documents
                            + values + [r[n]["source"] or "" for n in MATRIX_FIELDS]
                            + ["; ".join(r["products_registered"]["value"] or []), r["products_check"]]
                            + ["; ".join(r["countries_registered"]["value"] or []), r["countries_check"]]
                            + ["; ".join(r["needs_review"]), "yes" if r["complete"] else "no", r["note"] or ""])
    return payload


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build the per-agreement data extraction matrix of a run.")
    parser.add_argument("--run", required=True, help="Pipeline run folder")
    args = parser.parse_args(argv)
    data = json.loads((Path(args.run) / "results.json").read_text(encoding="utf-8"))
    payload = write_matrix(args.run, data["documents"], data.get("run"))
    cov = payload["coverage"]
    print(f"Agreements: {cov['agreements']}  complete rows: {cov['complete_rows']}")
    for item in cov["fields"].values():
        print(f"  {item['label']:28} {item['filled']:4}/{cov['agreements']} ({item['percent']}%)  "
              f"review {item['needs_review']:4}  sources {item['sources']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
