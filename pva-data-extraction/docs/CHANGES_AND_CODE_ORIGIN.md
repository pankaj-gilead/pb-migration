# Code Origin and Changes to Existing Code

Branch: `feature/shiva-sharepoint-metadata-extractor` · Compared against `main` (commit `5e683d0`)

This page answers three questions:

1. Were both sources analysed?
2. Where did the code come from?
3. Which existing files were changed, and how?

---

## 1. What was analysed

| Source | Location | What was inspected |
|---|---|---|
| SharePoint validator (local folder) | `%USERPROFILE%\Documents\sharepoint-access-validator` | All 10 scripts in `src/`, `requirements.txt`, `.gitignore`, `README.md`, `.env` (setting **names only**, no values were read), and inventory/error reports in `reports/` |
| `pb-migration` repository | `https://github.com/pankaj-gilead/pb-migration` | README, `config/`, all parsers, classifier, template matchers, metadata extractor, bulk processor, test runner, demo dashboard, template repository (16 model templates), Git history and branches |
| `ocr` repository | `https://github.com/rajneesh-gilead/ocr` | All extractors, Windows OCR bridge, config, requirements, sample output and log. See [OCR_REPO_EVALUATION.md](./OCR_REPO_EVALUATION.md) |

Key findings from the analysis are in [SHAREPOINT_INTEGRATION.md](./SHAREPOINT_INTEGRATION.md), sections 1–3.

---

## 2. Where the code came from

Most of the **processing logic that runs** comes from the `pb-migration` repository, which is called unchanged.
Most of the **SharePoint access method** comes from the validator. The **glue, evidence layer, reporting and
tests** are new code written in this session by the AI assistant, following both projects' conventions.

| File (new unless noted) | Lines | Origin | Detail |
|---|---:|---|---|
| `src/sharepoint/windows_cert_signer.ps1` | 94 | **Copied** from validator | `windows_cert_signer.ps1`; signing logic unchanged, only `-StorePath` parameter added |
| `src/sharepoint/auth.py` | 120 | **Adapted** from validator | `windows_cert_validator.py` → token request flow kept; hardcoded thumbprint removed; token cache, expiry and safe error messages added |
| `src/sharepoint/client.py` | 302 | **Adapted** from validator + new | Retry, pagination, file download and permission reading patterns from `sharepoint_metadata_extractor.py` and `inventory_sharepoint_paginated.py`; ID-range enumeration, threshold detection, 401 refresh and HTTP 400 fallback are **new** |
| `src/sharepoint/sp_reader.py` (existing placeholder) | 118 | **New** | Repo file was an empty stub |
| `src/utils/content_parser.py` | 237 | **Adapted** from both | PDF/XLSX/TXT/CSV handling and limits from validator's `sharepoint_metadata_extractor.py`; text shapes copied from repo's `pdf_parser.py`, `docx_parser.py`, `metadata_extractor.get_document_text` so results match |
| `src/ingestion/models.py`, `local_source.py` | 96 | **New** | Common document model for both sources |
| `src/extraction/business_metadata.py` | 521 | **New**, reuses repo | Calls repo functions `extract_organization`, `extract_product`, `extract_protocol`, `extract_territory`, `extract_agreement_title`, `extract_version`, `extract_effective_date`, `extract_docx_metadata`, `validate_organizations`; adds evidence, confidence, review status and date separation |
| `src/template_matching/template_match_service.py` | 136 | **New**, reuses repo | Calls repo `classify_text` (rule-based classifier) and `fingerprint_match` (TF-IDF template matcher) |
| `src/processing/document_pipeline.py` | 365 | **New** | CLI; follows repo's `bulk_processor.py` style and status conventions |
| `src/processing/html_report.py` | 159 | **New** | Visual style copied from repo's `demo/index.html` |
| `src/utils/windows_ocr.ps1`, `windows_ocr.py` | 170 | **Adapted** from `rajneesh-gilead/ocr` | Windows OCR calls kept; batching, in-memory rendering and error handling added |
| `tests/*.py` | 852 | **New** | 54 tests, synthetic data only |

Repository code **reused by calling it, not copied** (1,870 lines across the three modules): `rule_based_family_matcher.py`,
`template_fingerprint_matcher.py`, `metadata_extractor.py`, `repository/template_repository.json`.

Validator code **deliberately not reused**: `validator.py` (failing PFX/secret path), `fetch_documents.py`
and `download_reference_documents.py` (save originals to disk), the six duplicated
authentication/retry implementations.

---

## 3. Changes to existing files

Every change below is additive or a pure refactor. **The existing bulk processor produces byte-identical
output before and after** (verified: 21 processed / 24 skipped / 0 errors, JSON compared exactly).

### 3.1 `src/template_matching/rule_based_family_matcher.py`

**Why:** the classifier only accepted a file path; SharePoint content is in memory.

**Change:** body of `classify_document(path)` moved into a new `classify_text(text, title_hint)`.
`classify_document` now reads the file and calls it.

```python
# BEFORE
def classify_document(document_path):
    text = get_document_text(document_path)
    normalized_text = normalize_text(text)
    ...                                    # title hint read inside, classification logic

# AFTER
def classify_document(document_path):
    text = get_document_text(document_path)
    title_hint = <first DOCX paragraph, same code as before>
    return classify_text(text, title_hint)

def classify_text(text, title_hint=None):  # NEW - same logic, no file access
    normalized_text = normalize_text(text)
    ...
```

**Behavior impact:** none. Only difference: for DOCX files the title paragraph is now read before the
"no text" check instead of after (no effect on results).

### 3.2 `src/extraction/metadata_extractor.py`

**Why:** same reason — extraction needed to work on text in memory.

```python
# BEFORE
def extract_metadata(document_path):
    text = get_document_text(document_path)
    classification = classify_document(document_path)
    metadata = {...}
    if document_path.lower().endswith(".docx"):
        ...

# AFTER
def extract_metadata(document_path):
    text = get_document_text(document_path)
    classification = classify_document(document_path)
    return extract_metadata_from_text(text, classification,
                                      is_docx=document_path.lower().endswith(".docx"))

def extract_metadata_from_text(text, classification, is_docx=False):   # NEW
    metadata = {...}                       # unchanged rules
    if is_docx:
        ...
```

**Behavior impact:** none. The existing `print` of the first 3,000 characters in `extract_metadata` was
left as-is (the new pipeline does not call it).

### 3.3 `src/template_matching/template_fingerprint_matcher.py`

**Why:** it re-read the 700 KB template repository from a relative path on every call.

```python
# BEFORE
def fingerprint_match(document_text, family, top_n=10):
    repository = load_repository()

# AFTER
def fingerprint_match(document_text, family, top_n=10, repository=None):
    if repository is None:
        repository = load_repository()
```

**Behavior impact:** none for existing callers (new argument is optional).

### 3.4 `src/sharepoint/sp_reader.py`

**Before:** a 3-line placeholder (`"""sp_reader.py"""`). **After:** the SharePoint document source.

### 3.5 `config/settings.py`

**Why:** SharePoint and pipeline settings had to be configurable without secrets.

| Setting | Before | After |
|---|---|---|
| `SHAREPOINT_ENABLED` | hardcoded `False` | `PVA_SHAREPOINT_ENABLED` env var, default `False` |
| `SHAREPOINT_SITE_URL`, `SHAREPOINT_LIBRARY` | env vars | unchanged |
| New | — | `SHAREPOINT_FOLDER`, `SHAREPOINT_TENANT_ID`, `SHAREPOINT_CLIENT_ID`, `SHAREPOINT_CERT_THUMBPRINT`, `SHAREPOINT_CERT_STORE`, page size, ID window, retries, timeout |
| New | — | `PIPELINE_SUPPORTED_EXTENSIONS`, `MAX_FILE_MB`, `MAX_TEXT_CHARS`, `PIPELINE_OUTPUT_FOLDER`, `PIPELINE_STATE_FILE` |
| New | — | Optional `.env` loading (only if `python-dotenv` is installed); `show_configuration()` prints the new non-sensitive settings |

Existing settings (`DOCUMENT_FOLDER`, `OUTPUT_FOLDER`, `SUPPORTED_EXTENSIONS`, `MIN_PDF_TEXT_LENGTH`, …)
are unchanged, so the bulk processor still only handles PDF and DOCX.

### 3.6 `demo/server.py` and `demo/index.html`

**Why:** to show the new pipeline results in the existing local dashboard.

- `server.py`: **added** `/runs` (list of pipeline runs) and `/runs/<run>/report.html | results.csv | results.json`.
  File names are whitelisted and paths are checked to stay inside `output/pipeline_runs`. Existing routes unchanged.
- `index.html`: **added** one sidebar link, "Pipeline runs". Nothing else changed.

### 3.7 Documentation and dependencies

| File | Change |
|---|---|
| `README.md` | Scope text updated (SharePoint now supported read-only), new "SharePoint and unified local pipeline" section, project layout, release checklist ticks |
| `requirements.txt` | Appended `pypdf`, `openpyxl`, `requests`, `python-dotenv`, `pytest` (existing lines untouched) |
| `.gitignore` (repo root, new) | Ignores `.venv`, `__pycache__`, `.env`, certificates/keys, `output/pipeline_runs/` |

### 3.8 Not changed

`bulk_processor.py`, `pdf_parser.py`, `docx_parser.py`, all `src/processing/*` validators, the template
repository JSON files, `documents/`, `templates/`, `output/` (tracked files), and `main.py`.

### 3.9 Round 3 — OCR integration and existing dashboard (17 Dec 2026)

| File | Existing? | Change |
|---|---|---|
| `src/utils/windows_ocr.ps1` | new | Adapted from `rajneesh-gilead/ocr` `extractors/windows_ocr.ps1`: same Windows OCR calls, but reads **many** page images from stdin in one process and returns a JSON array |
| `src/utils/windows_ocr.py` | new | Adapted from the same repo's `windows_ocr.py`: renders PDF pages in memory with pypdfium2 (no temp image files), batches 8 pages per PowerShell call, raises `OcrError` instead of crashing |
| `src/utils/content_parser.py` | new in round 1 | `parse_content(data, ext, ocr_engine=None)`; PDF pages without text are sent to OCR when an engine is given; records `extraction_method`, `ocr_pages`, page-limit and OCR errors |
| `src/extraction/business_metadata.py` | new in round 1 | `fix_ocr_digits` (e.g. "June IO, 2004" → "June 10, 2004", only inside dates); drops department-prefixed organisations; reads defined-term aliases such as `("Licensing Agreement")`; OCR values downgraded one confidence level and set to `review_required`; related-agreement regex fixed so "…between them dated <date>" keeps the date |
| `src/processing/document_pipeline.py` | new in round 1 | `--ocr` / `--no-ocr` (default from `PVA_OCR_ENABLED`, on); `extraction_method` column |
| `config/settings.py` | **existing** | Added `OCR_ENABLED`, `OCR_MAX_PAGES` (100), `OCR_DPI` (300) |
| `demo/server.py` | **existing** | Added `/api/pipeline-results?run=<name>`: converts a pipeline run into the dashboard's existing row format (`PROCESSED` / `SKIPPED` / `ERROR` plus detailed status) |
| `demo/index.html` | **existing** | Added a **data source** selector (bulk-processor results or any pipeline run); status pill shows the detailed pipeline status; detail panel adds "Open in SharePoint" and "Open full run report"; SharePoint readiness, OCR panel and sidebar footer now reflect the loaded run instead of fixed text. Bulk-processor view, CSV upload, filters and export are unchanged |
| `requirements.txt`, `.env.example`, `README.md` | **existing** | `pypdfium2`; OCR settings; OCR scope text |

The bulk processor still does not run OCR, and its output remains identical (re-verified after this
round: 21/24/0, and the pipeline's family, template and legacy metadata match for all 21 text documents).

### 3.10 Round 4 — template matching corrected (17 Dec 2026)

**Problem reported:** many documents were matched to the wrong template after OCR was added.

**Cause (OCR was not the cause):** OCR made 24 more documents reach the matcher, which exposed two existing issues:

1. The repository matcher's final score (`fingerprint_match`) includes two parts that never compare the
   document with the template. `business_score` is the same for every template; `structure_score`
   depends only on the template (Non-Distributor PVA model 1.0, others 0.5). This fixed bonus could
   outrank the real text similarity. Example: `1258_LF Asia Group-Thailand PVA` (a distributor
   agreement) is textually closer to the Distributor model (0.121 vs 0.091) but was given Non-Distributor.
2. There is **no SDEA model template** in the repository. 20 of the 24 OCR'd files and 6 text files are
   SDEAs (titles confirmed), so they were forced onto whichever PVA template was closest.

OCR quality was checked separately: about 91 % of OCR words are clean dictionary-style words, better than one
embedded-text PDF (35 %, compressed spacing). Some decorative headers contain noise (e.g. "Iqumjer").

**Fix** (in `template_match_service.py` only; the repository matcher is not edited):

| Change | Effect |
|---|---|
| Rank by `0.75 × text_score + 0.25 × heading_score` (document-vs-template evidence only) | Template-only bonus no longer decides the winner; repository score still shown as `repository_score` |
| Document type checked before matching | SDEAs, agreement summaries and termination documents get `NO_TEMPLATE_FOR_DOCUMENT_TYPE`, no template name, and `closest_reference_templates` for reference |
| Margin below 0.02 | `AMBIGUOUS_CANDIDATES` |
| `document_pipeline.py` | Business metadata now extracted before matching so the document type is known |
| Report and dashboard | Show the template status, note and reference templates |

**Result (local `documents/`, 46 processed):** 13 unverified candidates (6 medium, 7 low confidence plus 2 ambiguous),
24 `NO_TEMPLATE_FOR_DOCUMENT_TYPE`, 6 `NO_FAMILY_TEMPLATES` (SDEA contact lists), 1 unclassified.
`1258_LF Asia` now matches the Distributor model; `sample_agreement10` now matches the Abbreviated PVA model.

**Intentional difference:** the existing bulk processor (and the dashboard's "Bulk processor results" view)
still uses the repository's original ranking, so its template column can differ from pipeline runs.

**Extraction bug found while checking the dashboard:** in flattened PDF/OCR text a labelled value such as
"Effective Date of Agreement: 17 March … Supersedes: Safety Data Exchange Agreement 17 December 2007" runs on to
the superseded agreement's date. The effective date is now only taken when the date *starts* the labelled value;
otherwise the next rules (and finally the file name, e.g. `17Mar08` → 2008-03-17, now also parsed) apply.

---

## 4. How to check these claims yourself

```powershell
cd %USERPROFILE%\Documents\pb-migration
git diff main --stat                                   # every file changed
git diff main -- pva-data-extraction/src/template_matching/rule_based_family_matcher.py
cd pva-data-extraction
python -m pytest tests                                 # 65 tests (one runs real Windows OCR)
```


---

## 5. Round 5 — changes synced from the local SharePoint validator (18 Dec 2026)

Validator files changed since the last sync (17 Dec, 16:00), found by modification time:

| Validator file | Change | Action in this branch |
|---|---|---|
| `src/inventory_sharepoint_paginated.py` | Removed `File_x0020_Size` from `$select` (cause of HTTP 400); reads `odata.nextLink`; raises HTTP errors with body text. Now lists 10,129 SDEA files | **Already covered**: `src/sharepoint/client.py` has both fixes since round 1 and lists the same 10,129 files |
| `src/match_excel_sharepoint.py` (new) | Matches `document_register.xlsx` (3,370 rows) to SharePoint files by the `<DocumentID>_` file-name prefix | **Ported** (below) |
| `document_register.xlsx` (new) | Document register: DocumentID, ContractID, DocumentTypeID, Name, CreationDate, Active, Classtype, DocumentType | **Not copied** (business data); referenced by path, git-ignored patterns added |
| `reports/inventory/*`, `excel_matching/*` | Generated reports | Not copied |

New and changed files:

| File | Existing? | Change |
|---|---|---|
| `src/ingestion/document_register.py` | new | Port of the validator's matching rules (MATCHED, REVIEW_NAME, MISSING, MISSING_ID, AMBIGUOUS; `.0` ID normalisation; duplicate-path removal). Added: CSV registers, `not_in_register` list, `RegisterIndex` lookup, register-vs-pipeline document-type comparison |
| `src/processing/register_matching.py` | new | CLI: register vs live read-only SharePoint listing, or vs a saved inventory (pipeline `results.json`/`.csv` or the validator's `paginated_files_*.csv`). Same CSV outputs as the validator plus `not_in_register.csv` and a JSON summary |
| `src/processing/document_pipeline.py` | new in round 1 | `--register`: attaches the register entry (DocumentID, ContractID, DocumentType …) to each document and records `document_type_check` = consistent / mismatch / not_comparable; new CSV columns |
| `src/processing/html_report.py`, `demo/server.py` | report new; **server existing** | Show the register entry and type check |
| `config/settings.py` | **existing** | `DOCUMENT_REGISTER_FILE` from `PVA_DOCUMENT_REGISTER` |
| `.gitignore`, `.env.example` | existing / new | Register and register-matching output ignored; setting documented |

Verification:

- Port vs validator output, from the validator's own inventory CSV: **identical** for all 3,370 rows (3,370 MATCHED).
- Port vs live read-only SharePoint listing: **identical** (3,370 MATCHED, 0 review/missing/ambiguous).
  Additionally **6,759 of the 10,129 SharePoint files are not in the Active register** (likely inactive documents; to confirm). Counts as measured in the 21 Dec full run.
- Pipeline with `--register` on the first 60 SdeaLibrary files (in memory, OCR on):
  25 found in the register; type check **5 consistent, 6 mismatch, 1 not comparable**.
  The mismatches are e-mail notifications, memos to file, an MPTL and a delegation agreement that the
  classifier labels `PVA_AGREEMENT`. These are classifier weaknesses the register now exposes.
  The register itself records termination letters as either "Agreement" or "Summary", so both are accepted.
  Also seen in this library: 4 `.msg` e-mails (unsupported) and 9 one-page PDFs below the existing
  1,000-character text threshold (`insufficient_text`).



---

## 6. Round 7 - field extraction screen and architecture page (18 Dec 2026)

| File | Existing? | Change |
|---|---|---|
| `src/template_matching/template_field_map.py` | new | Links each extracted field to a placeholder instruction of the matched template (e.g. protocol -> "Add protocol number here") with a fixed keyword table; shortest matching placeholder wins. Status per field: filled / not_filled / extracted_only / missing. Also per-document counts (extracted, explicit, inferred, review, template fields filled) |
| `src/processing/document_pipeline.py` | new in round 1 | Stores `template_fields` and `extraction_summary` per document; four new CSV columns |
| `demo/fields.html` | new | Field extraction screen: summary cards, field coverage across documents, fields extracted per document, document x field grid, per-field detail with value, evidence, method and linked template placeholder. Refreshes while a run is in progress |
| `demo/server.py` | **existing** | `/fields`, `/architecture`, `/vendor/mermaid.min.js`, `/api/field-results`, `/api/field-detail`. Links are always recomputed with the current rules, so older and running runs show them too |
| `demo/index.html` | **existing** | Sidebar links to Field extraction and Architecture |
| `docs/architecture.html` | new | Mermaid diagrams: source projects, end-to-end workflow, components, one-document sequence, data model (ER) with table descriptions, status lifecycle; plus outputs and configuration tables |
| `docs/vendor/mermaid.min.js` (+ licence) | new | Mermaid 11.17.2 (MIT) so diagrams render without internet; falls back to the CDN if missing |

Checked against the live full run (1,011 of 3,370 documents at the time): 643 documents with metadata,
12.6 of 27 fields extracted on average, 52 % of linked template fields filled. Two wrong links found during
the check (therapeutic area -> "indication" instruction; organization -> a long conditional instruction)
were fixed by tightening the keywords and preferring the shortest placeholder.


---

## 7. Round 8 - document journey, data structures, dashboard fixes (18 Dec 2026)

**Problem reported:** the Field extraction and Architecture pages did not work.
**Cause:** the dashboard on port 8765 was started at 15:55, before those pages were added (16:14), so it did not
have them; it also stopped responding because every request re-read the growing 26-35 MB results file.

| File | Existing? | Change |
|---|---|---|
| `demo/server.py` | **existing** | Caches parsed run files by size and modification time (requests now under 0.1 s instead of re-reading 35 MB); new routes `/document`, `/data-model`, `/static/<file>`, `/api/document`, `/api/templates`; row index for linking |
| `demo/document.html`, `demo/static/journey.js` | new | Document journey: 10 steps (source, register, download checks, text/OCR with characters per page, classification with score per family, metadata with evidence, template matching with all candidates and the formula, template fields filled with the template's headings and placeholders, register cross-check, saved). Each step explains what it does and what happened; steps not reached say why. Quick jump to example documents; full JSON record |
| `demo/data_model.html`, `demo/static/data_model.js` | new | Data structures: document record (19 parts) and field object (9 keys) with real example values; template record keys; all 16 templates with headings, placeholders and the fields that can fill them, keywords, fingerprint text, documents matched; how document data is compared with template data; field-placeholder keyword table |
| `demo/static/docflow.css` | new | Shared style for the new pages |
| `demo/index.html`, `demo/fields.html`, `docs/architecture.html` | existing / new | Navigation to the new pages; "Open document journey" links |
| `src/utils/content_parser.py` | new in round 1 | Bug fix: a PDF was labelled `embedded_text+windows_ocr` even when no page needed OCR (every page already had some text). Now only labelled OCR when OCR produced text, so such documents are no longer treated as OCR documents |
| `tests/test_ocr.py` | new in round 3 | Test for the label fix |

**Full run on the register (3,370 documents, 63 minutes, no errors):** processed 2,106 (229 with OCR),
insufficient_text 668, unsupported_format 466 (427 .msg, 35 .eml, 2 .doc, 2 without extension), duplicate_content 130.
Template status: 1,721 unverified candidate, 167 ambiguous, 140 no template for document type, 29 no family templates,
49 unclassified. Register type check: 1,364 consistent, 700 mismatch, 42 not comparable.

## 8. Round 9 - production readiness (21 Dec 2026)

Driven by the measured full-register run of 18 Dec (3,370 documents) and the requirements from the
SDEA Data Extraction meeting (18 Dec). All code is new or modified in this repository; no code was
copied from outside sources. Reference data (product catalog, countries) is public product/country
information maintained in `config/reference_data/`.

| Area | Change | Why (evidence from the 18 Dec run) |
|---|---|---|
| `content_parser.py` | `.msg` (olefile) and `.eml` parsers; short documents >= `PVA_MIN_TEXT_CHARS` processed and flagged `short_text`; OCR of near-empty pages | 462 e-mails were `unsupported_format`; 668 short memos/notifications were rejected as `insufficient_text` |
| `rule_based_family_matcher.py` | File name used as title evidence (method `FILE_NAME`), e-mail header detection, families `SDEA_AGREEMENT`, `AGREEMENT_SUMMARY`, `INTERNAL_MEMO`; MPTL rules corrected ("Medicinal Products and Territories List", previously "Master Product Transfer Letter") | 578 register "Summary" documents (memos, e-mails) were classified as contact lists/ACRDs; 70 MPTLs were classified as PVA agreements |
| `template_match_service.py` | `SDEA_AGREEMENT` ranked against PVA templates (`family_equivalence`, confidence capped at medium) | Business clarification: PVA and SDEA are the same document type |
| `document_pipeline.py` | Register lookup before processing; `--scope agreements` (default); `--text-cache` and `--source replay`; run manifest and `manifest.csv`; contract enrichment | Data extraction only for the 716 agreements; reproducible re-runs; provenance of every run |
| `business_metadata.py`, `reference_data.py` | Product catalog (brand, ingredient, codes, therapeutic area), territory patterns (definitions, CTSRP allocated countries, appendix lists, addressee country), provisional third-party vocabularies, `contractual_obligations`, `financial_terms`, file-name partner/effective date, Gilead-group exclusion | Products missing on 608/704 agreements, therapeutic area on 608, territory on 684, third-party category on 704 |
| `contract_enrichment.py` | Missing agreement fields filled from the same contract's MPTL/summary (`source = related_document`, always `review_required`) | Distributor PVAs list products and territories in the MPTL |
| `document_register.py` | Optional SharePoint ID column as primary key (`PVA_REGISTER_ID_FIELD`), `ID_CONFLICT`, `match_basis` | Register identity no longer depends only on file-name prefixes |
| `ground_truth_validation.py`, `compare_runs.py`, `sharepoint/preflight.py` | Accuracy/delta against reviewed data or an SDEA export; run comparison; read-only preflight | Acceptance evidence, reproducibility, safe production start |
| Clean-up | Removed empty placeholder modules, `*_bkp.py`, `metadata_extractor copy.py`; untracked `__pycache__`; `pytest.ini`; verified `requirements.txt`; `bulk_processor` deprecated | Repository hygiene; one supported processing path |
