"""
PDF Parser with Windows OCR Fallback

Features:
1. Text-based PDFs: Extract using pypdf.
2. Scanned PDFs: Extract using Windows OCR.
3. Mixed PDFs: Apply OCR only to image-only pages.
4. Preserve read_pdf(path) -> str interface.
5. Avoid unnecessary OCR processing.
"""

import re
from pathlib import Path


# ============================================================
# WINDOWS OCR FUNCTION
# ============================================================

def _ocr_page(path, page_number):
    """
    Apply Windows OCR to a specific PDF page.
    This function is called only when the page
    has no extractable embedded text.
    """

    import pymupdf as fitz
    from PIL import Image
    from src.utils.windows_ocr import image_to_string

    with fitz.open(str(path)) as pdf:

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
            return image_to_string(image)

        finally:
            image.close()


# ============================================================
# MAIN PDF READER
# ============================================================

def read_pdf(pdf_path):
    """
    Extract text from digital, scanned, and mixed PDFs.

    Processing:
    - If embedded text exists, use it directly.
    - If no embedded text exists, check for page images.
    - Apply Windows OCR only to image-containing pages.
    - Skip blank pages.
    - Return extracted text as a string.
    """

    from pypdf import PdfReader

    path = Path(pdf_path)

    if not path.is_file():
        raise FileNotFoundError(
            f"PDF not found: {path}"
        )

    reader = PdfReader(str(path))

    if reader.is_encrypted:
        if reader.decrypt("") == 0:
            raise ValueError(
                f"Password-protected PDF: {path.name}"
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
                    resources = images.get_object()
                    xobjects = resources.get("/XObject")

                    if xobjects:
                        xobjects = xobjects.get_object()

                        for obj in xobjects.values():
                            resolved = obj.get_object()

                            if resolved.get("/Subtype") == "/Image":
                                has_images = True
                                break

                except Exception:
                    # If inspection fails, attempt OCR.
                    has_images = True

            # ------------------------------------------------
            # STEP 3: OCR ONLY IMAGE-BASED PAGES
            # ------------------------------------------------

            if has_images:

                try:
                    text = _ocr_page(
                        path,
                        index
                    )

                except Exception as exc:

                    raise RuntimeError(
                        f"Windows OCR failed on "
                        f"{path.name}, page {index + 1}: {exc}"
                    ) from exc

            else:

                # Blank page: no OCR required
                text = ""

        # ----------------------------------------------------
        # STEP 4: COLLECT EXTRACTED TEXT
        # ----------------------------------------------------

        if text.strip():
            chunks.append(text.strip())

    # ========================================================
    # RETURN NORMALIZED TEXT
    # ========================================================

    return re.sub(
        r"\s+",
        " ",
        "\n".join(chunks)
    ).strip()