"""Register matching (ported from the validator's match_excel_sharepoint.py). Synthetic data only."""

from src.ingestion.document_register import (RegisterIndex, compare_document_type, load_register,
                                             match_register, normalize_id)
from tests.conftest import make_xlsx

REGISTER = [
    {"DocumentID": 101, "ContractID": 7, "Name": "Acme SDEA.pdf", "DocumentType": "Agreement", "_row": 2},
    {"DocumentID": "102.0", "ContractID": 7, "Name": "Acme Summary.pdf", "DocumentType": "Summary", "_row": 3},
    {"DocumentID": 103, "ContractID": 8, "Name": "Old name.pdf", "DocumentType": "Contact List", "_row": 4},
    {"DocumentID": 104, "ContractID": 9, "Name": "Gone.pdf", "DocumentType": "Agreement", "_row": 5},
    {"DocumentID": 105, "ContractID": 9, "Name": "Twice.pdf", "DocumentType": "Agreement", "_row": 6},
    {"DocumentID": None, "ContractID": 9, "Name": "No id.pdf", "DocumentType": "Agreement", "_row": 7},
]
FILES = [
    {"file_name": "101_Acme SDEA.pdf", "path": "/lib/101_Acme SDEA.pdf"},
    {"file_name": "101_Acme SDEA.pdf", "path": "/lib/101_Acme SDEA.pdf"},          # duplicate listing
    {"file_name": "102_Acme Summary.pdf", "path": "/lib/102_Acme Summary.pdf"},
    {"file_name": "103_New name.pdf", "path": "/lib/103_New name.pdf"},
    {"file_name": "105_Twice.pdf", "path": "/lib/a/105_Twice.pdf"},
    {"file_name": "105_Twice.pdf", "path": "/lib/b/105_Twice.pdf"},
    {"file_name": "999_Extra.pdf", "path": "/lib/999_Extra.pdf"},
    {"file_name": "readme.txt", "path": "/lib/readme.txt"},
]


def test_match_statuses_match_validator_rules():
    results, unregistered, summary = match_register(REGISTER, FILES)
    status = {r["register_row"]: r["status"] for r in results}
    assert status == {2: "MATCHED", 3: "MATCHED", 4: "REVIEW_NAME", 5: "MISSING", 6: "AMBIGUOUS", 7: "MISSING_ID"}
    assert results[0]["file_path"] == "/lib/101_Acme SDEA.pdf" and results[1]["document_id"] == "102"
    assert summary["files"] == 7  # duplicate path counted once
    assert {u["file_name"]: u["reason"] for u in unregistered} == {
        "999_Extra.pdf": "DocumentID not in register", "readme.txt": "No DocumentID prefix"}


def test_load_xlsx_register_and_lookup(tmp_path):
    path = tmp_path / "register.xlsx"
    path.write_bytes(make_xlsx([["DocumentID", "ContractID", "Name", "DocumentType"],
                                [101, 7, "Acme SDEA.pdf", "Agreement"], [None, None, None, None]], title="Sheet1"))
    rows = load_register(path)
    assert len(rows) == 1 and rows[0]["_row"] == 2
    index = RegisterIndex(rows)
    assert index.lookup("101_Acme SDEA.pdf")["status"] == "MATCHED"
    assert index.lookup("101_Renamed.pdf")["status"] == "REVIEW_NAME"
    assert index.lookup("555_x.pdf")["status"] == "NOT_IN_REGISTER"
    assert index.lookup("x.pdf")["status"] == "NO_DOCUMENT_ID_IN_FILE_NAME"
    assert normalize_id(101.0) == "101"


def test_register_document_type_comparison():
    assert compare_document_type("Agreement", "PVA_AGREEMENT", "Safety Data Exchange Agreement") == "consistent"
    assert compare_document_type("Summary", "PVA_AGREEMENT", "Agreement Summary") == "consistent"
    assert compare_document_type("Summary", "PVA_AGREEMENT", "Safety Data Exchange Agreement") == "mismatch"
    assert compare_document_type("Summary", "PVA_NOTIFICATION", "PVA Notification") == "consistent"
    assert compare_document_type("Summary", "PVA_AGREEMENT", "Termination Document") == "consistent"
    assert compare_document_type("Agreement", "PVA_AGREEMENT", "Termination Document") == "consistent"
    assert compare_document_type("Medicinal Product", "PVA_AGREEMENT", "Pharmacovigilance Agreement") == "mismatch"
    assert compare_document_type("Contact List", "SDEA_CONTACT_LIST", "Contact List") == "consistent"
    assert compare_document_type("Agreement", "SDEA_CONTACT_LIST", "Contact List") == "mismatch"
    assert compare_document_type("Agreement", None, None) == "not_comparable"
