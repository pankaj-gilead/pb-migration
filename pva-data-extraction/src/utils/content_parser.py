"""In-memory document parsing for the unified pipeline.

Parses bytes (from SharePoint or a local file) without writing to disk.
The text variants reproduce exactly what the existing path-based helpers
produce, so in-memory results stay consistent with bulk_processor:

- classification_text: rule_based_family_matcher.get_document_text()
- extraction_text:     metadata_extractor.get_document_text()
- matching_text:       bulk_processor.document_text()

OCR is optional: when an ocr_engine is passed, PDF pages without a text layer
are read with Windows OCR (src/utils/windows_ocr.py). Without it, PDFs with no
text layer are reported as `ocr_required`.
"""

import csv
import io
import re
from dataclasses import dataclass, field

from config.settings import MAX_TEXT_CHARS, MIN_PDF_TEXT_LENGTH

STATUS_OK = "parsed"
STATUS_OCR_REQUIRED = "ocr_required"
STATUS_INSUFFICIENT_TEXT = "insufficient_text"
STATUS_NO_TEXT = "no_extractable_text"
STATUS_UNSUPPORTED = "unsupported_format"
STATUS_PARSE_ERROR = "parse_error"

PARSERS = {}


class DocumentParseError(Exception):
    """Raised when a document is corrupt or cannot be parsed."""


@dataclass
class ParsedContent:
    status: str
    file_type: str
    classification_text: str = ""
    extraction_text: str = ""
    matching_text: str = ""
    title_hint: str = None
    headings: list = field(default_factory=list)
    tables: list = field(default_factory=list)
    details: dict = field(default_factory=dict)
    reason: str = ""
    ocr_used: bool = False

    @property
    def has_text(self):
        return self.status == STATUS_OK


def _parser(extension):
    def register(func):
        PARSERS[extension] = func
        return func
    return register


def _first_line(text):
    return next((line.strip() for line in text.splitlines() if line.strip()), None)


@_parser(".pdf")
def _parse_pdf(data, ocr_engine=None):
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        pages = list(reader.pages)
    except Exception as exc:
        raise DocumentParseError(f"Unreadable PDF: {type(exc).__name__}") from exc

    page_texts = []
    for page in pages:
        try:
            page_texts.append(page.extract_text() or "")
        except Exception:
            page_texts.append("")
    page_chars = [len(t.strip()) for t in page_texts]
    details = {"page_count": len(pages), "text_pages": sum(1 for c in page_chars if c),
               "page_text_chars": page_chars, "extraction_method": "embedded_text"}

    status, reason, text = _pdf_status(page_texts)
    if ocr_engine is not None and status in (STATUS_OCR_REQUIRED, STATUS_INSUFFICIENT_TEXT):
        from config.settings import OCR_MAX_PAGES
        missing = [i for i, count in enumerate(page_chars) if not count]
        targets = missing[:OCR_MAX_PAGES]
        details.update(ocr_pages_attempted=len(targets), ocr_page_limit_reached=len(missing) > len(targets))
        try:
            recognized = ocr_engine(data, targets)
        except Exception as exc:
            details["ocr_error"] = str(exc)[:200]
            reason = f"{reason}; OCR failed: {str(exc)[:150]}"
        else:
            for index, ocr_text in recognized.items():
                page_texts[index] = ocr_text
            details["ocr_pages"] = sorted(i + 1 for i, t in recognized.items() if t.strip())
            if details["ocr_pages"]:  # Only label as OCR when OCR actually produced text.
                details["extraction_method"] = "windows_ocr" if not details["text_pages"] else "embedded_text+windows_ocr"
            status, reason, text = _pdf_status(page_texts)
            if status == STATUS_OCR_REQUIRED:
                reason = "OCR found no readable text"

    return ParsedContent(
        status=status, file_type=".pdf", classification_text=text,
        extraction_text=text, matching_text=text, details=details, reason=reason,
        ocr_used="windows_ocr" in details["extraction_method"],
    )


def _pdf_status(page_texts):
    raw = "".join(t + "\n" for t in page_texts if t)
    text = re.sub(r"\s+", " ", raw)[:MAX_TEXT_CHARS]
    if not any(t.strip() for t in page_texts):
        return STATUS_OCR_REQUIRED, "No text layer on any page", text
    if len(text.strip()) < MIN_PDF_TEXT_LENGTH:
        # Existing repository heuristic; may indicate a partially scanned PDF.
        return STATUS_INSUFFICIENT_TEXT, f"Less than {MIN_PDF_TEXT_LENGTH} characters of text", text
    return STATUS_OK, "", text


@_parser(".docx")
def _parse_docx(data):
    from docx import Document

    try:
        doc = Document(io.BytesIO(data))
    except Exception as exc:
        raise DocumentParseError(f"Unreadable DOCX: {type(exc).__name__}") from exc

    paragraphs, headings = [], []
    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        paragraphs.append(text)
        if para.style is not None and para.style.name.startswith("Heading"):
            headings.append(text)

    tables, table_lines = [], []
    for table in doc.tables:
        rows = []
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            rows.append(cells)
            non_empty = [c for c in cells if c]
            if non_empty:
                table_lines.append(" : ".join(non_empty))
        tables.append(rows)

    classification_text = " ".join(headings + paragraphs)
    extraction_text = "\n".join(paragraphs + table_lines)
    matching_text = " ".join(paragraphs + headings + [str(t) for t in tables])

    status = STATUS_OK if extraction_text.strip() else STATUS_NO_TEXT
    return ParsedContent(
        status=status, file_type=".docx",
        classification_text=classification_text[:MAX_TEXT_CHARS],
        extraction_text=extraction_text[:MAX_TEXT_CHARS],
        matching_text=matching_text[:MAX_TEXT_CHARS],
        title_hint=paragraphs[0] if paragraphs else None,
        headings=headings, tables=tables,
        details={"paragraph_count": len(paragraphs), "table_count": len(tables)},
        reason="" if status == STATUS_OK else "Document contains no text",
    )


@_parser(".xlsx")
def _parse_xlsx(data, max_sheets=20, max_rows=5000, max_cols=100):
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise DocumentParseError(f"Unreadable XLSX: {type(exc).__name__}") from exc

    lines, tables, total = [], [], 0
    try:
        for sheet in workbook.worksheets[:max_sheets]:
            rows = []
            lines.append(f"SHEET: {sheet.title}")
            for row in sheet.iter_rows(max_row=max_rows, max_col=max_cols, values_only=True):
                values = ["" if v is None else str(v) for v in row]
                if any(values):
                    rows.append(values)
                    line = " | ".join(v for v in values if v)
                    lines.append(line)
                    total += len(line)
                if total >= MAX_TEXT_CHARS:
                    break
            tables.append({"sheet": sheet.title, "rows": rows})
            if total >= MAX_TEXT_CHARS:
                break
    finally:
        workbook.close()

    return _plain_text_result(".xlsx", "\n".join(lines), tables=tables,
                              details={"sheet_count": len(tables)})


def _decode(data):
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


@_parser(".txt")
def _parse_txt(data):
    return _plain_text_result(".txt", _decode(data))


@_parser(".csv")
def _parse_csv(data):
    text = _decode(data)
    try:
        rows = list(csv.reader(io.StringIO(text)))
    except csv.Error as exc:
        raise DocumentParseError(f"Unreadable CSV: {exc}") from exc
    lines = [" | ".join(row) for row in rows if any(c.strip() for c in row)]
    return _plain_text_result(".csv", "\n".join(lines), tables=[rows],
                              details={"row_count": len(rows)})


def _plain_text_result(file_type, text, tables=None, details=None):
    text = text[:MAX_TEXT_CHARS]
    status = STATUS_OK if text.strip() else STATUS_NO_TEXT
    return ParsedContent(
        status=status, file_type=file_type, classification_text=text,
        extraction_text=text, matching_text=text, title_hint=_first_line(text),
        tables=tables or [], details=details or {},
        reason="" if status == STATUS_OK else "Document contains no text",
    )


def is_supported(extension):
    return extension.lower() in PARSERS


def parse_content(data, extension, ocr_engine=None):
    """Parse document bytes. Never raises for bad input; returns a status instead.

    ocr_engine: optional callable (pdf_bytes, page_indexes) -> {index: text},
    e.g. src.utils.windows_ocr.ocr_pdf_pages. Used only for PDF pages without text.
    """
    extension = extension.lower()
    parser = PARSERS.get(extension)
    if parser is None:
        return ParsedContent(status=STATUS_UNSUPPORTED, file_type=extension,
                             reason=f"Unsupported file type: {extension or '(none)'}")
    try:
        return parser(data, ocr_engine) if extension == ".pdf" else parser(data)
    except DocumentParseError as exc:
        return ParsedContent(status=STATUS_PARSE_ERROR, file_type=extension, reason=str(exc))
    except Exception as exc:
        return ParsedContent(status=STATUS_PARSE_ERROR, file_type=extension,
                             reason=f"{type(exc).__name__}: {str(exc)[:200]}")
