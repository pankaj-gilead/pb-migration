# PVA Document Processing Pipeline

## Purpose

A deterministic Python pipeline that reads the SDEA document repository (read-only, SharePoint or a local folder), classifies every document, ranks it against the model templates, and extracts the required business and SDEA metadata from the **agreements** (one per contract in the register), with evidence, confidence and review status for every value. The production entry point is `src/processing/document_pipeline.py`; how to run a production extraction is in [docs/PRODUCTION_RUNBOOK.md](docs/PRODUCTION_RUNBOOK.md). Architecture and schema: [docs/SHAREPOINT_INTEGRATION.md](docs/SHAREPOINT_INTEGRATION.md); progress: [docs/MILESTONES.md](docs/MILESTONES.md).

## Scope and limitations

- **Supported formats:** PDF (text and scanned), DOCX, XLSX, TXT, CSV, Outlook `.msg` and `.eml` e-mails. Short documents (memos, notifications) with at least `PVA_MIN_TEXT_CHARS` characters are processed and flagged `short_text`.
- **Scope:** template matching for **all** documents; business metadata only for documents the register types as `Agreement` (`--scope agreements`, the default). Without a register entry the classifier decides.
- **OCR:** scanned and near-empty PDF pages are read with the OCR engine built into Windows (local only; `--no-ocr` to switch off). Every value from OCR text is marked for review.
- **SDEA = PVA:** per the business clarification of 18 December, SDEA agreements are ranked against the PVA model templates (flagged `family_equivalence`, confidence capped at medium).
- **Exact originating template:** **NOT VERIFIED**. A top candidate is a similarity ranking, not proven provenance.
- **Vocabularies:** Third Party Type/Category and Nature of Relationship use the **provisional** vocabulary in `config/reference_data/vocabularies.json` until the SDA system lists are supplied; those values are always `inferred` / `review_required`.
- **Accuracy:** measured only against reviewed ground truth (`src/processing/ground_truth_validation.py`); see the runbook for the acceptance gate.
- **Out of scope:** legacy `.doc` files (2 in the register) and write-back to SharePoint.

## Project layout

```text
pva-data-extraction/
  config/
    settings.py                # All settings (environment-driven, no secrets)
    reference_data/            # products.json (SDEA product master), territories.json (SDEA country master),
                               # contract_locations.json / contract_products.json (countries and products
                               # per ContractID), vocabularies.json
  documents/                   # Local sample inputs
  repository/
    template_repository.json   # Model-template signatures and placeholders
  src/
    ingestion/                 # SourceDocument model, local source, document register
    sharepoint/                # Certificate auth, REST client, SharePoint source, preflight (read-only)
    utils/
      content_parser.py        # In-memory PDF/DOCX/XLSX/TXT/CSV/MSG/EML parsing
      windows_ocr.py           # Windows OCR bridge
    template_matching/
      rule_based_family_matcher.py   # Title / e-mail header / file name / weighted-rule classification
      template_match_service.py      # Template ranking (separate from classification)
    extraction/
      business_metadata.py     # Field-level metadata with evidence
      reference_data.py        # Product, territory and vocabulary matching
      metadata_extractor.py    # Legacy rule-based extractors (used by business_metadata)
    processing/
      document_pipeline.py     # Production pipeline CLI (local | sharepoint | replay)
      contract_enrichment.py   # Fills agreement gaps from same-contract MPTL/summary documents
      run_manifest.py          # Code revision, input hashes, settings, manifest.csv
      ground_truth_validation.py  # Accuracy and delta against reviewed/SDEA system data
      compare_runs.py          # Document-by-document run comparison (reproducibility)
      text_cache.py            # Opt-in parsed-text cache for replay
      register_matching.py     # Register vs SharePoint inventory report
      bulk_processor.py        # DEPRECATED legacy local path
  tests/                       # pytest suite with synthetic fixtures
  docs/                        # Runbook, integration guide, milestones
  output/                      # Generated reports (pipeline_runs/ and preflight/ are git-ignored)
```

## Setup (Windows PowerShell)

From the project root, using Python 3.13:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env     # fill in tenant, client, certificate thumbprint, site, library, register
python config/settings.py       # shows the non-sensitive settings in effect
python -m pytest                # synthetic tests only
```

`requirements.txt` lists only verified imports with the minimum tested versions. Your corporate installation policy takes precedence.

## Process documents

```powershell
# Read-only checks before any SharePoint run
python -m src.sharepoint.preflight

# All registered documents from SharePoint (agreement extraction + template matching for all)
python -m src.processing.document_pipeline --source sharepoint --register-only --text-cache

# A local folder
python -m src.processing.document_pipeline --source local --path documents
```

Results go to `output/pipeline_runs/<source>_<timestamp>/`: `results.json`, `results.csv`, `manifest.csv`, `report.html` and `run_info.json` (with the run manifest). Status meanings and the output schema are in [docs/SHAREPOINT_INTEGRATION.md](docs/SHAREPOINT_INTEGRATION.md). `processed` means extraction completed; it does **not** guarantee accurate values — check `review_status` per field.

## Accuracy and delta validation

```powershell
python -m src.processing.ground_truth_validation init --run output\pipeline_runs\<run> --out ground_truth.csv
python -m src.processing.ground_truth_validation validate --run output\pipeline_runs\<run> --truth ground_truth.csv
python -m src.processing.ground_truth_validation validate --run output\pipeline_runs\<run> --truth sdea_export.xlsx
```

`validate` accepts a reviewed worksheet or an SDEA system export (DocumentID or ContractID column plus field columns such as "Third Party Type", "Country/Territory", "Effective Date", "Products") and writes `validation/accuracy.json` and `validation/delta.csv` in the run folder.

## Reproducibility

```powershell
# Reprocess a run with the current rules from its cached text (no download), then compare
python -m src.processing.document_pipeline --source replay --replay-run output\pipeline_runs\<run>
python -m src.processing.compare_runs output\pipeline_runs\<run> output\pipeline_runs\<replay run>
```

## Legacy tools

`src/processing/bulk_processor.py`, `pipeline_test_runner.py`, `template_identification_validator.py` and `metadata_accuracy_validator.py` produced the historical reports in `output/*.json|csv` (45-document local baseline: 21 processed, 24 skipped). They are kept for reference only; use the pipeline and `ground_truth_validation` instead.

## Configuration

`config/settings.py` defines every setting and its environment variable (see `.env.example`). Never put credentials in the repository: authentication uses a certificate in the Windows Certificate Store.

## SharePoint access

Read-only ingestion uses the application certificate installed in the Windows Certificate Store (no secrets) and requires a `Sites.Selected` grant for the site. Documents are processed in memory; originals are never saved. Scanned PDFs are read with Windows OCR by default. The dashboard (`python demo/server.py`, http://127.0.0.1:8765) shows any pipeline run. Details: [docs/SHAREPOINT_INTEGRATION.md](docs/SHAREPOINT_INTEGRATION.md); code origin: [docs/CHANGES_AND_CODE_ORIGIN.md](docs/CHANGES_AND_CODE_ORIGIN.md); OCR: [docs/OCR_REPO_EVALUATION.md](docs/OCR_REPO_EVALUATION.md).

## Release checklist

- [x] Read-only SharePoint access verified by preflight (certificate, token, site, library, download, register).
- [x] Full register run with run manifest and per-document manifest (see the runbook for measured results).
- [x] Agreement-only extraction; template matching for all documents; SDEA ranked against PVA templates.
- [x] E-mail (.msg/.eml) and short-document processing; OCR of scanned and near-empty pages.
- [x] Ground-truth / SDEA-system delta tooling and run-to-run comparison.
- [x] Dependencies verified and pinned to tested minimum versions.
- [ ] Business review of a ground-truth sample meets the acceptance gate (runbook §5) — needs reviewers/SDEA export.
- [ ] Replace the provisional vocabularies with the SDA system lists (pending from the business).
- [ ] Independently verify exact originating templates with genuine known pairs (13–17 templates expected; HDA missing).
- [ ] Owner decision on confidential files already tracked in `documents/` and `output/`.

## Full run on all registered documents (one command)

`run_register_extraction.ps1` runs the read-only preflight, starts the dashboard and processes every document in the register (in memory, OCR on). Settings come from `.env`.

```powershell
powershell -ExecutionPolicy Bypass -File .\run_register_extraction.ps1 -Full -TextCache   # release run
powershell -ExecutionPolicy Bypass -File .\run_register_extraction.ps1                     # incremental / resume
powershell -ExecutionPolicy Bypass -File .\run_register_extraction.ps1 -MaxFiles 20        # trial run
```

While it runs, the dashboard shows progress and refreshes every 30 seconds. If the run stops, run the same
command again; documents already processed are skipped.

## Dashboard pages

Start with `python demo/server.py` and open http://127.0.0.1:8765

The dashboard is one app (latest finished run with a register; choose another run at the top). A sidebar
groups every view; the ☰ button hides it. All views follow the selected run.

| Group | View | Shows |
|---|---|---|
| Results | Overview | Agreements, % of matrix cells filled, complete rows, values to review; coverage bar per field; where values come from |
| Results | Extraction Matrix | One row per agreement, as in the SDEA system: Agreement · Medicinal Products and Territories List · Contact List · Supporting Documents (links to SharePoint) · Organization · Type · Version · Effective Date · Products · Countries (of Third Party) · Summary. Search, PVA/CTSRP and completeness filters, sorting, CSV export; hover a value for its source and evidence |
| Results | All Fields | Every required field of every agreement with source and review status |
| Results | Agreement Details | All extracted fields of one agreement with value, status, source/method and evidence, the system values of its contract, plus every linked document |
| Results | Review Queue | Values that need confirmation (inferred, OCR, from a related document), by field |
| Results | Missing Data | Agreements with an empty matrix field and the reason |
| Results | All Documents | Every document of the run: register type, classification (and whether it matches the register), status, closest template, scope |
| Results | Accuracy vs System | Match % per field against the system data (class, template class, organization, protocol, version, products, countries), optional comparison with another run, every difference to review |
| Pipeline | Pipeline Overview | Status counts, document families, document table of the run |
| Pipeline | Document Journey | Every pipeline step for one document, what happened and why, with the full stored record |
| Pipeline | Field Extraction | Which fields were extracted from which document, counts per file, link to template placeholders |
| Pipeline | Pipeline Runs | All runs with links to their HTML report and CSV |
| System | Architecture | Workflow, component, data-model and status diagrams |
| System | Data Model | What is stored per document and per template, and how they are compared |

The matrix is also written per run to `extraction_matrix.json` / `extraction_matrix.csv`
(`python -m src.processing.extraction_matrix --run output\pipeline_runs\<run>`).
Pipeline and System views can also be opened on their own (`/pipeline-overview`, `/document`, `/fields`,
`/runs`, `/architecture`, `/data-model`); `/classic` redirects to the Pipeline Overview view.
