"""Document register (e.g. document_register.xlsx) matched to source files.

Adapted from sharepoint-access-validator/src/match_excel_sharepoint.py:
- register rows are keyed by DocumentID;
- SharePoint files are named "<DocumentID>_<name>", so the numeric prefix links them;
- statuses: MATCHED, REVIEW_NAME (ID found, name differs), MISSING, MISSING_ID, AMBIGUOUS.

Added here: CSV registers, files that are NOT_IN_REGISTER, and a comparison of the
register's DocumentType with the pipeline's own classification.
The register is business data; keep it outside the repository.
"""

import csv
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

REQUIRED_COLUMNS = {"DocumentID", "Name"}
FILE_ID_PATTERN = re.compile(r"^(\d+)_")


def _text(value):
    return str(value).strip() if value is not None else ""


def normalize_id(value):
    value = _text(value)
    return value[:-2] if re.fullmatch(r"\d+\.0", value) else value


def normalize_name(value):
    return re.sub(r"\s+", " ", _text(value)).casefold()


def _serializable(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def load_register(path, sheet=None):
    """Return a list of dicts (one per non-empty row) with `_row` = spreadsheet row number."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Register not found: {path}")
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            headers = reader.fieldnames or []
            rows = [dict(row, _row=n) for n, row in enumerate(reader, start=2) if any(_text(v) for v in row.values())]
    else:
        from openpyxl import load_workbook
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            if sheet:
                worksheet = workbook[sheet]
            else:
                worksheet = workbook["Sheet1"] if "Sheet1" in workbook.sheetnames else workbook.active
            if worksheet is None:
                raise ValueError(f"{path}: workbook has no active sheet")
            values = worksheet.iter_rows(values_only=True)
            headers = [_text(h) for h in next(values, [])]
            rows = []
            for number, row in enumerate(values, start=2):
                if not any(_text(v) for v in row):
                    continue
                record = {h: _serializable(v) for h, v in zip(headers, row) if h}
                record["_row"] = number
                rows.append(record)
        finally:
            workbook.close()
    missing = REQUIRED_COLUMNS - set(headers)
    if missing:
        raise ValueError(f"Register must contain columns: {', '.join(sorted(missing))}")
    return rows


def file_document_id(file_name):
    match = FILE_ID_PATTERN.match(_text(file_name))
    return match.group(1) if match else None


def index_files(files):
    """files: iterable of dicts with at least file_name and a path/url key. Deduplicated by path."""
    by_id, seen = defaultdict(list), set()
    for item in files:
        key = _text(item.get("path") or item.get("file_name")).casefold()
        if not key or key in seen:
            continue
        seen.add(key)
        doc_id = file_document_id(item.get("file_name"))
        if doc_id:
            by_id[doc_id].append(item)
    return by_id, len(seen)


def match_register(register_rows, files):
    """Return (results, unregistered_files, summary)."""
    files = list(files)
    by_id, file_count = index_files(files)
    results, used_ids = [], set()
    for row in register_rows:
        doc_id = normalize_id(row.get("DocumentID"))
        name = _text(row.get("Name"))
        candidates = by_id.get(doc_id, []) if doc_id else []
        selected = None
        if not doc_id:
            status = "MISSING_ID"
        elif not candidates:
            status = "MISSING"
        elif len(candidates) > 1:
            status = "AMBIGUOUS"
        else:
            selected = candidates[0]
            actual = _text(selected.get("file_name"))
            without_prefix = FILE_ID_PATTERN.sub("", actual, count=1)
            status = "MATCHED" if normalize_name(name) in (normalize_name(actual), normalize_name(without_prefix)) \
                else "REVIEW_NAME"
        if doc_id:
            used_ids.add(doc_id)
        results.append({
            "register_row": row.get("_row"),
            "document_id": doc_id,
            "contract_id": normalize_id(row.get("ContractID")),
            "register_name": name,
            "register_document_type": _text(row.get("DocumentType")),
            "status": status,
            "candidate_count": len(candidates),
            "file_name": _text(selected.get("file_name")) if selected else "",
            "file_path": _text(selected.get("path")) if selected else "",
            "file_url": _text(selected.get("url")) if selected else "",
        })

    unregistered = []
    for item in files:
        doc_id = file_document_id(item.get("file_name"))
        if doc_id not in used_ids:
            unregistered.append({"file_name": _text(item.get("file_name")), "file_path": _text(item.get("path")),
                                 "file_url": _text(item.get("url")),
                                 "reason": "No DocumentID prefix" if doc_id is None else "DocumentID not in register"})

    counts = Counter(r["status"] for r in results)
    summary: dict[str, Any] = {
        "register_rows": len(register_rows), "files": file_count, "not_in_register": len(unregistered),
        **{s: counts.get(s, 0) for s in ("MATCHED", "REVIEW_NAME", "MISSING", "MISSING_ID", "AMBIGUOUS")}}
    return results, unregistered, summary


class RegisterIndex:
    """Lookup of register rows by DocumentID, for enriching pipeline documents.

    Identity: when `id_field` names a SharePoint column holding the DocumentID (read with
    --include-fields), that value is the primary key and the "<DocumentID>_" file-name prefix
    is the fallback. A disagreement between the two is reported as ID_CONFLICT, so a renamed
    file can never silently attach the wrong register row.
    """

    def __init__(self, register_rows):
        self.by_id = {}
        self.duplicates = set()
        for row in register_rows:
            doc_id = normalize_id(row.get("DocumentID"))
            if not doc_id:
                continue
            if doc_id in self.by_id:
                self.duplicates.add(doc_id)
            self.by_id[doc_id] = row

    @staticmethod
    def metadata_document_id(source_metadata, id_field):
        if not id_field:
            return None
        columns = (source_metadata or {}).get("custom_columns") or {}
        value = columns.get(id_field)
        if isinstance(value, dict):  # Lookup columns come back as {"Title": ...} or {"LookupValue": ...}.
            value = value.get("LookupValue") or value.get("Title")
        value = normalize_id(value)
        return value or None

    def lookup(self, file_name, source_metadata=None, id_field=""):
        prefix_id = file_document_id(file_name)
        metadata_id = self.metadata_document_id(source_metadata, id_field)
        if metadata_id and prefix_id and metadata_id != prefix_id:
            return {"status": "ID_CONFLICT", "document_id": metadata_id, "match_basis": "conflict",
                    "file_name_document_id": prefix_id,
                    "note": f"Column {id_field} says {metadata_id}, file name prefix says {prefix_id}"}
        doc_id = metadata_id or prefix_id
        basis = "metadata_field" if metadata_id else "file_name_prefix"
        if doc_id is None:
            return {"status": "NO_DOCUMENT_ID_IN_FILE_NAME", "match_basis": None}
        if doc_id in self.duplicates:
            return {"status": "AMBIGUOUS", "document_id": doc_id, "match_basis": basis}
        row = self.by_id.get(doc_id)
        if row is None:
            return {"status": "NOT_IN_REGISTER", "document_id": doc_id, "match_basis": basis}
        record = {k: v for k, v in row.items() if not k.startswith("_")}
        name_matches = normalize_name(row.get("Name")) in (
            normalize_name(file_name), normalize_name(FILE_ID_PATTERN.sub("", _text(file_name), count=1)))
        return {"status": "MATCHED" if name_matches else "REVIEW_NAME", "document_id": doc_id,
                "match_basis": basis, "register_row": row.get("_row"), "record": record}


def compare_document_type(register_type, family, type_of_document):
    """Compare the register's DocumentType with the pipeline's classification.

    Returns consistent | mismatch | not_comparable. The register is treated as
    reference data, not proof; mismatches need review.
    """
    register_type = _text(register_type).casefold()
    family = family or ""
    type_of_document = type_of_document or ""
    is_contact_list = family.endswith("_CONTACT_LIST") or type_of_document == "Contact List"
    # In the SDEA register, "Summary" also covers supporting documents: e-mail notifications,
    # memos to file, letters of intent, ACRDs and termination letters, not only agreement summaries.
    # Termination letters are registered inconsistently (as "Agreement" or "Summary"), so either label is accepted.
    is_termination = type_of_document == "Termination Document"
    is_supporting = (type_of_document in ("Agreement Summary", "Termination Document", "PVA Notification",
                                          "Internal Memo", "Letter of Intent",
                                          "Allocated Country Responsibility Document")
                     or family in ("PVA_NOTIFICATION", "CTSRP_CHECKLIST", "AGREEMENT_SUMMARY", "INTERNAL_MEMO",
                                   "LETTER_OF_INTENT", "ACRD"))
    expectations = {
        "contact list": is_contact_list,
        "summary": is_supporting,
        "agreement": is_termination or (bool(family) and not is_contact_list and not is_supporting
                                        and family != "MPTL"),
        "medicinal product": family == "MPTL",
    }
    if register_type not in expectations or not (family or type_of_document):
        return "not_comparable"
    return "consistent" if expectations[register_type] else "mismatch"
