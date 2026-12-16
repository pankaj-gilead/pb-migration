from pathlib import Path
import re

def read_pdf(pdf_path):
    """
    Simple PDF reader using pypdf.
    Works for typed PDFs.
    """
    try:
        from pypdf import PdfReader

        reader = PdfReader(pdf_path)

        text = ""

        for page in reader.pages:
            page_text = page.extract_text()

            if page_text:
                text += page_text + "\n"

        return re.sub(r"\s+", " ", text)

    except Exception as e:
        print(f"PDF read error: {e}")
        return ""