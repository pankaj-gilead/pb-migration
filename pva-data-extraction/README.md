# PVA Document Processing Pipeline

## Purpose

A deterministic Python pipeline for extracting structured metadata from text-based PDF and DOCX agreement-related documents. It classifies document families, produces **unverified** template candidates, and exports results for review. The original bulk processor reads from a local folder; the unified pipeline (`src/processing/document_pipeline.py`) also reads read-only from SharePoint. See [docs/SHAREPOINT_INTEGRATION.md](docs/SHAREPOINT_INTEGRATION.md) and the progress tracker [docs/MILESTONES.md](docs/MILESTONES.md).

## Scope and limitations

- **Supported:** machine-readable PDFs and DOCX files (bulk processor); PDF, DOCX, XLSX, TXT and CSV (unified pipeline). PDF text below the configured minimum is skipped as insufficient, rather than assumed to be a scanned document with certainty.
- **OCR:** the unified pipeline reads scanned PDF pages with the OCR engine built into Windows (local only; `--no-ocr` to switch off). The bulk processor does not run OCR.
- **Out of scope:** legacy `.doc` files and write-back to SharePoint.
- **Exact originating template:** **NOT VERIFIED**. A top candidate is a similarity ranking, not proven document provenance.
- **Accuracy:** automated pipeline checks passed on the local test collection; metadata values were manually reviewed on only five sample documents, not the entire collection.
- **Synthetic tests:** three dummy DOCX files exercise CTSRP, PVA contact-list, and distributor-PVA processing. They are not authentic agreements or faithful completed copies of source templates.

## Project layout

```text
pva-data-extraction/
  config/
    settings.py
  documents/                   # Local PDF and DOCX inputs
  repository/
    template_repository.json
    template_signatures.json
  src/
    ingestion/                 # Common SourceDocument model + local folder source
    sharepoint/                # Certificate auth, REST client, SharePoint source (read-only)
    utils/
      pdf_parser.py
      docx_parser.py
      content_parser.py        # In-memory PDF/DOCX/XLSX/TXT/CSV parsing
    template_matching/
      rule_based_family_matcher.py
      template_fingerprint_matcher.py
      template_signature_matcher.py
      template_match_service.py
    extraction/
      metadata_extractor.py
      business_metadata.py     # Field-level metadata with evidence
    processing/
      bulk_processor.py
      document_pipeline.py     # Unified local/SharePoint pipeline CLI
      pipeline_test_runner.py
      template_identification_validator.py
      metadata_accuracy_validator.py
  tests/                       # pytest suite with synthetic fixtures
  docs/                        # Integration guide and milestone tracker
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

Status meanings:

- `PROCESSED`: parsing and metadata extraction completed without a processing exception. **Does not guarantee accurate values.**
- `SKIPPED`: no or insufficient extractable text.
- `ERROR`: processing failed; inspect `reason`.

`template` is intentionally empty until exact provenance is independently verified. `top_template_candidate` and its score, when available, are **unverified** and must not be interpreted as probabilities.

## Run local regression tests

```powershell
python -m src.processing.pipeline_test_runner
```

Output: `output/pipeline_test_report.json`.

Previously observed local baseline (45 documents): **21 processed, 24 skipped, 0 errors; 18 PASS, 0 FAIL, 1 NOT_VALIDATED, 1 NOT_TESTED**. These are historical test results, not guaranteed outcomes on a different input set.

The runner checks ingestion, outputs, selected family and metadata fixtures, DOCX processing, skip reasons, and whether unverified template candidates are being asserted as confirmed. It does **not** establish metadata accuracy for all documents or exact template provenance.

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

## Configuration

`config/settings.py` defines local input/output paths, repository paths, supported extensions, minimum PDF text threshold, and disabled SharePoint placeholders. Check it with:

```powershell
python config/settings.py
```

Paths may be overridden with the environment variables defined in that module. Never put credentials in the repository or commit them to source control.

## SharePoint and unified local pipeline

Read-only SharePoint ingestion uses the application certificate installed in the Windows Certificate Store (no secrets). Copy `.env.example` to `.env` and fill in the tenant ID, client ID and certificate thumbprint, then:

```powershell
python -m pytest tests
python -m src.processing.document_pipeline --source local --path documents
python -m src.processing.document_pipeline --source sharepoint --library ReferenceLibrary --list-only
python -m src.processing.document_pipeline --source sharepoint --library ReferenceLibrary --include-fields
```

Documents are processed in memory; originals are not saved. To match the SDEA document register (Excel) to SharePoint files, run `python -m src.processing.register_matching --register <path to .xlsx>`; add `--register <path>` to the pipeline to compare each document's register type with the pipeline classification. Scanned PDFs are read with Windows OCR by default (`--no-ocr` to skip); every value taken from OCR text is marked for review. Results are written to `output/pipeline_runs/` (git-ignored), including a visual `report.html` per run. The existing dashboard (`python demo/server.py`, http://127.0.0.1:8765) now has a **data source** selector showing the bulk-processor results or any pipeline run, plus a "Pipeline runs" page. Full options, output schema and limitations: [docs/SHAREPOINT_INTEGRATION.md](docs/SHAREPOINT_INTEGRATION.md). Changes to existing code and code origin: [docs/CHANGES_AND_CODE_ORIGIN.md](docs/CHANGES_AND_CODE_ORIGIN.md). OCR option: [docs/OCR_REPO_EVALUATION.md](docs/OCR_REPO_EVALUATION.md).

## Release checklist

- [x] Local text PDF and DOCX processing baseline demonstrated.
- [x] Batch CSV and JSON generation demonstrated.
- [x] Selected regression checks passed.
- [x] Confirm parser dependency imports (pypdf, python-docx, openpyxl) — see `requirements.txt`.
- [ ] Independently verify exact originating templates with genuine known pairs.
- [ ] Broaden metadata accuracy review if required for production.
- [x] Test SharePoint read-only ingestion (`<dev-site>`; <project-site> still returns HTTP 403).
- [ ] Review handling of sensitive document data and generated reports.

## Full run on all registered documents (one command)

`run_register_extraction.ps1` starts the dashboard and then processes every document listed in the register
(read-only SharePoint, in memory, OCR on, incremental so it can be resumed). Settings come from `.env`.

```powershell
powershell -ExecutionPolicy Bypass -File .\run_register_extraction.ps1            # all registered documents
powershell -ExecutionPolicy Bypass -File .\run_register_extraction.ps1 -MaxFiles 20   # trial run
```

While it runs, the dashboard shows progress and refreshes every 30 seconds. If the run stops, run the same
command again; documents already processed are skipped.

## Dashboard pages

Start with `python demo/server.py` and open http://127.0.0.1:8765

| Page | Shows |
|---|---|
| `/` Overview | Status counts, document families, document table; choose the bulk-processor results or any pipeline run |
| `/document` Document journey | Every pipeline step for one document, what happened and why, with the full stored record |
| `/fields` Field extraction | Which fields were extracted from which document, counts per file, link to template placeholders |
| `/data-model` Data structures | What is stored per document and per template, and how they are compared |
| `/runs` Pipeline runs | All runs with links to their HTML report and CSV |
| `/architecture` Architecture | Workflow, component, data-model and status diagrams |
