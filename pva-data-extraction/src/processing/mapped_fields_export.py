"""Export the mapped fields for every PDF in one or more folders.

Columns (same order as the mapping sheet):
    ContractID, DocumentTypeID, Name, Classtype, DocumentType, OrganizationName, TypeName,
    ProtocolNumber, Study Title, StudyName, Product Name, Contract ID, Country

Register fields come from the register workbook:
    Sheet1 - DocumentID, ContractID, DocumentTypeID, Name
    Sheet2 - ContractID -> ClassID (1 = PVA, 2 = CTSRP)
    Sheet3 - DocumentTypeID -> DocumentType (1 Agreement, 2 Summary, 3 Contact List, 4 Medicinal Product)

Contract fields come from the PDF text, using the same parser, Windows OCR, classifier and
business-metadata rules as the document pipeline. Documents with no register row get
Classtype / DocumentType / DocumentTypeID inferred from the document family and are marked.

Run from the pva-data-extraction folder:
    python -m src.processing.mapped_fields_export --path <folder> [--path <folder2>] \
        --register <register.xlsx> [--no-ocr] [--output <csv>]
"""

import argparse
import csv
import re
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, Iterator

import openpyxl

from config import settings
from src.extraction import reference_data
from src.extraction.business_metadata import extract_business_metadata, fix_ocr_digits
from src.extraction.metadata_extractor import extract_metadata_from_text
from src.ingestion.local_source import iter_local_documents
from src.template_matching.template_match_service import classify
from src.utils.content_parser import STATUS_OK, parse_content
from src.utils.text_normalize import normalize_text

MAPPED_COLUMNS = ["ContractID", "DocumentTypeID", "Name", "Classtype", "DocumentType", "OrganizationName",
                  "TypeName", "ProtocolNumber", "Study Title", "StudyName", "Product Name", "Contract ID",
                  "Country"]
DETAIL_COLUMNS = ["DocumentID", "File", "Family", "Status", "Text Method", "Register Match",
                  "Product Name (registered)", "Product Name (registered, found in PDF)",
                  "Product Name (registered, not in PDF)",
                  "Country (registered)", "Country (registered, found in PDF)", "Country (registered, not in PDF)",
                  "Notes"]

CLASS_BY_ID: dict[Any, str] = {1: "PVA", 2: "CTSRP"}
# The mapping sheet uses 0 for protocol / study fields that do not apply to PVA documents.
NOT_APPLICABLE = "0"

FAMILY_DOCUMENT_TYPE = {
    "PVA_AGREEMENT": "Agreement", "SDEA_AGREEMENT": "Agreement", "CTSRP_AGREEMENT": "Agreement",
    "AGREEMENT_SUMMARY": "Summary", "PVA_NOTIFICATION": "Summary",
    "PVA_CONTACT_LIST": "Contact List", "SDEA_CONTACT_LIST": "Contact List", "CTSRP_CONTACT_LIST": "Contact List",
    "MPTL": "Medicinal Product",
}
# Third-party type -> TypeName used in the mapping sheet, by contract class.
TYPE_NAME_CTSRP = {
    "Contract Research Organization (CRO)": "CRO (Safety Reporting Procedure)",
    "Co-Development / Collaboration Partner": "Collaborative Study",
    "Licensee": "Co-Licensee CTA",
}
STUDY_TITLE_LABELS = ["Study Title", "Protocol Title", "Title of Study"]
# Free-text protocol titles usually start with "A Phase ...", "A Randomized ...", "An Open-label ...".
TITLE_PATTERN = re.compile(r"\b(?:A|An)\s+(?i:Phase|Randomi[sz]ed|Open|Multi|Double|Prospective|Non|Long|"
                           r"Single|Observational)\b[^\r\n]{20,250}")
# OCR reads "Inc" as "lnc" in company names.
OCR_COMPANY_FIXES = [(re.compile(r"\blnc\b"), "Inc")]
MISSING_CHECK = ["OrganizationName", "TypeName", "Product Name", "Country"]
PROTOCOL_PREFIX = re.compile(r"^\s*(\d+)[_ ]")


def _squash(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _as_items(value):
    """Return a list of clean strings from a field value (list or ';' separated text)."""
    if value in (None, "", []):
        return []
    raw = value if isinstance(value, (list, tuple)) else str(value).split(";")
    return list(dict.fromkeys(_squash(item) for item in raw if _squash(item)))


def _join(value, separator):
    return separator.join(_as_items(value))


def _field_value(fields, key):
    return (fields.get(key) or {}).get("value")


def _review_keys(fields, keys):
    return [key for key in keys if (fields.get(key) or {}).get("review_status") == "review_required"]


def load_register(path):
    """Return (documents, contract_class, document_types) from the register workbook."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)

    def rows(sheet) -> Iterator[dict[str, Any]]:
        iterator = wb[sheet].iter_rows(values_only=True)
        header = [_squash(h) for h in next(iterator)]
        for values in iterator:
            if any(v not in (None, "") for v in values):
                yield dict(zip(header, values))

    documents = {}
    for row in rows("Sheet1"):
        if row.get("DocumentID") is not None:
            documents[int(row["DocumentID"])] = {"ContractID": row.get("ContractID"),
                                                 "DocumentTypeID": row.get("DocumentTypeID"),
                                                 "Name": _squash(row.get("Name"))}
    contract_class = {}
    for row in rows("Sheet2"):
        if row.get("ContractID") is not None:
            contract_class[row["ContractID"]] = CLASS_BY_ID.get(row.get("ClassID"))
    document_types = {}
    for row in rows("Sheet3"):
        if row.get("DocumentTypeID") is not None:
            document_types[row["DocumentTypeID"]] = _squash(row.get("DocumentType"))
    wb.close()
    return documents, contract_class, document_types


def _document_id(file_name):
    match = PROTOCOL_PREFIX.match(file_name)
    return int(match.group(1)) if match else None


def _labelled_value(text, labels):
    for label in labels:
        match = re.search(r"(?im)^\s*" + re.escape(label) + r"\s*[:\-]\s*([^\r\n]{3,250})", text)
        if match:
            return _squash(match.group(1))
    return None


def _study_title(text):
    labelled = _labelled_value(text, STUDY_TITLE_LABELS)
    if labelled:
        return labelled, "labelled"
    match = TITLE_PATTERN.search(text)
    return (_squash(match.group(0)), "title phrase") if match else (None, None)


def _study_name(text, organizations):
    if re.search(r"(?i)investigator[- ]sponsored", text):
        return "Investigator Sponsored"
    if re.search(r"(?i)compassionate use", text):
        return "Compassionate Use"
    if re.search(r"(?i)collaborative (?:study|trial)", text):
        return "Collaborative"
    if any("gilead" in org.lower() for org in organizations) or re.search(r"(?i)gilead", text):
        return "Gilead Sponsored"
    return None


def _type_name(third_party_type, contract_class):
    if not third_party_type:
        return None
    if contract_class == "CTSRP":
        return TYPE_NAME_CTSRP.get(third_party_type, third_party_type)
    if third_party_type == "Distributor":
        return "Distributor (PVA)"
    return "Partner (PVA)"


def _fallback_class(family):
    return "CTSRP" if family and family.startswith("CTSRP") else "PVA"


def _fallback_document_type(family, document_types):
    name = FAMILY_DOCUMENT_TYPE.get(family)
    if not name:
        return None, None
    reverse = {value: key for key, value in document_types.items()}
    return name, reverse.get(name)


def build_row(doc, ocr_engine, documents, contract_class, document_types):
    """Return one output row for a document. Never raises; problems are recorded in Status/Notes."""
    file_name = doc.file_name
    document_id = _document_id(file_name)
    register = documents.get(document_id) if document_id is not None else None
    notes = []
    row: dict[str, Any] = {column: "" for column in MAPPED_COLUMNS + DETAIL_COLUMNS}
    row.update({"DocumentID": document_id or "", "File": file_name,
                "Register Match": "yes" if register else "no", "Name": file_name})
    if register:
        row["ContractID"] = register["ContractID"]
        row["Contract ID"] = register["ContractID"]
        row["DocumentTypeID"] = register["DocumentTypeID"]
        row["Name"] = register["Name"] or file_name
        row["Classtype"] = (contract_class.get(register["ContractID"])
                            or reference_data.contract_class(register["ContractID"]) or "")
        row["DocumentType"] = document_types.get(register["DocumentTypeID"], "")
        if not row["Classtype"]:
            notes.append("contract not in Sheet2 or the contract class list")
    else:
        notes.append("no row in register")

    extension = (doc.extension or "").lower()
    if extension != ".pdf":
        row["Status"] = "not_pdf"
        notes.append(f"skipped: {extension or 'no extension'}")
        row["Notes"] = "; ".join(notes)
        return row
    try:
        data = doc.load_content()
    except Exception as exc:  # noqa: BLE001 - reported per file, the export continues
        row["Status"] = "read_error"
        notes.append(str(exc)[:200])
        row["Notes"] = "; ".join(notes)
        return row
    if not data:
        row["Status"] = "empty_file"
        notes.append("file is empty (0 bytes)")
        row["Notes"] = "; ".join(notes)
        return row

    parsed = parse_content(data, extension, ocr_engine=ocr_engine)
    del data
    if parsed.status != STATUS_OK:
        row["Status"] = parsed.status
        notes.append(parsed.reason or "no text")
        row["Notes"] = "; ".join(notes)
        return row
    row["Text Method"] = "Windows OCR" if parsed.ocr_used else "embedded text"
    if parsed.ocr_used:
        fixed = fix_ocr_digits(parsed.extraction_text)
        parsed.extraction_text = parsed.classification_text = parsed.matching_text = fixed
    parsed.extraction_text = normalize_text(parsed.extraction_text)
    parsed.classification_text = normalize_text(parsed.classification_text)

    try:
        summary, raw_classification = classify(parsed, file_name, contract_class=row["Classtype"] or None)
        family = summary.get("family")
        legacy = extract_metadata_from_text(parsed.extraction_text, raw_classification, is_docx=False)
        fields = extract_business_metadata(parsed.extraction_text, file_name, raw_classification,
                                           legacy_metadata=legacy, ocr=parsed.ocr_used,
                                           contract_id=register["ContractID"] if register else None)
    except Exception as exc:  # noqa: BLE001
        row["Status"] = "error"
        notes.append(f"{type(exc).__name__}: {str(exc)[:200]}")
        row["Notes"] = "; ".join(notes)
        return row
    row["Family"] = family or ""

    # Register gaps are filled from the document family, and flagged.
    if not row["Classtype"]:
        row["Classtype"] = _fallback_class(family)
        notes.append("Classtype inferred from family")
    if not row["DocumentType"]:
        name, type_id = _fallback_document_type(family, document_types)
        row["DocumentType"] = name or ""
        if not row["DocumentTypeID"] and type_id is not None:
            row["DocumentTypeID"] = type_id
        notes.append("DocumentType inferred from family")

    contract_class_value = row["Classtype"]
    organizations = _as_items(_field_value(fields, "organization"))
    third_party = _field_value(fields, "third_party_name") or next(
        (org for org in organizations if "gilead" not in org.lower()), None)
    row["OrganizationName"] = _squash(third_party) if third_party else ""
    if parsed.ocr_used:
        for pattern, replacement in OCR_COMPANY_FIXES:
            row["OrganizationName"] = pattern.sub(replacement, row["OrganizationName"])
    row["TypeName"] = _type_name(_field_value(fields, "third_party_type"), contract_class_value) or ""

    if contract_class_value == "CTSRP":
        protocols = _as_items(_field_value(fields, "protocol"))
        row["ProtocolNumber"] = protocols[0] if protocols else ""
        title, title_method = _study_title(parsed.extraction_text)
        row["Study Title"] = title or ""
        if title_method == "title phrase":
            notes.append("Study Title from title phrase")
        row["StudyName"] = _study_name(parsed.extraction_text, organizations) or ""
    else:
        row["ProtocolNumber"] = NOT_APPLICABLE
        row["Study Title"] = NOT_APPLICABLE
        row["StudyName"] = NOT_APPLICABLE

    row["Product Name"] = ", ".join(reference_data.product_display(p)
                                    for p in _as_items(_field_value(fields, "products")))
    row["Country"] = _join(_field_value(fields, "country_territory"), ", ")
    check = (fields.get("country_territory") or {}).get("register_check") or {}
    row["Country (registered)"] = ", ".join(check.get("registered") or [])
    row["Country (registered, found in PDF)"] = ", ".join(
        dict.fromkeys((check.get("found_in_document") or []) + (check.get("found_in_file_name") or [])))
    row["Country (registered, not in PDF)"] = ", ".join(check.get("not_found") or [])
    pcheck = (fields.get("products") or {}).get("register_check") or {}
    row["Product Name (registered)"] = ", ".join(pcheck.get("registered") or [])
    row["Product Name (registered, found in PDF)"] = ", ".join(
        dict.fromkeys((pcheck.get("found_in_document") or []) + (pcheck.get("found_in_file_name") or [])))
    row["Product Name (registered, not in PDF)"] = ", ".join(pcheck.get("not_found") or [])

    review = _review_keys(fields, ["organization", "third_party_name", "third_party_type", "protocol",
                                   "products", "country_territory"])
    if review:
        notes.append("review: " + ", ".join(review))
    missing = [column for column in MISSING_CHECK if not row[column]]
    if contract_class_value == "CTSRP" and not row["Study Title"]:
        missing.append("Study Title")
    if missing:
        notes.append("missing: " + ", ".join(missing))
    row["Status"] = "ocr_processed" if parsed.ocr_used else "processed"
    row["Notes"] = "; ".join(notes)
    return row


def _iter_pdfs(folders):
    for folder in folders:
        for doc in iter_local_documents(folder, recursive=True):
            yield doc


def export(folders, register_path, output_csv, ocr_enabled):
    documents, contract_class, document_types = load_register(register_path)
    ocr_engine = None
    if ocr_enabled:
        from src.utils import windows_ocr
        if windows_ocr.is_available():
            ocr_engine = partial(windows_ocr.ocr_pdf_pages, dpi=settings.OCR_DPI)
        else:
            print("OCR requested but Windows OCR is not available; scanned PDFs will not be read.")

    rows = [build_row(doc, ocr_engine, documents, contract_class, document_types)
            for doc in _iter_pdfs(folders)]

    output_csv = Path(output_csv)
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    with output_csv.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=MAPPED_COLUMNS + DETAIL_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return rows, output_csv


def print_summary(rows, output_csv):
    statuses = {}
    for row in rows:
        statuses[row["Status"]] = statuses.get(row["Status"], 0) + 1
    print(f"\nDocuments: {len(rows)}")
    for status, count in sorted(statuses.items()):
        print(f"  {status}: {count}")
    print("\nFilled per mapped column:")
    for column in MAPPED_COLUMNS:
        filled = sum(1 for row in rows if str(row.get(column) or "").strip())
        print(f"  {column}: {filled}/{len(rows)}")
    not_read = [row for row in rows if row["Status"] not in ("processed", "ocr_processed")]
    if not_read:
        print("\nNot read (fix or replace these files):")
        for row in not_read:
            print(f"  {row['File']}: {row['Status']} - {row['Notes']}")
    print(f"\nCSV: {output_csv}")


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--path", action="append", required=True,
                        help="Folder with PDFs (repeat for several folders)")
    parser.add_argument("--register", required=True, help="Register workbook (.xlsx) with Sheet1-Sheet3")
    parser.add_argument("--output", help="Output CSV (default: output/mapped_fields/mapped_fields_<time>.csv)")
    parser.add_argument("--no-ocr", action="store_true", help="Do not run Windows OCR on scanned PDFs")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output = args.output or f"output/mapped_fields/mapped_fields_{stamp}.csv"
    ocr_enabled = settings.OCR_ENABLED and not args.no_ocr
    rows, output_csv = export(args.path, args.register, output, ocr_enabled)
    print_summary(rows, output_csv)


if __name__ == "__main__":
    main()
