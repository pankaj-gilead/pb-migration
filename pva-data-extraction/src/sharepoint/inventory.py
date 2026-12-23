"""SDEA document inventory (Excel) loading, validation and SharePoint resolution.

DocumentType from the inventory is authoritative; it is never inferred from
file names. Classtype and DocumentType cells are XLOOKUP formulas in Sheet1;
their cached values are used. If a cached value is unavailable, the same
lookup is reproduced from the workbook's own Sheet2 (ContractID -> PVA/CTSRP)
and Sheet3 (DocumentTypeID -> DocumentType) tables and flagged.
"""

from collections import Counter, defaultdict
from datetime import datetime

REQUIRED_COLUMNS = (
    "DocumentID", "ContractID", "DocumentTypeID", "Name",
    "CreationDate", "Active", "Classtype", "DocumentType",
)
VALID_DOCUMENT_TYPES = ("Agreement", "Summary", "Contact List", "Medicinal Product")

RESOLVED = "RESOLVED"
DOCUMENT_NOT_FOUND = "DOCUMENT_NOT_FOUND"
AMBIGUOUS_MATCH = "AMBIGUOUS_MATCH"
MISSING_FILENAME = "MISSING_FILENAME"
INVALID_DOCUMENT_TYPE = "INVALID_DOCUMENT_TYPE"
DUPLICATE_DOCUMENT_ID = "DUPLICATE_DOCUMENT_ID"
MATCH_METHOD = "exact_documentid_prefixed_filename"
MATCH_METHOD_NAME_MISSING = "exact_documentid_prefix_with_empty_inventory_name"


class InventoryError(ValueError):
    pass


def _clean(value):
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def _int(value):
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _lookup_table(workbook, sheet, key_col, value_col):
    if sheet not in workbook.sheetnames:
        return {}
    rows = workbook[sheet].iter_rows(values_only=True)
    # Header rows (if any) drop out because their key is not an integer.
    return {
        _int(row[key_col]): _clean(row[value_col])
        for row in rows
        if row and len(row) > max(key_col, value_col) and _int(row[key_col]) is not None
    }


def load_inventory(source, sheet="Sheet1"):
    """Return (records, issues). `source` is a path or binary file-like object."""
    import openpyxl

    workbook = openpyxl.load_workbook(source, read_only=True, data_only=True)
    try:
        if sheet not in workbook.sheetnames:
            raise InventoryError(f"Worksheet {sheet!r} not found")
        rows = workbook[sheet].iter_rows(values_only=True)
        header = [_clean(h) for h in next(rows, ())]
        missing = [c for c in REQUIRED_COLUMNS if c not in header]
        if missing:
            raise InventoryError("Inventory missing required columns: " + ", ".join(missing))
        index = {name: header.index(name) for name in REQUIRED_COLUMNS}
        class_lookup = _lookup_table(workbook, "Sheet2", 0, 2)
        type_lookup = _lookup_table(workbook, "Sheet3", 0, 1)
        raw = [row for row in rows if row and any(v not in (None, "") for v in row)]
    finally:
        workbook.close()

    records = []
    for row_number, row in enumerate(raw, start=2):
        get = lambda col: _clean(row[index[col]]) if index[col] < len(row) else None  # noqa: E731
        flags = []
        classtype = get("Classtype")
        document_type = get("DocumentType")
        contract_id = _int(get("ContractID"))
        type_id = _int(get("DocumentTypeID"))
        if classtype in (None, "not found") or str(classtype).startswith("="):
            looked_up = class_lookup.get(contract_id)
            classtype = looked_up
            flags.append("CLASSTYPE_FROM_WORKBOOK_LOOKUP" if looked_up else "CLASSTYPE_UNRESOLVED")
        if document_type in (None, "not found") or str(document_type).startswith("="):
            looked_up = type_lookup.get(type_id)
            document_type = looked_up
            flags.append("DOCUMENT_TYPE_FROM_WORKBOOK_LOOKUP" if looked_up else "DOCUMENT_TYPE_UNRESOLVED")
        created = get("CreationDate")
        raw_name = row[index["Name"]] if index["Name"] < len(row) else None
        # Names are matched exactly (SharePoint keeps leading spaces), so the
        # raw value is kept; whitespace-only names count as missing.
        name = None if raw_name is None or not str(raw_name).strip() else str(raw_name)
        records.append({
            "row": row_number,
            "document_id": _int(get("DocumentID")),
            "contract_id": contract_id,
            "document_type_id": type_id,
            "name": name,
            "creation_date": created.isoformat() if isinstance(created, datetime) else created,
            "active": _int(get("Active")),
            "classtype": classtype,
            "document_type": document_type,
            "flags": flags,
        })

    issues = []
    id_counts = Counter(r["document_id"] for r in records)
    name_counts = Counter(r["name"].strip().casefold() for r in records if r["name"])
    for record in records:
        if record["document_id"] is None:
            record["flags"].append("MISSING_DOCUMENT_ID")
        elif id_counts[record["document_id"]] > 1:
            record["flags"].append(DUPLICATE_DOCUMENT_ID)
        if not record["name"]:
            record["flags"].append(MISSING_FILENAME)
        elif name_counts[record["name"].strip().casefold()] > 1:
            record["flags"].append("DUPLICATE_FILENAME")
        if record["document_type"] not in VALID_DOCUMENT_TYPES:
            record["flags"].append(INVALID_DOCUMENT_TYPE)
        if record["active"] != 1:
            record["flags"].append("INACTIVE")
        for flag in record["flags"]:
            issues.append({"row": record["row"], "document_id": record["document_id"], "issue": flag})
    return records, issues


def eligible(record):
    """Active records with a unique DocumentID and a valid DocumentType."""
    return (
        record["active"] == 1
        and record["document_id"] is not None
        and DUPLICATE_DOCUMENT_ID not in record["flags"]
        and INVALID_DOCUMENT_TYPE not in record["flags"]
    )


def build_file_index(files):
    by_name = defaultdict(list)
    by_prefix = defaultdict(list)
    for item in files:
        name = item.get("name") or ""
        by_name[name.casefold()].append(item)
        prefix = name.split("_", 1)[0]
        if prefix.isdigit():
            by_prefix[int(prefix)].append(item)
    return by_name, by_prefix


def resolve_record(record, index):
    """Resolve one inventory record to exactly one SharePoint file.

    Library files are named "<DocumentID>_<Name>". A record resolves only when
    exactly one file has that exact name (case-insensitive). Files sharing only
    the DocumentID prefix are reported as review information, never selected.
    """
    by_name, by_prefix = index
    prefix_names = sorted(f["name"] for f in by_prefix.get(record["document_id"], []))
    if not record["name"]:
        # The library names files "<DocumentID>_<Name>", so a record without a
        # Name corresponds to a file named exactly "<DocumentID>_" if one exists.
        bare = by_name.get(f"{record['document_id']}_".casefold(), [])
        if len(bare) == 1:
            return {"status": RESOLVED, "file": bare[0], "match_method": MATCH_METHOD_NAME_MISSING,
                    "candidates": []}
        return {"status": MISSING_FILENAME, "file": None, "match_method": None,
                "candidates": prefix_names[:5]}
    expected = f"{record['document_id']}_{record['name']}".casefold()
    matches = by_name.get(expected, [])
    if len(matches) == 1:
        return {"status": RESOLVED, "file": matches[0], "match_method": MATCH_METHOD,
                "candidates": []}
    if len(matches) > 1:
        return {"status": AMBIGUOUS_MATCH, "file": None, "match_method": MATCH_METHOD,
                "candidates": sorted(f"{f['folder']}/{f['name']}" for f in matches)[:5]}
    return {"status": DOCUMENT_NOT_FOUND, "file": None, "match_method": MATCH_METHOD,
            "candidates": prefix_names[:5]}
