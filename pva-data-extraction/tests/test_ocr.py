"""Windows OCR bridge and OCR integration in the parser (synthetic data only)."""
# pylint: disable=unused-argument  # fakes accept the same arguments as the objects they replace


import io
import json
import struct

import pytest

from src.utils import windows_ocr
from src.utils.content_parser import parse_content
from tests.conftest import make_blank_pdf

LONG = "SAFETY DATA EXCHANGE AGREEMENT " + "The parties shall exchange safety information. " * 40


class Completed:
    def __init__(self, returncode=0, stdout=b"", stderr=b""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def test_bridge_sends_length_prefixed_images_and_reads_json():
    seen = {}

    def runner(command, input=None, **kwargs):  # pylint: disable=redefined-builtin  # subprocess.run's name
        seen["input"] = input
        return Completed(stdout=json.dumps(["page one", "page two"]).encode())

    assert windows_ocr.recognize_images([b"AAA", b"BB"], runner=runner) == ["page one", "page two"]
    data = seen["input"]
    assert struct.unpack("<i", data[:4])[0] == 2
    assert struct.unpack("<i", data[4:8])[0] == 3 and data[8:11] == b"AAA"
    assert struct.unpack("<i", data[11:15])[0] == 2 and data[15:17] == b"BB"


def test_bridge_reports_engine_failure_and_count_mismatch():
    def failing(*_args, **_kwargs):
        return Completed(returncode=1, stderr=b"no OCR language\nstack")

    with pytest.raises(windows_ocr.OcrError, match="no OCR language"):
        windows_ocr.recognize_images([b"x"], runner=failing)
    def short(*_args, **_kwargs):
        return Completed(stdout=b'"only one"')

    with pytest.raises(windows_ocr.OcrError, match="1 results for 2 pages"):
        windows_ocr.recognize_images([b"x", b"y"], runner=short)


def test_scanned_pdf_is_read_with_ocr_engine():
    calls = []

    def engine(data, pages):
        calls.append(list(pages))
        return {i: LONG for i in pages}

    parsed = parse_content(make_blank_pdf(pages=2), ".pdf", ocr_engine=engine)
    assert calls == [[0, 1]]
    assert parsed.status == "parsed" and parsed.ocr_used
    assert parsed.details["extraction_method"] == "windows_ocr"
    assert parsed.details["ocr_pages"] == [1, 2]
    assert "SAFETY DATA EXCHANGE AGREEMENT" in parsed.extraction_text


def test_ocr_failure_or_empty_result_keeps_ocr_required():
    def broken(data, pages):
        raise windows_ocr.OcrError("Windows OCR failed: engine missing")

    parsed = parse_content(make_blank_pdf(), ".pdf", ocr_engine=broken)
    assert parsed.status == "ocr_required" and "OCR failed" in parsed.reason and not parsed.ocr_used

    parsed = parse_content(make_blank_pdf(), ".pdf", ocr_engine=lambda d, p: {i: "" for i in p})
    assert parsed.status == "ocr_required" and parsed.reason == "OCR found no readable text"
    assert not parsed.ocr_used and parsed.details["extraction_method"] == "embedded_text"


def test_short_text_pdf_is_not_labelled_as_ocr():
    from tests.conftest import make_text_pdf
    calls = []
    parsed = parse_content(make_text_pdf(["Short e-mail notification"]), ".pdf",
                           ocr_engine=lambda d, p: calls.append(list(p)) or {})
    assert parsed.status == "insufficient_text"
    # The near-empty page is offered to OCR; OCR returned nothing, so it is not labelled as OCR.
    assert calls == [[0]] and not parsed.ocr_used
    assert parsed.details["extraction_method"] == "embedded_text"


def test_short_but_real_document_is_processed_and_flagged():
    from tests.conftest import make_text_pdf
    memo = ("Internal memo. The Pharmacovigilance Agreement with Example Pharma Ltd version 2.0 was "
            "implemented effective 12 June 2024. The contact list was updated accordingly and filed "
            "in the SDEA repository by the Drug Safety team.")
    parsed = parse_content(make_text_pdf([memo]), ".pdf", ocr_engine=None)
    assert parsed.status == "parsed"
    assert parsed.details["short_text"] is True and parsed.details["text_chars"] < 1000


def test_ocr_page_limit_is_respected(monkeypatch):
    import config.settings as settings
    monkeypatch.setattr(settings, "OCR_MAX_PAGES", 1)
    parsed = parse_content(make_blank_pdf(pages=3), ".pdf", ocr_engine=lambda d, p: {i: LONG for i in p})
    assert parsed.details["ocr_pages_attempted"] == 1
    assert parsed.details["ocr_page_limit_reached"] is True


@pytest.mark.skipif(not windows_ocr.is_available(), reason="Windows OCR is only available on Windows")
def test_real_windows_ocr_reads_an_image_only_pdf():
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1700, 600), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("arial.ttf", 64)
    draw.text((60, 80), "SAFETY DATA EXCHANGE AGREEMENT", fill="black", font=font)
    draw.text((60, 260), "Effective Date: 17 March 2008", fill="black", font=font)
    buffer = io.BytesIO()
    image.save(buffer, format="PDF", resolution=150)
    pdf = buffer.getvalue()

    assert parse_content(pdf, ".pdf").status == "ocr_required"  # no text layer
    text = windows_ocr.ocr_pdf_pages(pdf, [0])[0].upper()
    assert "SAFETY DATA EXCHANGE AGREEMENT" in text
    assert "17 MARCH 2008" in text
