"""Smoke test for the PDF text API used by the metadata extractor.

read_pdf(path) returns normalized document text as a string; page-level text is
available from read_pdf_pages(path). Run directly to print the first 5000
characters, as the original script did.
"""

import unittest
from pathlib import Path

from src.utils.pdf_parser import read_pdf


PDF_FILE = Path(__file__).resolve().parent / "documents" / "sample_agreement12.pdf"


class ReadPdfSmokeTest(unittest.TestCase):
    def test_read_pdf_returns_normalized_text_string(self):
        text = read_pdf(PDF_FILE)
        self.assertIsInstance(text, str)
        self.assertGreater(len(text), 1000)
        self.assertNotIn("\n", text)
        self.assertIn("Safety Reporting Procedure", text)
        self.assertIn("GS-US-174-0121", text)


if __name__ == "__main__":
    print(read_pdf(PDF_FILE)[:5000])