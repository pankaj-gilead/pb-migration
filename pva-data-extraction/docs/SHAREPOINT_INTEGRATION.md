# SharePoint + Local Document Pipeline — Integration Guide

Branch: `feature/shiva-sharepoint-metadata-extractor` (local only, not pushed).

This guide explains what was taken from the `sharepoint-access-validator`
prototype, how it fits into `pva-data-extraction`, and how to run it.
Progress tracking lives in [MILESTONES.md](./MILESTONES.md).

---

## 1. Analysis of `sharepoint-access-validator` (source prototype)

| Module | Purpose | Status | Integration decision |
|---|---|---|---|
| `validator.py` | Original MSAL + PFX/secret validator; `.env` loader; report helper | PFX loading failed (`Invalid password or PKCS12 data`) | **Not reused.** Secret/PFX paths intentionally dropped |
| `windows_cert_signer.ps1` | Signs a JWT client assertion with the cert in `Cert:\CurrentUser\My` | **Validated** (Graph + SharePoint tokens) | **Reused** as `src/sharepoint/windows_cert_signer.ps1` (logic unchanged, store path parameterized) |
| `windows_cert_validator.py` | `WindowsCertificateApp` token exchange; monkey-patches `validator.py` | **Validated**, but hardcoded thumbprint, no token cache | **Adapted** into `src/sharepoint/auth.py` (config-driven, cache + expiry, safe errors) |
| `check_sharepoint_access.py` | Site/library/folder access checks | Working diagnostic | Superseded by `document_pipeline --list-only` |
| `fetch_documents.py`, `download_reference_documents.py` | Download files to disk | Working | **Not reused** — saving originals locally is not desired |
| `sharepoint_metadata_extractor.py` | In-memory download + PDF/DOCX/XLSX/TXT/CSV parsing + basic metadata, permissions | Working (19/24/2 on ReferenceLibrary); metadata rules were Fujisawa-specific | Parser limits/ideas **reused** in `content_parser.py`; permission logic **adapted** into `client.item_permissions`; hardcoded metadata rules **replaced** |
| `inventory_sharepoint_files.py` | Recursive folder inventory | 391 files; hit list-view threshold on `SdeaLibrary` | Folder walk kept as `--strategy folders` |
| `inventory_sharepoint_paginated.py` | `/items` paging with retries | **Never succeeded**: HTTP 400 on every library (`File_x0020_Size` in `$select`); `$top` alone does not avoid the threshold | **Replaced** by ID-range windows in `client.iter_library_items` |
| `process_contracting_templates.py` | <project-site> `Templates Folder` | Blocked: HTTP 403 | Same target supported via `--folder`; 403 reported, never bypassed |
| `local_document_matcher.py` | Mentioned in history | **Not present** in the local folder | Repository matcher used instead |

Duplicated functionality in the prototype: authentication, retry, and
pagination were re-implemented in six scripts; all are now one client.

## 2. Analysis of `pb-migration/pva-data-extraction` (target)

- Pure Python, no web framework, no database. Entry points are `python -m src.<area>.<module>` run from `pva-data-extraction/`.
- Configuration: `config/settings.py` with `PVA_*` environment overrides.
- Parsers: `src/utils/pdf_parser.py` (pypdf), `src/utils/docx_parser.py` (python-docx). Both take **file paths**.
- Classification: `rule_based_family_matcher.py` — title cues first, then weighted keyword rules over 10 families (PVA, CTSRP, ACRD, MPTL, contact lists, notifications, work orders). No dedicated SDEA family (SDEAs classify as `PVA_AGREEMENT`).
- Template matching: `template_fingerprint_matcher.py` — within the detected family, scores each model template in `repository/template_repository.json` (16 templates) using TF-IDF cosine (40 %), heading overlap (20 %), PVA business terms (30 %), template structure (10 %). Scores are similarity rankings, not probabilities; the repo explicitly marks candidates as unverified.
- Metadata: `metadata_extractor.py` — regex rules for title, effective date, version, organizations, products (fixed list), protocol, territory, plus DOCX labelled fields.
- Reporting: `bulk_processor.py` writes `output/extraction_results.{csv,json}`; quality/validation scripts in `src/processing/`.
- SharePoint: `src/sharepoint/sp_reader.py` / `sp_writer.py` were empty placeholders.
- Tests: script-style validators, no pytest suite. No `.gitignore`.
- Git: single `main` branch, one commit; no branch-naming convention to follow.

## 3. Extraction and matching comparison

| Capability | Prototype | Repository | Used now |
|---|---|---|---|
| Classification | Filename/keyword regex, 3 types | Title + weighted rules, 10 families | **Repository** |
| Template matching | None | TF-IDF + headings within family | **Repository**, wrapped with candidates, evidence, confidence level |
| Metadata rules | Few, hardcoded to one document | Broader regex set | **Repository** + new evidence layer |
| Formats | PDF, DOCX, XLSX, TXT, CSV in memory | PDF, DOCX from disk | **In-memory, all five** |
| Evidence / review status | Partial | None | **New**, per field |

## 4. Component mapping

```text
SharePoint (Mode A) ─┐                          ┌─ classify_text()        (existing rules)
  src/sharepoint/    │   SourceDocument         │
  auth.py, client.py ├─► src/ingestion/ ─► content_parser ─► fingerprint_match()  (existing)
  sp_reader.py       │   models.py              │   (in memory)          template_match_service.py
Local folder (Mode B)┘   local_source.py        └─ extract_metadata_from_text() (existing)
                                                   business_metadata.py (evidence layer)
                                                          │
                                        src/processing/document_pipeline.py → JSON / CSV / JSONL
```

Existing files received only small, behavior-preserving changes:

- `rule_based_family_matcher.py`: new `classify_text(text, title_hint)`; `classify_document(path)` now delegates to it.
- `metadata_extractor.py`: new `extract_metadata_from_text(text, classification, is_docx)`; `extract_metadata(path)` delegates to it.
- `template_fingerprint_matcher.py`: optional `repository=` argument so the 700 KB repository is loaded once per run.
- `config/settings.py`: new `PVA_*` settings (no secrets); optional `.env` loading.

Verified: `bulk_processor` output is byte-identical before and after the change
(21 processed / 24 skipped / 0 errors), and the new pipeline returns the same
family, top template, and legacy metadata for all 21 documents.

## 5. Output schema (per document)

```text
file              source, document_id, file_name, relative_path, size_bytes, created, modified,
                  version, location_* (site, library, folder, url | root)
source_metadata   created_by, modified_by, list_item_id, custom_columns (with --include-fields)
permissions       status available|unavailable, inherited, assignments, note
processing        status, reason, content_sha256, parse_details (incl. short_text, text_chars,
                  ocr_pages, email_headers), original_saved_locally=false
classification    family, method (TITLE|FILE_NAME|WEIGHTED_RULES|NONE), rule_score, matched_terms
template_match    status, best_template, template_family, family_equivalence, alternatives[], score,
                  score_margin, confidence, evidence, extraction_rule_set, review_required, verified
extraction_scope  in_scope (agreement: full business metadata) | out_of_scope (template mapping only)
legacy_metadata   output of the existing extractor (in-scope documents)
business_metadata {field: {value, value_type, source, evidence, method, confidence, review_status, note}}
                  out-of-scope documents keep only type_of_document
supporting_metadata  products/territory/therapeutic area/third party/effective date of out-of-scope
                  documents, used to fill gaps in the contract's agreement
contract_enrichment  contract_id and fields filled from same-contract documents (source=related_document)
register          status (MATCHED|REVIEW_NAME|NOT_IN_REGISTER|AMBIGUOUS|ID_CONFLICT|NO_DOCUMENT_ID_IN_FILE_NAME),
                  match_basis (metadata_field|file_name_prefix), record, document_type_check
review            fields_requiring_review, missing_fields, template_review_required
```

Run level (`results.json` → `run`, also `run_info.json`): `manifest` (git commit and uncommitted
changes, Python and package versions, SHA-256 of template repository, reference data and register,
settings), `status_counts`, `register_coverage` (register documents found / missing in the source),
`contract_enrichment_fields_filled`, `errors`. `manifest.csv` lists every document with its content
SHA-256 and outcome.

Processing statuses: `processed`, `ocr_required`, `insufficient_text`,
`no_extractable_text`, `unsupported_format`, `parse_error`, `skipped_size_limit`,
`skipped_unchanged`, `duplicate_content`, `download_error`, `access_denied`,
`error`, `listed`, `replay_text_unavailable` (replay only).

Business metadata fields: required — `third_party_type`, `third_party_category`, `country_territory`,
`nature_of_relationship`, `therapeutic_area`, `service_line_category`, `type_of_document`,
`main_business_agreement`, `organization`, `protocol`, `effective_date`, `products`; additional —
`third_party_name`, agreement title/type/status/version, execution/expiration dates, parties, related
agreement and date, product names, active ingredients, regulatory responsibilities, safety reporting
timelines, termination conditions, `contractual_obligations`, `financial_terms`.

Field `value_type`: `explicit`, `normalized`, `inferred`, `missing`.
Confidence is categorical and rule-based (see module docstrings); it is **not**
a calibrated probability.

## 6. Running it (Windows PowerShell, VS Code terminal)

```powershell
cd %USERPROFILE%\Documents\pb-migration\pva-data-extraction
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env     # then fill in tenant ID, client ID, thumbprint
python config/settings.py        # shows non-sensitive settings

# Tests (synthetic fixtures only)
python -m pytest tests

# Mode B: local folder
python -m src.processing.document_pipeline --source local --path documents

# Mode A: SharePoint, discovery only (no downloads)
python -m src.processing.document_pipeline --source sharepoint --library ReferenceLibrary --list-only

# Mode A: SharePoint, full in-memory processing
python -m src.processing.document_pipeline --source sharepoint --library ReferenceLibrary `
    --include-fields --include-permissions

# Useful options
#   --folder "Templates Folder"   limit to a folder inside the library
#   --strategy folders                 walk folder endpoints instead of ID ranges
#   --incremental                      skip files unchanged since the last run
#   --max-files 10 --max-file-mb 25    limits for trial runs
#   --no-ocr                           do not OCR scanned PDFs (OCR is on by default)

# Dashboard (existing repo frontend) with a data-source selector and run reports
python demo/server.py                  # then open http://127.0.0.1:8765
```

Results go to `output/pipeline_runs/<source>_<timestamp>/` (`results.json`,
`results.csv`, `results.partial.jsonl`). That folder is git-ignored because it
contains extracted business data.

## 7. Live validation performed (read-only, authorized certificate)

| Check | Result |
|---|---|
| `<dev-site>` site access via certificate | PASS |
| `ReferenceLibrary` list-only | 45 files, 4 requests |
| `ReferenceLibrary` in-memory processing | 19 processed, 24 `ocr_required`, 2 unsupported (matches historical) |
| Custom columns (`FieldValuesAsText`) | Read for 45/45 files |
| Item permissions | `unavailable` (HTTP 403) for 45/45 — current grant cannot read role assignments |
| `SdeaLibrary` (previously throttled) | Listed without a list-view-threshold error (10,130 items; see §7a) |
| `<project-site>` / Templates Folder | HTTP 403 reported as authorization failure (not bypassed) |

### 7a. Production validation (December 2026)

See [PRODUCTION_RUNBOOK.md](./PRODUCTION_RUNBOOK.md) §6 for the preflight result and the measured
full-register run (3,370 registered documents, 716 agreements).

## 8. Known limitations

- OCR uses the OCR engine built into Windows (see [OCR_REPO_EVALUATION.md](./OCR_REPO_EVALUATION.md)). OCR text can contain recognition errors, so every value from OCR text is downgraded one confidence level and marked `review_required`. Handwriting, stamps, and poor scans may still produce no text.
- Template candidates are unverified; scores are uncalibrated similarity values. In the existing matcher, `business_score` is identical for every template (it only looks at the document) and `structure_score` ignores the document (it only looks at the template). The pipeline therefore ranks by text and heading scores only (see [CHANGES_AND_CODE_ORIGIN.md](./CHANGES_AND_CODE_ORIGIN.md) §3.10); the bulk processor still uses the original ranking.
- The template repository has no separate SDEA model. Per the business clarification (18 December: PVA and SDEA are the same document type), `SDEA_AGREEMENT` documents are ranked against the PVA model templates with `family_equivalence` recorded and confidence capped at medium. Agreement summaries, internal memos and termination letters have no model template (`NO_TEMPLATE_FOR_DOCUMENT_TYPE` / `NO_FAMILY_TEMPLATES`, closest templates for reference only). The HDA template and the complete 13–17 template list are still outstanding.
- Third Party Type/Category and Nature of Relationship use the provisional vocabulary in `config/reference_data/vocabularies.json` until the SDA system lists are supplied; therapeutic area comes from the product catalog. These values are always `inferred` / `review_required`.
- Permission metadata needs a broader grant than `Sites.Selected` Read.
- Legacy `.doc` files are not supported (2 registered documents).
- The legacy `extract_metadata(path)` still prints the first 3,000 characters to stdout (existing behavior; the pipeline does not call it).
- The repository already tracks confidential PDFs in `documents/` and generated reports in `output/`; removal from history needs an owner decision.
