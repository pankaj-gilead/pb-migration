from src.utils.content_parser import parse_content
from tests.conftest import make_blank_pdf, make_docx, make_text_pdf, make_xlsx

LONG_LINES = [f"Clause {i}: The parties shall exchange safety information within 15 calendar days."
              for i in range(20)]


def test_text_pdf_is_parsed_with_page_information():
    parsed = parse_content(make_text_pdf(["PHARMACOVIGILANCE AGREEMENT"] + LONG_LINES), ".pdf")
    assert parsed.status == "parsed"
    assert "PHARMACOVIGILANCE AGREEMENT" in parsed.extraction_text
    assert parsed.details["page_count"] == 1 and parsed.details["text_pages"] == 1


def test_scanned_pdf_is_marked_ocr_required():
    parsed = parse_content(make_blank_pdf(), ".pdf")
    assert parsed.status == "ocr_required"
    assert parsed.details["text_pages"] == 0


def test_short_pdf_text_uses_existing_insufficient_text_threshold():
    assert parse_content(make_text_pdf(["Short text only"]), ".pdf").status == "insufficient_text"


def test_docx_text_variants_match_existing_helpers(tmp_path):
    from src.extraction.metadata_extractor import get_document_text as extraction_text
    from src.template_matching.rule_based_family_matcher import get_document_text as classification_text

    data = make_docx(["CTSRP Contact List", "Body paragraph"], table_rows=[["Name", "Role"], ["A", ""]],
                     heading="Introduction")
    path = tmp_path / "sample.docx"
    path.write_bytes(data)
    parsed = parse_content(data, ".docx")
    assert parsed.status == "parsed"
    assert parsed.extraction_text == extraction_text(str(path))
    assert parsed.classification_text == classification_text(str(path))
    assert parsed.title_hint == "Introduction"
    assert parsed.tables == [[["Name", "Role"], ["A", ""]]]


def test_xlsx_txt_and_csv():
    xlsx = parse_content(make_xlsx([["Role", "Email"], ["QPPV", "qppv@example.com"]]), ".xlsx")
    assert xlsx.status == "parsed" and "QPPV | qppv@example.com" in xlsx.extraction_text
    txt = parse_content("Agreement Summary\nEffective Date: 01 May 2020".encode("utf-8"), ".txt")
    assert txt.status == "parsed" and txt.title_hint == "Agreement Summary"
    csv_result = parse_content(b"Name,Country\nAcme,Thailand\n", ".csv")
    assert csv_result.status == "parsed" and "Acme | Thailand" in csv_result.extraction_text


def test_unsupported_corrupt_and_empty_documents():
    assert parse_content(b"data", ".doc").status == "unsupported_format"
    assert parse_content(b"not a pdf", ".pdf").status in ("parse_error", "ocr_required")
    assert parse_content(b"not a zip", ".docx").status == "parse_error"
    assert parse_content(b"not an ole file", ".msg").status == "parse_error"
    assert parse_content(b"   ", ".txt").status == "no_extractable_text"


def test_eml_headers_body_and_attachments():
    from email.message import EmailMessage

    message = EmailMessage()
    message["Subject"] = "Neopharm PVA v1.0 implementation notification"
    message["From"] = "Drug Safety <safety@example.com>"
    message["To"] = "pv-team@example.com"
    message["Date"] = "Wed, 29 May 2013 10:00:00 +0000"
    message.set_content("The PVA with Neopharm Ltd is effective 29 May 2013.")
    message.add_alternative("<p>The PVA with <b>Neopharm Ltd</b> is effective 29 May 2013.</p>", subtype="html")
    message.add_attachment(b"%PDF-1.4", maintype="application", subtype="pdf", filename="Neopharm PVA.pdf")

    parsed = parse_content(message.as_bytes(), ".eml")
    assert parsed.status == "parsed"
    assert parsed.title_hint == "Neopharm PVA v1.0 implementation notification"
    assert parsed.extraction_text.startswith("Subject: Neopharm PVA v1.0 implementation notification\nFrom: ")
    assert "effective 29 May 2013" in parsed.extraction_text
    assert parsed.details["attachment_names"] == ["Neopharm PVA.pdf"]


def test_large_text_is_truncated_to_configured_limit():
    from config.settings import MAX_TEXT_CHARS
    parsed = parse_content(b"a" * (MAX_TEXT_CHARS + 5000), ".txt")
    assert len(parsed.extraction_text) == MAX_TEXT_CHARS
