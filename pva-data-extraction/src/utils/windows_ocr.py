"""Local OCR for scanned PDFs using the OCR engine built into Windows.

Adapted from rajneesh-gilead/ocr (extractors/windows_ocr.py + .ps1), changed to:
- render PDF pages in memory with pypdfium2 (no temporary image files),
- send pages to PowerShell in batches instead of one process per page,
- report failures as OcrError instead of stopping the run.

Nothing is sent outside this computer.
"""

import io
import json
import struct
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().with_suffix(".ps1")
MAX_IMAGE_DIMENSION = 9500  # Windows OCR rejects images above 10,000 px per side.


class OcrError(Exception):
    pass


def is_available():
    return sys.platform == "win32" and SCRIPT.is_file()


def _encode_batch(images):
    payload = io.BytesIO()
    payload.write(struct.pack("<i", len(images)))
    for image in images:
        payload.write(struct.pack("<i", len(image)))
        payload.write(image)
    return payload.getvalue()


def recognize_images(png_images, runner=subprocess.run, timeout_per_image=30):
    """OCR a list of PNG byte strings; returns one text string per image."""
    if not png_images:
        return []
    command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-File", str(SCRIPT)]
    try:
        result = runner(command, input=_encode_batch(png_images), capture_output=True, check=False,
                        timeout=60 + timeout_per_image * len(png_images))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise OcrError(f"Windows OCR could not run: {type(exc).__name__}") from None
    if result.returncode:
        message = result.stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise OcrError("Windows OCR failed: " + (message[0][:200] if message else "no details"))
    try:
        texts = json.loads(result.stdout.decode("utf-8"))
    except ValueError:
        raise OcrError("Windows OCR returned unreadable output") from None
    if isinstance(texts, str):
        texts = [texts]
    if len(texts) != len(png_images):
        raise OcrError(f"Windows OCR returned {len(texts)} results for {len(png_images)} pages")
    return texts


def render_page_png(pdf, index, dpi=300):
    page = pdf[index]
    try:
        width, height = page.get_size()
        scale = min(dpi / 72, MAX_IMAGE_DIMENSION / max(width, height, 1))
        image = page.render(scale=scale).to_pil()
        try:
            buffer = io.BytesIO()
            image.convert("L").save(buffer, format="PNG")
            return buffer.getvalue()
        finally:
            image.close()
    finally:
        page.close()


def ocr_pdf_pages(data, page_indexes, dpi=300, batch_size=8, recognizer=recognize_images):
    """Return {page_index: text} for the requested 0-based page indexes."""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        raise OcrError("pypdfium2 is not installed (pip install pypdfium2)") from None

    try:
        pdf = pdfium.PdfDocument(data)
    except Exception as exc:
        raise OcrError(f"PDF could not be rendered: {type(exc).__name__}") from None

    results = {}
    try:
        indexes = list(page_indexes)
        for start in range(0, len(indexes), batch_size):
            batch = indexes[start:start + batch_size]
            images = [render_page_png(pdf, index, dpi) for index in batch]
            for index, text in zip(batch, recognizer(images)):
                results[index] = text
            del images
    finally:
        pdf.close()
    return results
