"""Inspect signature-date extraction without writing metadata or changing rules."""

import json
import re
import sys
from pathlib import Path
from unittest.mock import patch

import pymupdf
from pypdf import PdfReader

from config.settings import OUTPUT_FOLDER
from src.extraction.metadata_extractor import (
    extract_effective_date,
    extract_effective_date_candidates,
)
from src.processing import bulk_processor
from src.utils.pdf_parser import _ocr_page, read_pdf_pages


ROOT = Path(__file__).resolve().parent
DOCUMENTS = (
    "132_Fujisawa SDE Agreement Executed 07 Jan 2005.pdf",
    "133_BMS-Merck-Gilead SDEA for Atripla effective 14Jan08.pdf",
)
KEYWORDS = re.compile(r"\b(?:signature|signatures|signed|date|executed|by|effective)\b", re.I)
MONTHS = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
# Deliberately broader than production so pre-validation rejections are visible.
LOOSE_DATE = re.compile(
    rf"(?<![\w.])(\d{{1,2}}\s*[./-]\s*\d{{1,2}}\s*[./-]\s*\d{{2,4}}|"
    rf"\d{{1,2}}(?:st|nd|rd|th)?\s*[./-]?\s*{MONTHS}\s*[./,-]?\s*\d{{2,4}}|"
    rf"{MONTHS}\s*[./-]?\s*\d{{1,2}}(?:st|nd|rd|th)?\s*[./,-]?\s*\d{{2,4}})(?!\d)",
    re.I,
)


def print_unfiltered_scan(patterns, pages, ocr_texts):
    print("\nUNFILTERED DATE SCAN (NO SIGNATURE-PAGE FILTER), BEFORE VALIDATION")
    sources = [(page["page"], "pipeline_text", page.get("text", "")) for page in pages]
    sources += [(number, "signature_page_ocr", text) for number, text in sorted(ocr_texts.items())]
    found = False
    for number, origin, raw in sources:
        text = re.sub(r"\s+", " ", raw or "")
        production = {m.group(1).strip() for p in patterns for m in p.finditer(text)}
        for match in LOOSE_DATE.finditer(text):
            found = True
            value = match.group(1)
            normalized = bulk_processor.normalize_signature_date_candidates(value)
            if normalized is None:
                outcome = "REJECTED: date validation failed"
            elif value.strip() not in production:
                outcome = "REJECTED: not adjacent to a signature Date label"
            elif number not in ocr_texts:
                outcome = "REJECTED: page did not pass signature-page gate"
            else:
                outcome = f"ACCEPTED as candidate {normalized}"
            context = text[max(0, match.start() - 60):match.end() + 40]
            print(f"Page {number} [{origin}] raw={value!r} -> {outcome} | ...{context}...")
    if not found:
        print("No date-like text found.")


def load_pipeline_pages(path):
    cache = OUTPUT_FOLDER / "text_cache" / f"{path.stem}.pages.json"
    if cache.is_file() and cache.stat().st_mtime >= path.stat().st_mtime:
        with cache.open(encoding="utf-8") as handle:
            pages = json.load(handle)
        if isinstance(pages, list) and all(
            isinstance(page, dict)
            and isinstance(page.get("page"), int)
            and isinstance(page.get("text"), str)
            for page in pages
        ):
            return pages, f"current page cache: {cache}"
    return read_pdf_pages(path), "fresh read_pdf_pages extraction"


def inspect_signature_detector(path, pages):
    patterns = []
    ocr_texts = {}
    review_pages = []
    original_trace = sys.gettrace()

    def trace(frame, event, arg):
        if frame.f_code is bulk_processor.extract_signature_date_candidates.__code__:
            if "date_patterns" in frame.f_locals and not patterns:
                patterns.extend(frame.f_locals["date_patterns"])
        return trace

    def capture_ocr(pdf_path, page_index):
        text = _ocr_page(pdf_path, page_index)
        ocr_texts[page_index + 1] = text
        return text

    try:
        with patch.object(bulk_processor, "_ocr_page", new=capture_ocr):
            sys.settrace(trace)
            candidates = bulk_processor.extract_signature_date_candidates(
                path, pages, {}, review_pages
            )
    finally:
        sys.settrace(original_trace)
    if not patterns:
        raise RuntimeError("Could not capture the active signature-date regex patterns")
    return patterns, ocr_texts, candidates, review_pages


def print_pattern_results(patterns, text):
    normalized = re.sub(r"\s+", " ", text or "").strip()
    for index, pattern in enumerate(patterns, start=1):
        matches = list(pattern.finditer(normalized))
        if not matches:
            print(f"  Pattern {index}: NO MATCH")
            continue
        for match in matches:
            value = match.group(1).strip()
            normalized_values = bulk_processor.normalize_signature_date_candidates(value)
            print(
                f"  Pattern {index}: MATCH {value!r}; "
                f"date validation: {normalized_values if normalized_values is not None else 'REJECTED'}"
            )


def print_keyword_contexts(pages):
    print("\nKEYWORD CONTEXTS ACROSS ALL EXTRACTED PAGES")
    found = False
    for page in pages:
        text = re.sub(r"\s+", " ", page.get("text", "")).strip()
        for match in KEYWORDS.finditer(text):
            found = True
            start = max(0, match.start() - 70)
            end = min(len(text), match.end() + 100)
            print(f"Page {page['page']} [{match.group()}]: {text[start:end]}")
    if not found:
        print("No keyword occurrences found.")


def inspect_document(path):
    print(f"\n{'=' * 80}\nDOCUMENT: {path.name}")
    if not path.is_file():
        raise FileNotFoundError(f"PDF not found: {path}")
    reader = PdfReader(str(path))
    if reader.is_encrypted and reader.decrypt("") == 0:
        raise ValueError(f"Cannot read encrypted PDF: {path.name}")
    total = len(reader.pages)
    pages, extraction_source = load_pipeline_pages(path)
    by_page = {page["page"]: page["text"] for page in pages}
    text = re.sub(r"\s+", " ", "\n".join(by_page.get(n, "") for n in range(1, total + 1))).strip()
    effective_date = extract_effective_date(text)
    effective_candidates = extract_effective_date_candidates(text)
    patterns, signature_ocr, signature_candidates, review_pages = inspect_signature_detector(
        path, pages
    )
    signature_pages = sorted(signature_ocr)

    print(f"Number of pages: {total}")
    print(f"Pipeline page-text source: {extraction_source}")
    print(f"Pages flagged by existing signature/date gate: {signature_pages}")
    print(f"Explicit effective date: {effective_date!r}")
    print(f"Partial effective-date candidates: {effective_candidates!r}")
    print(f"Validated signature-date candidates: {json.dumps(signature_candidates, ensure_ascii=False)}")
    print("\nACTIVE SIGNATURE-DATE REGEX PATTERNS")
    for index, pattern in enumerate(patterns, start=1):
        print(f"Pattern {index}: {pattern.pattern}")

    with pymupdf.open(str(path)) as pdf:
        print("\nFINAL FIVE PDF PAGES: FRESH RAW EXTRACTION")
        for number in range(max(1, total - 4), total + 1):
            embedded = reader.pages[number - 1].extract_text() or ""
            image_count = len(pdf[number - 1].get_images(full=True))
            if embedded.strip():
                raw, method = embedded, "embedded PDF text"
            elif image_count:
                raw = signature_ocr.get(number)
                if raw is None:
                    raw = _ocr_page(path, number - 1)
                method = "Windows OCR"
            else:
                raw, method = "", "no embedded text or image XObjects"
            print(
                f"\n--- Page {number}: {method}; embedded text chars={len(embedded.strip())}; "
                f"image XObjects={image_count} ---"
            )
            print(raw if raw.strip() else "[NO EXTRACTED TEXT]")

        print("\nPAGES FLAGGED BY THE EXISTING SIGNATURE/DATE GATE")
        if not signature_pages:
            print("No pages were flagged.")
        for number in signature_pages:
            embedded = reader.pages[number - 1].extract_text() or ""
            image_count = len(pdf[number - 1].get_images(full=True))
            cached = by_page.get(number, "")
            ocr = signature_ocr[number]
            print(
                f"\n--- Page {number}: embedded text chars={len(embedded.strip())}; "
                f"image XObjects={image_count}; "
                f"parser OCR required={'YES' if not embedded.strip() and image_count else 'NO'}; "
                "signature detector OCR=RUN ---"
            )
            print("Raw pipeline page text:")
            print(cached if cached.strip() else "[NO EXTRACTED TEXT]")
            print("Raw fresh signature-page OCR:")
            print(ocr if ocr.strip() else "[NO OCR TEXT]")
            print("Regex results on pipeline page text:")
            print_pattern_results(patterns, cached)
            print("Regex results on fresh OCR:")
            print_pattern_results(patterns, ocr)

    print_keyword_contexts(pages)
    print_unfiltered_scan(patterns, pages, signature_ocr)
    print("\nDIAGNOSTIC SUMMARY")
    print(f"Explicit effective date returned by existing function: {effective_date!r}")
    print(f"Validated signature-date candidates returned: {len(signature_candidates)}")
    for item in review_pages:
        print(
            f"Signature date review page {item['page']}: {item['date_labels']} date label(s), "
            f"parties={item['signatory_parties']}, {item['reason']}, {item['extraction_status']}"
        )
    print(
        "Image XObjects establish that the pages contain images; whether handwritten "
        "marks are dates requires visual source inspection."
    )
    if not signature_candidates:
        print(
            "No signature-date candidate passed the existing page gate, regex, "
            "and date validation on the text inspected above."
        )


def main():
    failed = False
    for filename in DOCUMENTS:
        try:
            inspect_document(ROOT / "documents" / filename)
        except Exception as exc:
            failed = True
            print(f"ERROR: {filename}: {type(exc).__name__}: {exc}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
