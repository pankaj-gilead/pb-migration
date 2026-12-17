# Evaluation: `rajneesh-gilead/ocr` Repository

Repository: `https://github.com/rajneesh-gilead/ocr` (branch `main`, commit `41b1b4a`), cloned read-only to
`%USERPROFILE%\Documents\ocr`. Nothing in that repository was modified.

**Verdict: yes, part of it can be used — and it is now integrated (section 3).** The Windows OCR bridge (`extractors/windows_ocr.py` +
`windows_ocr.ps1`) works on this machine, needs no new installs, sends nothing outside the computer,
and recovered readable text from all 24 scanned PDFs that the pipeline currently marks `ocr_required`.
The rest of the repository is not needed.

---

## 1. What the repository contains

| File | What it does | Usable? |
|---|---|---|
| `extractors/windows_ocr.ps1` | Calls the OCR engine built into Windows 10/11 (`Windows.Media.Ocr`) on a PNG image passed through stdin | **Yes** — core value |
| `extractors/windows_ocr.py` | Python wrapper: sends a PIL image to the script, returns text | **Yes** |
| `extractors/simple_extractor.py` | pdfplumber text per page; for empty pages renders at 300 dpi and OCRs (Windows OCR on Windows, Tesseract elsewhere) | Pattern useful; file-based and saves text to disk |
| `extractors/ocr_extractor.py` | Tesseract + pdf2image | No — Tesseract and Poppler are not installed |
| `extractors/hybrid_extractor.py` | pdfplumber, then image conversion **without** real OCR (placeholder text) | No |
| `extractors/text_extractor.py` | pdfplumber text and tables | No — duplicates existing parsers |
| `processors/data_processor.py` | Generic title/date/definition regexes | No — pb-migration's extractor is more specific |
| `main.py`, `config/`, `utils/` | CLI writing `.txt` files to `output_data/` | No |
| `requirements.txt` | Pins 12 packages (spaCy, camelot, pandas, …); `openpyxl==3.11.2` does not exist | Not suitable as-is |

The repository also commits a sample agreement PDF and its full extracted text in `output_data/`.

## 2. Test performed (local only, read-only)

The pipeline's own parser found 24 scanned PDFs in `pb-migration/pva-data-extraction/documents/`.
Each was rendered with pdfplumber at 300 dpi and passed to the repo's `windows_ocr.py`. The Fujisawa SDEA
was processed in full; the other 23 on their first 2 pages. The OCR text was then sent through the
**existing** classifier and the new metadata extractor. Text was kept in a temporary file that was deleted.

| Measure | Result |
|---|---|
| Documents OCR'd | 24 / 24 succeeded, 0 errors |
| Pages OCR'd | 53 pages in 105 s ≈ **2.0 s per page** |
| Text recovered | 3,000–13,800 characters per document |
| Classified from OCR text | **24 / 24** (4 CTSRP agreements, 20 PVA/SDEA agreements) |
| Estimated time for all 467 pages | ≈ 15 minutes |

### Fujisawa SDEA regression (full 7 pages)

| Field | Expected (reference) | From OCR | Result |
|---|---|---|---|
| Document type | Safety Data Exchange Agreement | Safety Data Exchange Agreement | ✅ |
| Third party | Fujisawa Healthcare, Inc. | Fujisawa Healthcare, Inc | ✅ |
| Organizations | Fujisawa Healthcare, Inc. and Gilead Sciences Inc. | both found, plus "Global Drug Safety, Gilead Sciences, Inc" | ⚠️ extra value |
| Product | AmBisome | AmBisome | ✅ |
| Active ingredient | Liposomal amphotericin B | liposomal amphotericin B | ✅ |
| Related agreement | Amended and Restated Agreement | Amended and Restated Agreement | ✅ |
| Related agreement date | June 10, 2004 | not found | ❌ needs rule tuning on OCR text |
| Execution date | January 7, 2005 | 2005-01-07 (from file name) | ✅ (inferred) |
| Effective date | Not explicitly established | empty | ✅ correctly not invented |
| Protocol | Not identified | empty | ✅ |
| Service line | Pharmacovigilance / Drug Safety | Pharmacovigilance / Drug Safety | ✅ |

## 3. Integrated (17 Dec 2026)

Approved and integrated as `src/utils/windows_ocr.py` + `windows_ocr.ps1`; on by default in
`document_pipeline` (`--no-ocr` to switch off). Changes compared with the original repo code:

- Pages rendered in memory with pypdfium2; no temporary image files.
- 8 pages per PowerShell call instead of one process per page: **0.6 s/page instead of 1.6 s/page**.
- Only pages without a text layer are OCR'd; up to 100 pages per PDF (`PVA_OCR_MAX_PAGES`).
- Failures are recorded per document (`ocr_required` + reason) and never stop the run.
- Date look-alike correction ("June IO, 2004" → "June 10, 2004"), department-name filtering, and
  defined-term aliases fixed the two Fujisawa misses listed above.
- Every value read from OCR text is one confidence level lower and `review_required`.

### Results after integration (local `documents/`, 48 files, 5 min 28 s)

| Status | Before OCR | With OCR |
|---|---:|---:|
| processed | 22 | **46** |
| ocr_required | 24 | **0** |
| unsupported_format (empty `1257_`, `1259_`) | 2 | 2 |

OCR documents: 4 CTSRP agreements, 20 PVA/SDEA agreements; template confidence 7 medium, 17 low.
Fujisawa SDEA: **all 11 reference fields correct** (related agreement date 2004-06-10, effective date
correctly empty, nature of relationship "Licensing" from the defined term).

Original recommendation, kept for reference:

## 4. Recommendation (original)

Integrate only the Windows OCR bridge, as an **optional** step in the existing pipeline:

1. Add `src/utils/ocr.py` with the PowerShell bridge (adapted from `windows_ocr.ps1`), rendering pages in
   memory with pdfplumber/pypdfium2.
2. In `content_parser.py`, when a PDF is `ocr_required` and `--ocr` is passed, OCR the pages instead of
   stopping. Record `extraction_method: windows_ocr` and per-page OCR status.
3. Mark every field extracted from OCR text with lower confidence and `review_required`, because OCR
   can misread characters.
4. Tune the related-agreement date rule against OCR text, and filter department names
   ("Global Drug Safety, …") out of organizations.
5. Add `pdfplumber` (already listed in `requirements.txt`) as the page renderer.

Not recommended: Tesseract/pdf2image (extra installs), `hybrid_extractor.py` (no real OCR),
spaCy/camelot dependencies.

**Approval needed:** OCR was out of scope in the original brief. Windows OCR runs fully on the local
machine and does not send content to any external service.
