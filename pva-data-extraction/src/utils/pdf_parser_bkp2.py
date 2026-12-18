"""Read typed, scanned, and mixed PDFs while preserving read_pdf(path) -> str.

Requires pypdf, pytesseract, Pillow and either PyMuPDF or pdfplumber.
Tesseract OCR executable must be installed separately.
"""
import os
import re
from pathlib import Path


def _ocr_page(path, page_index, language='eng', dpi=300):
    import pytesseract
    from PIL import Image

    try:
        import fitz
    except ImportError:
        fitz = None

    if fitz is not None:
        with fitz.open(str(path)) as document:
            page = document.load_page(page_index)
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            image = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
            try:
                return pytesseract.image_to_string(image, lang=language)
            finally:
                image.close()

    import pdfplumber
    with pdfplumber.open(str(path)) as pdf:
        image = pdf.pages[page_index].to_image(resolution=dpi).original
        try:
            return pytesseract.image_to_string(image, lang=language)
        finally:
            image.close()


def read_pdf(pdf_path):
    """Return extracted PDF text as a string; OCR pages with little embedded text.

    Raises an informative error on unreadable PDFs or missing OCR dependencies,
    rather than silently treating a scanned document as empty.
    """
    from pypdf import PdfReader

    path = Path(pdf_path)
    if not path.is_file():
        raise FileNotFoundError(f'PDF not found: {path}')

    reader = PdfReader(str(path))
    if reader.is_encrypted:
        try:
            if reader.decrypt('') == 0:
                raise ValueError(f'Password-protected PDF: {path.name}')
        except Exception as exc:
            raise ValueError(f'Cannot decrypt PDF: {path.name}') from exc

    output = []
    for index, page in enumerate(reader.pages):
        embedded = page.extract_text() or ''
        # A small amount of embedded text may be a page number or watermark.
        useful = len(re.findall(r'[A-Za-z0-9]', embedded)) >= 40
        if useful:
            text = embedded
        else:
            try:
                text = _ocr_page(path, index)
            except Exception as exc:
                raise RuntimeError(
                    f'OCR failed for {path.name}, page {index + 1}: {exc}. '
                    'Check Tesseract installation and PDF renderer.'
                ) from exc
            # Preserve embedded text if OCR yields nothing.
            if not text.strip():
                text = embedded
        if text.strip():
            output.append(text.strip())

    return re.sub(r'\s+', ' ', '\n'.join(output)).strip()
