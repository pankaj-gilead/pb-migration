"""
PDF Parser with Windows OCR Fallback

Features:
1. Text-based PDFs: Extract using pypdf.
2. Scanned PDFs: Extract using Windows OCR.
3. Mixed PDFs: Apply OCR only to image-only pages.
4. Preserve read_pdf(path) -> str interface.
5. Avoid unnecessary OCR processing.
"""

import contextvars
import io
import re
from pathlib import Path

# Optional OCR tracking: callers that need to report OCR usage set a list
# here; every page sent to Windows OCR is appended (0-based page index).
OCR_PAGES = contextvars.ContextVar("pva_ocr_pages", default=None)


def _is_in_memory(source):
    return isinstance(source, (bytes, bytearray, memoryview)) or hasattr(source, "read")


def _in_memory_bytes(source):
    """Return PDF bytes from bytes or a file-like object without touching disk."""
    if isinstance(source, (bytes, bytearray, memoryview)):
        return bytes(source)
    position = source.tell() if hasattr(source, "tell") else None
    data = source.read()
    if position is not None and hasattr(source, "seek"):
        source.seek(position)
    return data


def _resources_contain_image(resources, depth=0):
    """True if page resources hold an image, including images wrapped in
    Form XObjects (common in scanner output)."""
    xobjects = resources.get("/XObject") if resources else None
    if not xobjects:
        return False
    xobjects = xobjects.get_object()
    for obj in xobjects.values():
        resolved = obj.get_object()
        subtype = resolved.get("/Subtype")
        if subtype == "/Image":
            return True
        if subtype == "/Form" and depth < 3:
            inner = resolved.get("/Resources")
            if inner and _resources_contain_image(inner.get_object(), depth + 1):
                return True
    return False


# ============================================================
# WINDOWS OCR FUNCTION
# ============================================================

def _ocr_page(path, page_number):
    """
    Apply Windows OCR to a specific PDF page.
    This function is called only when the page
    has no extractable embedded text.
    `path` may also be PDF bytes or a file-like object (rendered in memory).
    """

    import pymupdf as fitz
    from PIL import Image
    from src.utils.windows_ocr import image_to_string

    tracked = OCR_PAGES.get()
    if tracked is not None:
        tracked.append(page_number)

    if _is_in_memory(path):
        opened = fitz.open(stream=_in_memory_bytes(path), filetype="pdf")
    else:
        opened = fitz.open(str(path))

    with opened as pdf:

        page = pdf[page_number]

        # Render page with capped resolution
        rect = page.rect

        scale = min(
            2.0,
            1900.0 / max(rect.width, rect.height)
        )

        pix = page.get_pixmap(
            matrix=fitz.Matrix(scale, scale),
            alpha=False
        )

        image = Image.frombytes(
            "RGB",
            (pix.width, pix.height),
            pix.samples
        )

        try:
            text = image_to_string(image)
            if len(text.strip()) < SIDEWAYS_CHECK_MAX_CHARS:
                text = _best_orientation(text, image, image_to_string)
            return text

        finally:
            image.close()


# Pages scanned sideways (portrait text on a landscape page) OCR to almost
# nothing. Only for such near-empty results are 90/270-degree rotations tried;
# a rotation is kept only if it reads clearly more common English words.
SIDEWAYS_CHECK_MAX_CHARS = 200
MIN_ROTATED_WORDS = 5
_COMMON_WORDS = frozenset(
    "the and of to in for or by with on is be this that any as shall will are from "
    "party parties agreement such which date other all not may each under its has".split()
)


def _word_score(text):
    return sum(1 for word in re.findall(r"[a-z]+", text.lower()) if word in _COMMON_WORDS)


def _best_orientation(text, image, image_to_string):
    best_text, best_score = text, _word_score(text)
    for angle in (90, 270):
        rotated = image.rotate(angle, expand=True)
        try:
            candidate = image_to_string(rotated)
        finally:
            rotated.close()
        score = _word_score(candidate)
        if score >= MIN_ROTATED_WORDS and score > 2 * best_score:
            best_text, best_score = candidate, score
    return best_text


# ============================================================
# MAIN PDF READER
# ============================================================

def read_pdf_pages(pdf_path):
    """
    Extract text from digital, scanned, and mixed PDFs.

    Processing:
    - If embedded text exists, use it directly.
    - If no embedded text exists, check for page images.
    - Apply Windows OCR only to image-containing pages.
    - Skip blank pages.
    - Return extracted text with its original PDF page number.

    `pdf_path` may also be PDF bytes or a file-like object; the document is
    then parsed and OCR-rendered in memory without writing to disk.
    """

    from pypdf import PdfReader

    if _is_in_memory(pdf_path):
        data = _in_memory_bytes(pdf_path)
        reader = PdfReader(io.BytesIO(data))
        ocr_source = data
        label = "in-memory PDF"
    else:
        path = Path(pdf_path)

        if not path.is_file():
            raise FileNotFoundError(
                f"PDF not found: {path}"
            )

        reader = PdfReader(str(path))
        ocr_source = path
        label = path.name

    if reader.is_encrypted:
        if reader.decrypt("") == 0:
            raise ValueError(
                f"Password-protected PDF: {label}"
            )

    chunks = []

    for index, page in enumerate(reader.pages):

        # ----------------------------------------------------
        # STEP 1: TRY NORMAL TEXT EXTRACTION
        # ----------------------------------------------------

        embedded = page.extract_text() or ""

        if embedded.strip():

            # Digital PDF: use existing extraction
            text = embedded

        else:

            # ------------------------------------------------
            # STEP 2: CHECK WHETHER PAGE CONTAINS IMAGES
            # ------------------------------------------------

            images = page.get("/Resources")

            has_images = False

            if images:
                try:
                    has_images = _resources_contain_image(images.get_object())

                except Exception:
                    # If inspection fails, attempt OCR.
                    has_images = True

            # ------------------------------------------------
            # STEP 3: OCR ONLY IMAGE-BASED PAGES
            # ------------------------------------------------

            if has_images:

                try:
                    text = _ocr_page(
                        ocr_source,
                        index
                    )

                except Exception as exc:

                    raise RuntimeError(
                        f"Windows OCR failed on "
                        f"{label}, page {index + 1}: {exc}"
                    ) from exc

            else:

                # Blank page: no OCR required
                text = ""

        # ----------------------------------------------------
        # STEP 4: COLLECT EXTRACTED TEXT
        # ----------------------------------------------------

        if text.strip():
            chunks.append({
                "page": index + 1,
                "text": text.strip(),
            })

    return chunks


def read_pdf(pdf_path):
    """Return normalized PDF text while preserving the original string API."""

    chunks = read_pdf_pages(pdf_path)
    # ========================================================
    # RETURN NORMALIZED TEXT
    # ========================================================

    return re.sub(
        r"\s+",
        " ",
        "\n".join(chunk["text"] for chunk in chunks)
    ).strip()