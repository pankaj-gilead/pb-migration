# PVA Document Processing Pipeline

## Purpose

A deterministic Python pipeline for extracting structured metadata from text-based PDF and DOCX agreement-related documents. It classifies document families, produces **unverified** template candidates, and exports results for review. It currently reads from a local folder; documents listed in the SDEA inventory can also be processed read-only and in memory from SharePoint (see "SharePoint integration").

## Scope and limitations

- **Supported:** PDFs and DOCX files. PDF text below the configured minimum is skipped as insufficient. Image-only PDF pages use the existing Windows OCR fallback when available.
- **Out of scope:** legacy `.doc`, `.msg` and `.eml` files, and write-back to SharePoint.
- **Exact originating template:** **NOT VERIFIED**. A top candidate is a similarity ranking, not proven document provenance.
- **Accuracy:** automated pipeline checks passed on the local test collection; source review is targeted and does not establish ground truth for all 45 documents.
- **Synthetic tests:** three dummy DOCX files exercise CTSRP, PVA contact-list, and distributor-PVA processing. They are not authentic agreements or faithful completed copies of source templates.

## Project layout

```text
pva-data-extraction/
  config/
    settings.py
    business_metadata_mappings.json
  documents/                   # Local PDF and DOCX inputs
  repository/
    template_repository.json
    template_signatures.json
  src/
    utils/
      pdf_parser.py
      docx_parser.py
    template_matching/
      rule_based_family_matcher.py
      template_fingerprint_matcher.py
      template_signature_matcher.py
    extraction/
      business_metadata_extractor.py
      metadata_extractor.py
    processing/
      bulk_processor.py
      pipeline_test_runner.py
      template_identification_validator.py
      metadata_accuracy_validator.py
  output/                      # Generated reports
  requirements.txt
  README.md
```

Some scripts and repositories are optional for a particular run. The listed structure reflects the developed project, not a guarantee that every file is required by every command.

## Setup (Windows PowerShell)

From the project root, using your installed Python 3.13:

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python config/settings.py
```

**Dependency caveat:** The supplied `requirements.txt` is a preliminary list inferred from the scripts available for inspection. Before a reproducible release, inspect imports in your actual `src/utils/pdf_parser.py` and `src/utils/docx_parser.py`, and pin tested versions. Your corporate installation policy takes precedence.

## Process local documents

Place text-based PDFs and DOCX files in `documents/`, then run:

```powershell
python -m src.processing.bulk_processor
```

Expected outputs:

- `output/extraction_results.csv` — one row per document, including file name, status, detected family, metadata, and candidate template information.
- `output/extraction_results.json` — structured per-document results and template candidates.
- `output/metadata_review_queue.csv` — unresolved values and mapping candidates with evidence and page numbers where available.
- `output/metadata_coverage_report.csv` — coverage and review counts for all 12 metadata fields.
- `output/metadata_gap_analysis.csv` — Version 8 validation deliverable with evidence and provisional root-cause analysis. The bulk processor does not choose a baseline or regenerate this comparison automatically.
- `output/processing_summary.txt` — processing totals and a coverage summary.
- `output/signature_date_manual_review.csv` — signature pages whose dates need manual reading, plus any signature-date candidates.

After a bulk run, `python bulk_validation_reports.py [--baseline <previous extraction_results.json>]`
reads the bulk JSON (it does not re-run extraction) and writes
`metadata_completion_report.csv`, `metadata_review_required.csv`,
`metadata_missing_fields.csv` (categories A–E), and `metadata_regression_report.csv`.
Without `--baseline` it uses the newest `output/snapshots/bulk_before_*/extraction_results.json`;
copy the current bulk outputs into such a snapshot folder before re-running the bulk processor.

`python generate_final_readiness_report.py` runs the six-field source validation (`validate_six_fields.py` -> `final_six_fields_validation.csv` for Effective Date, Main Business Agreement, Organization, Products, Nature of Relationship and Type of Document), combines it with the territory/protocol, obligation and business-mapping audit outputs, runs the test suite, and writes `output/final_metadata_readiness_report.xlsx` (seven sheets). Synthetic `TEST_*` fixtures are excluded from readiness figures; all checks are deterministic source matching, not human verification.

`python audit_metadata_quality.py` is a read-only quality audit over the bulk
results and source documents. It writes `obligation_quality_audit.csv`
(deterministic source checks on a 10-obligation sample; `human_verified` stays
`NO`), `metadata_missing_by_family_audit.csv`, `business_mapping_candidates.csv`,
`effective_date_review.csv`, and `metadata_quality_regression_audit.csv`. Field
applicability per document family is configured in
`config/metadata_applicability.json`; its rules only produce `NOT_APPLICABLE`
after `"approved": true` is set, and never override source evidence or
existing pipeline statuses.

The CSV and JSON include `field_review_statuses`, a per-document status map
covering the 12 metadata fields plus Obligation. The existing coverage report
continues to cover the 12 original fields. Populated values carry source snippets and
PDF/OCR page references where available; multi-value fields retain evidence
for each item. Multiple explicitly referenced governing agreements remain
review-only candidates when the source does not identify one primary agreement.

Status meanings:

- `PROCESSED`: parsing and metadata extraction completed without a processing exception. **Does not guarantee accurate values.**
- `SKIPPED`: no or insufficient extractable text.
- `ERROR`: processing failed; inspect `reason`.

Metadata field statuses use `REVIEW_REQUIRED` for uncertain values,
`NOT_FOUND` when no supported value is present, and `NOT_APPLICABLE` only when
the source explicitly establishes that a field does not apply.
`PENDING_APPROVED_MAPPING` means a business candidate exists but no approved
mapping is available. `INFERRED_REVIEW` identifies a provisional
product-to-therapeutic-area inference, not a confirmed indication.

Obligations in the structured JSON are deterministic, review-required clause
candidates with a party, action, optional timeline, source clause, and PDF page
when available. Numeric timeline values, units, trigger wording, and table
references are included when identifiable; unspecified days are not assumed
to be calendar or business days. Source clauses retain OCR text even when the
action removes consecutive inserted section numbers. Each record also has
`responsible_parties` (joint parties split out; defined aliases such as "DSP"
are recognized only from explicit alias definitions), `normalized_clause` with
`ocr_flags` and `normalization_status` (only whole page-artifact lines at the
clause end, inserted outline-number runs, and spaces before punctuation are
removed; number-only lines are never treated as page numbers, cross-reference
numbers after Section/Table/Appendix are always kept, artifacts inside a clause
are flagged rather than removed, and any normalization that would alter a word
or number is reverted and marked `REVIEW_REQUIRED`; broken words, unreadable
characters and similar artifacts are flagged, not rewritten),
`timeline_resolution` (`EXPLICIT`, `NON_NUMERIC`, `TABLE_REFERENCE_REVIEW_REQUIRED`,
`NONE`), `additional_timeline_expressions`, `additional_source_pages` for
repeated clauses, and `review_reasons`. Clauses are split at sentence ends,
bullet and numbered-clause lines, blank lines, and ", whereas" subject changes.
A statement that begins right after such a split and whose subject is an
explicit party not in the recognized party list (for example an abbreviation
such as "BMS") is kept as a candidate with `PARTY_NOT_IN_RECOGNIZED_PARTIES`
(and `DESCRIPTIVE_WORDING_NOT_OPERATIVE` for plain present-tense verbs) rather
than dropped. Definitions
sections end at the next section heading or after a sentence that refers
definitions elsewhere; right and legal-effect wording ("shall have the right",
"shall be deemed") and introductory recitals ("agree to enter into this SDEA")
are not extracted as duties. These candidates are not a
complete or legally validated obligation inventory;
review conditional language, actor attribution, tables, and clauses crossing page
boundaries against the source. Product-based therapeutic candidates are configured
in `config/product_therapeutic_candidates.json`; approved business mappings remain
separate in `config/business_metadata_mappings.json`. SDEA safety-scope service
candidates are not approved dropdown values. A signature-dependent effective date
remains review-required when the source signatures cannot be read completely; a
filename is never used as signature evidence. Signature-date candidates preserve
the original text and source page. Numeric day/month ambiguities are retained;
two-digit years use the standard 1969/2068 pivot as a review-required assumption,
not as a confirmed century. Signature pages whose `Date` labels have no
machine-readable date (for example, handwritten dates that Windows OCR cannot
read) are listed in `signature_date_review_pages` with `REVIEW_REQUIRED`. When
no reliable signature date is found, `effective_date` stays null,
`effective_date_review_reason` is `UNREADABLE_SIGNATURE_DATE`, and
`effective_date_definition` records whether the document defines its effective
date as the latest signature date. Review pages and any signature-date
candidates are written to `output/signature_date_manual_review.csv`; its
organization column lists parties named on the signature page (or
`UNRESOLVED`) and does not attribute a date to a party. Prose
such as "the latest signature date set forth on the signature pages hereto" is
not treated as a signature page. `python debug_signature_dates.py` prints the
raw signature-page text, OCR output, and date-match/rejection details.

Organization holds contracting parties. For `RELATED_CORRESPONDENCE` documents that name no contracting legal entities, Organization stays empty and the organizations mentioned are recorded separately in `organization_mentions` with their role (`SENDER_ORGANIZATION`, `REFERENCED_AGREEMENT_PARTY`, `ASSIGNEE`, `ASSIGNOR_PREVIOUS_PARTY`, `STUDY_SPONSOR`) and `contracting_party: false`; names are kept as written and no legal entity name is inferred. `python generate_technical_stabilization_report.py` writes `final_technical_stabilization_report.csv` and `final_technical_stabilization_summary.txt`.

Territory values are taken only from explicit allocated-territory schedules or
other explicit agreement-scope/responsibility provisions. Ambiguous allocations
remain candidates with `REVIEW_REQUIRED`. When no schedule or territory provision
exists, a party's duty to report to the regulatory authority of a named country
("...sending such ICSRs to the Regulatory Authority in India") yields
`REVIEW_REQUIRED` candidates only (source "Regulatory Reporting Provision (no
allocation schedule)"); countries in party names, addresses or definitions are
never used. `python audit_territory_protocol.py` writes
`territory_protocol_audit.csv` and `territory_protocol_regression.csv`.
Extracted PDF/OCR evidence includes
the source page number when available; DOCX evidence has no PDF page number.
The Atripla 133 allocation schedule includes 127 source-verified country
candidates; `UK`, `Nepal`, and `Syria` are manually transcribed from the
original page images where Windows OCR omitted them. These remain review
candidates because the schedule assigns territories separately by party.
The structured `territory_assignments` output groups supported country candidates
by their appendix party headings and includes source pages and snippets. These
assignments also remain review-required; an explicit `None` entry denotes an empty
allocation, not a country.
Diatos 139 has 15 allocation candidates across its three responsibility
columns; `UK` is manually transcribed from page 23, and the final territory
remains under review. Its Protocol field is `NOT_APPLICABLE` because the
agreement states that no sponsored clinical studies are ongoing or planned.
For BMS amendments 1253 and 1255, the amendment headings and signatures
identify BMS and Gilead as current parties; conflicting original-SDEA party
wording keeps Organization `REVIEW_REQUIRED`. Protocol identifiers in sample
agreement 9 use the full identifier in the formal study title as the primary
value; its abbreviated body form remains a review candidate. Sample agreement
12 retains both distinct identifiers as review-required. The BMS amendment
label `Version: 6-30-2011` is treated as a date-like label, not a version
number; no effective date is extracted where the source does not state an
actual date.
CSC SDEA 136's medicinal-product list includes Hepsera on page 2.
Service-line candidates are supported by CRO responsibility clauses or an
operative SDEA safety-data-exchange scope, rather than generic safety-definition
text. Business classification values remain empty until approved mappings are supplied.

To run only the three reference documents without rewriting bulk results:

```powershell
python test_three_documents.py
```

This writes `output/three_documents_metadata.csv` and
`output/three_documents_metadata.json`, including structured obligations,
party allocations, candidates, and statuses. It also compares the results with
the previous three-document JSON and writes
`output/three_documents_validation_report.csv`. Its regression flags are
automated comparison signals, not independent source validation. On a first
run without a previous JSON, the report marks the baseline unavailable.

`template` is intentionally empty until exact provenance is independently verified. `top_template_candidate` and its score, when available, are **unverified** and must not be interpreted as probabilities.

## Run local regression tests

```powershell
python -m src.processing.pipeline_test_runner
```

Output: `output/pipeline_test_report.json`.

Latest local validation: **45 documents processed, 45 PASS, 0 FAIL, 1 NOT_VALIDATED, 1 NOT_TESTED**. Results may differ on another input set.

The runner checks ingestion, outputs, all 12 per-field review statuses, evidence completeness, selected family and metadata fixtures, DOCX processing, skip reasons, business-mapping blanks, and whether unverified template candidates are being asserted as confirmed. It does **not** establish every metadata value's accuracy or exact template provenance.

## Template candidate ranking test

```powershell
python -m src.processing.template_identification_validator
```

Outputs: `output/template_identification_validation.csv` and `.json`.

Three synthetic fixtures previously ranked their intended template labels first when the expected family was supplied. This is a **synthetic ranking check**, not proof of originating-template identification. Genuine document-template pairs are required for that validation.

## Metadata accuracy review (optional)

```powershell
python -m src.processing.metadata_accuracy_validator --init
```

Review `output/metadata_ground_truth.csv` against original documents. Use `VALUE`, `NOT_APPLICABLE`, or `UNREVIEWED` for each field. Do not copy extracted values into expected fields without checking.

```powershell
python -m src.processing.metadata_accuracy_validator --validate
```

The validator writes `output/metadata_accuracy_report.json`. **Do not rerun `--init` if a reviewed ground-truth CSV already exists**: the script is designed to refuse overwriting it.

### Source-verified accuracy (correctness, not coverage)

```powershell
python -m src.processing.source_verified_validation
```

This command scores the saved baseline (`output/extraction_results.json`) and the current extractors against `validation/expected_metadata.json`. That file holds values checked by hand against the source documents, and each value carries a source note. Results are CORRECT, INCORRECT, MISSING or MISSING_WITH_CANDIDATE, and changes are labelled IMPROVED or REGRESSED. The command writes `output/validation/source_verified_accuracy.csv`.

Extractor rules worth knowing:
- `type_of_document` is the document's own title type (for example "Pharmacovigilance Agreement", "… Agreement Summary" or "Correspondence (Email)"). It is separate from the family code `document_type`, which routing uses. If only the family code is available, the field is REVIEW_REQUIRED.
- Products appear in `products` only when they are in the agreement's own scope. Products that are named only in a governing-agreement or exclusion context go to `additional_product_identifiers` and keep their evidence.
- When several agreements are referenced, Main Business Agreement takes the agreement named in the operative "in connection with … dated …" clause. If the same agreement name appears with a different date, the field stays unresolved for review.
- Explicit party role labels such as `("CRO")` are added first in `third_party_type_candidates`. The final Third Party Type value stays empty until approved mappings exist.

## Configuration

`config/settings.py` defines local input/output paths, repository paths, supported extensions, minimum PDF text threshold, and disabled SharePoint placeholders. Check it with:

```powershell
python config/settings.py
```

Paths may be overridden with the environment variables defined in that module. Never put credentials in the repository or commit them to source control.

## SharePoint integration (read-only, in memory)

`src/processing/sharepoint_processor.py` processes documents listed in the SDEA inventory workbook (`SDEADocumentDetails-Active.xlsx`, Sheet1) directly from SharePoint. It reuses these existing `.env` names (values are never printed): `TENANT_ID`, `CLIENT_ID`, `CERT_PFX_PATH`, `CERT_PASSWORD`, `PVA_SHAREPOINT_SITE_URL`, `PVA_SHAREPOINT_LIBRARY`, `PVA_DOCUMENT_REGISTER`. Authentication is app-only with the certificate: SharePoint Online REST rejects app-only tokens obtained with `CLIENT_SECRET`.

- Each Active inventory record resolves to exactly one library file named `<DocumentID>_<Name>`; otherwise it is reported as `DOCUMENT_NOT_FOUND`, `AMBIGUOUS_MATCH` or `MISSING_FILENAME` and is not fetched.
- Files are fetched individually by SharePoint UniqueId into memory (bounded concurrency, 429/5xx retries, token refresh). Nothing is written to `documents/` or the text cache; Windows OCR renders pages in memory.
- Every parsed document gets template matching. Only inventory DocumentType `Agreement` runs the 13-field extraction; other types are `SKIPPED_BY_DOCUMENT_TYPE`. `.msg`/`.eml` bodies and attachments (PDF, DOCX, DOC, nested e-mails, large images via Windows OCR), `.doc` (Microsoft Word; a temporary copy is deleted immediately) and `.txt` are parsed by `src/utils/message_parser.py`; files without an extension are identified from their content. 0-byte files are `EMPTY_FILE`.
- Results record a `parser_version`; when parsing improves, older results are reprocessed automatically. Only one processor run can be active at a time (`output/sharepoint/.run.lock`).
- Each document gets stage statuses (resolution, retrieval, parsing, OCR, template matching, metadata extraction) and one overall status: `PROCESSED`, `PENDING` or `FAILED` (rules in `src/processing/sharepoint_status.py`). Agreements count as processed only when the 13-field extraction completed; other types when template matching ran (candidate found or `TEMPLATE_NOT_FOUND`). After every batch the processor writes `sharepoint_reconciliation_report.csv/.txt` and `sharepoint_document_stages.csv`; regenerate them with `python -m src.processing.sharepoint_status`.
- Source links: `python -m src.sharepoint.source_links` (also run at the start of every processor run) stores SharePoint's own driveItem `webUrl`, drive ID and item ID per file in `output/sharepoint/sharepoint_source_links.json`, joined to inventory documents by SharePoint UniqueId. Microsoft Graph is not authorized for the app registration, so the equivalent SharePoint `/_api/v2.0` driveItem endpoint is used with the same certificate token.
- Reference templates: the dashboard shows the matcher's ranked candidates from `repository/template_repository.json` (files in `templates/downloaded_templates/`, `PVA_TEMPLATE_FOLDER`) by opaque template ID. `GET /api/templates` lists them; `GET /api/templates/<id>/preview` returns a read-only, escaped text preview of DOCX (PDF inline; `.doc` returns 415). Candidates stay `UNVERIFIED_CANDIDATE` (`EXACT_TEMPLATE_IDENTIFICATION_VERIFIED = False`); no candidate is `NO_TEMPLATE_MATCH`.
- Results go to `output/sharepoint/` (`sharepoint_results.json/.csv`, `sharepoint_checkpoint.json`, `sharepoint_inventory_resolution.csv`, `sharepoint_run_summary.txt`). Checkpoints (DocumentID + ETag) skip unchanged successes.

```powershell
python -m src.processing.sharepoint_processor --verify-only --inventory "C:\path\SDEADocumentDetails-Active.xlsx"
python -m src.processing.sharepoint_processor --inventory "C:\path\SDEADocumentDetails-Active.xlsx" --batch-size 25
python -m src.processing.sharepoint_processor --inventory "C:\path\SDEADocumentDetails-Active.xlsx" --retry-failed --batch-size 25
```

Filters: `--document-type`, `--classtype`, `--document-ids`, `--contract-ids`; tuning: `--max-workers` (concurrent downloads), `--process-workers` (documents parsed/OCR'd/extracted in parallel processes; default CPU cores - 1), `--max-file-mb`. The processor keeps one Windows OCR process alive per worker (`src/utils/windows_ocr_server.ps1`, same engine and output as the per-page `windows_ocr.ps1`), which removes PowerShell start-up per page; the local bulk pipeline still uses the per-page method unless `PVA_OCR_PERSISTENT=1`. `--inventory` overrides `PVA_DOCUMENT_REGISTER`. View results at http://127.0.0.1:8765/sharepoint (`python demo/server.py`). Tests: `python -m unittest test_sharepoint_integration -v`.

## Reference lists (Protocol, Products, Country/Territory)

`protocol.txt`, `products.txt` and `countries.txt` (one value per line, optional header; UTF-8 or UTF-8-BOM) are read from `REFERENCE_FOLDER` (project root by default; override with `PVA_REFERENCE_FOLDER`). They are opened read-only; `src/reference/reference_data.py` normalizes whitespace, removes blank lines, the header and duplicates, and classifies every entry (placeholder, malformed, ambiguous, description/assay, multi-value) without discarding it.

After the existing extraction, `src/reference/reference_matching.py` adds `metadata["reference_matching"]` for every document that goes through metadata extraction (all local documents; SharePoint Agreements only). Extracted values and statuses are not changed. Each extracted value gets `REFERENCE_MATCHED` (exact, case-insensitive), `REFERENCE_ALIAS_MATCHED` (dash/space normalization, brand↔entry, country name variants), `REFERENCE_NOT_FOUND`, `REFERENCE_AMBIGUOUS` or `REVIEW_REQUIRED` (no source evidence, malformed reference entry, suspected I/1 or O/0 variant — never auto-corrected). Reference values found in the source text are listed separately as review-only candidates with page and snippet; country mentions in addresses, organization names, business-day definitions, trial sites or governing-agreement references are reported as excluded, not proposed.

```powershell
python -m src.reference.reference_audit --local   # local documents, cached text, no re-parsing
python -m src.reference.reference_audit           # SharePoint Agreement results
python -m unittest test_reference_matching -v
```

Reports are written to `output/reference/` (`reference_data_report.csv`, `reference_data_summary.txt`, `reference_matching_audit*.csv`, `reference_matching_summary*.txt`).

## Release checklist

- [x] Local text PDF and DOCX processing baseline demonstrated.
- [x] Batch CSV and JSON generation demonstrated.
- [x] Selected regression checks passed.
- [ ] Confirm parser dependency imports and pin tested package versions.
- [ ] Independently verify exact originating templates with genuine known pairs.
- [ ] Broaden metadata accuracy review if required for production.
- [x] SharePoint read-only ingestion tested on a controlled five-document batch.
- [ ] Review handling of sensitive document data and generated reports.
