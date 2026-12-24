# Production Runbook — SDEA Document Extraction

How to run, validate and accept a production extraction of the SDEA document repository.
Everything is read-only towards SharePoint; originals are processed in memory and never saved.

## 1. Requirements covered

| Requirement (meetings / e-mails, Nov–Dec 2026) | Implementation |
|---|---|
| Read the SDEA repository (3,370 registered documents) from SharePoint with certificate authentication | `src/sharepoint/*`, `--source sharepoint --register-only` |
| Template mapping for **all** document types (agreements, contact lists, summaries, MPTLs, checklists, …) | Classification + template ranking for every processed document |
| Data extraction for the **agreements** only (register `DocumentType = Agreement`) | `--scope agreements` (default); other documents keep only `type_of_document` |
| Metadata: Third Party Type, Third Party Category, Country/Territory, Nature of Relationship, Therapeutic Area, Service Line Category, Type of Document | `business_metadata.py` + `config/reference_data/` |
| SDEA metadata: Main Business Agreement, Organization, Protocol, Effective Date, Products (multi-product) | `business_metadata.py`, product catalog `products.json` (aligned with the SDEA product master; products reported by master name) |
| Country/Territory: SDEA country master; each contract's registered countries (`contract_locations.json`) searched in its documents and compared with the extracted territory | `reference_data.py`, `business_metadata._apply_contract_countries`, matrix `countries_registered` / `countries_check` |
| Products: each contract's registered products (`contract_products.json`, ProductIDs of the product master) searched in its documents (brand, INN, development or SDEA code) and compared with the extracted products | `business_metadata._apply_contract_products`, matrix `products_registered` / `products_check` |
| Contract class (`contract_classes.json`, register Classtype first) decides the agreement/contact-list family, so templates and extraction rules follow the class; contract master (`contract_master.json`) organization and protocol searched in each agreement; accuracy of a run against all SDEA system data | `template_match_service.align_with_contract_class`, `business_metadata._apply_contract_master`, `register_accuracy.py` |
| Text normalization before matching: ®/™ and superscript footnote markers removed, typographic dashes/quotes, ligatures, full-width and invisible characters normalized; names match with or without accents, hyphens or spaces in codes (GS-7977 / GS 7977 / GS7977), any letter case (short abbreviations such as TDF stay upper case) | `src/utils/text_normalize.py`, `reference_data._phrase_pattern` |
| Obligations and financial information (contract values, annual amounts) | `contractual_obligations`, `financial_terms` fields |
| PVA and SDEA are the same document type; CTSRP is a primary contract with child documents | SDEA ranked against PVA templates; agreement gaps filled from same-contract documents (`contract_enrichment.py`) |
| Scanned PDFs (OCR) | Windows built-in OCR (local); every OCR value marked for review |
| Validate against existing SDEA system data and identify the delta | `ground_truth_validation.py validate` → `accuracy.json`, `delta.csv` |
| Map to SDA system values for third-party type/category and relationship | Provisional vocabulary `vocabularies.json` — **replace with the SDA lists when supplied** |

## 2. One-time setup

```powershell
cd <repo>\pva-data-extraction
python -m venv .venv; .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env   # PVA_TENANT_ID, PVA_CLIENT_ID, PVA_CERT_THUMBPRINT,
                              # PVA_SHAREPOINT_SITE_URL, PVA_SHAREPOINT_LIBRARY, PVA_DOCUMENT_REGISTER
python -m pytest              # synthetic tests only
```

The certificate must be installed in `Cert:\CurrentUser\My` with its private key, and the app needs a
`Sites.Selected` grant on the site. No secret, password or PFX is stored anywhere.

## 3. Production run

```powershell
# 1. Read-only preflight: configuration, certificate (incl. expiry), token, site, library,
#    enumeration, one in-memory download, register. Stops here if anything FAILs.
python -m src.sharepoint.preflight

# 2. Full run over the register (non-incremental for a release run), keeping parsed text for replay
python -m src.processing.document_pipeline --source sharepoint --register-only --text-cache

#    or, with the dashboard and preflight in one command:
powershell -ExecutionPolicy Bypass -File .\run_register_extraction.ps1 -Full -TextCache
```

Output: `output/pipeline_runs/sharepoint_<UTC timestamp>/`

| File | Content |
|---|---|
| `results.json` | Run info with **manifest** (git commit, uncommitted changes, Python/package versions, SHA-256 of template repository, reference data and register, settings) and one record per document |
| `results.csv` | One row per document; business fields as columns (agreements) |
| `manifest.csv` | Register DocumentID, file, content SHA-256, status, family, type, template, scope |
| `report.html` | Visual report (also in the dashboard: `python demo/server.py`) |
| `results.partial.jsonl` | Written per document while running (survives interruptions) |

`run.register_coverage` lists register documents not found in the library; `run.errors` must be empty.

## 4. Re-running after rule or reference-data changes (no download)

```powershell
python -m src.processing.document_pipeline --source replay --replay-run output\pipeline_runs\<run>
python -m src.processing.compare_runs output\pipeline_runs\<run> output\pipeline_runs\<replay run>
```

Replay reprocesses exactly the same text, so differences come only from the change. Replaying with
unchanged code reproduces the run (no differences) — this is the reproducibility check.
The text cache (`output/pipeline_runs/text_cache/`) holds confidential text: delete it when the
project no longer needs replays.

## 5. Accuracy validation and acceptance gate

```powershell
# a) Review worksheet for the run's agreements (extracted value next to an empty expected value)
python -m src.processing.ground_truth_validation init --run output\pipeline_runs\<run> --out ground_truth.csv
#    Reviewers: <field>__expected (lists separated by ';'), <field>__status = VALUE | NOT_APPLICABLE

# b) Score against the reviewed worksheet, or directly against an SDEA system export
python -m src.processing.ground_truth_validation validate --run output\pipeline_runs\<run> --truth ground_truth.csv
python -m src.processing.ground_truth_validation validate --run output\pipeline_runs\<run> --truth sdea_export.xlsx
```

`validation/accuracy.json`: per-field accuracy (exact match), list precision/recall, and accuracy split
by the extractor's own `review_status`. `validation/delta.csv`: every field where the extraction and the
truth differ — the delta to review against the existing SDEA information.

**Acceptance gate (proposed; confirm with the business):**

1. Preflight PASS and a full run with `run.errors` empty.
2. Ground truth for a stratified sample of at least 60 agreements (≥ 20 PVA/SDEA, ≥ 20 CTSRP,
   ≥ 10 scanned/OCR), reviewed by the business.
3. Fields with `review_status = accepted` reach ≥ 95 % accuracy; required fields overall ≥ 85 %
   coverage-adjusted accuracy. Fields below the bar stay in mandatory manual review.
4. Provisional vocabularies replaced by the SDA lists (or their values explicitly accepted).
5. Replay of the release run reproduces it (`compare_runs` reports 0 differences).

Values with `review_status = review_required` (inferred, OCR, conflicting, low confidence) must be
confirmed by a reviewer before they update the SDEA system.

## 6. Measured results (live, read-only, 21 December 2026)

**Preflight** (`output/preflight/preflight_20261221_115252.json`): all 9 checks PASS — certificate with
private key (expires in 324 days), app-only token, site *PVA PSMF DEV SITE*, library
*SDEADocumentRepository* (10,130 items), enumeration, in-memory download, register (3,370 rows,
3,370 unique DocumentIDs, **716 agreements**; the meeting's "717" is 716 in the supplied register).

**Full register run** `sharepoint_20261221_115312` — 81 minutes, 3,390 read-only requests, `errors: []`,
register coverage 3,370 / 3,370 found (0 missing). Final rules applied by replay
`replay_20261221_145536` (same text, current code); replaying twice with the same code gives **0 differences**.
(These run folders were removed in the 23 Dec clean-up; the current replay source is the 22 Dec full run
`sharepoint_20261222_094649` and the accuracy baseline is `replay_20261222_110608` — see docs/COMMANDS.md.)

| Processing status (3,370 registered documents) | 18 Dec baseline | 21 Dec |
|---|---:|---:|
| processed | 2,106 | **3,062** |
| unsupported_format | 466 (427 .msg, 35 .eml) | **4** (2 legacy .doc, 2 empty files) |
| insufficient_text (< 200 characters after OCR) | 668 | **160** |
| duplicate_content (byte-identical) | 130 | 144 |

Classification agrees with the register's DocumentType (template mapping, all documents):

| Register type | 18 Dec consistent | 21 Dec consistent |
|---|---:|---:|
| Agreement (716) | 689 | **696** |
| Summary (1,917 — memos, e-mails, LOIs, ACRDs, summaries) | 68 | **1,554** |
| Contact List (658) | 601 | **631** |
| Medicinal Product / MPTL (79) | 6 | **78** |

Agreements: 707 of 716 processed (9 are byte-identical duplicates of another registered document).
Field coverage on the 707 agreements (filled = a value with evidence; *accepted* = explicit, medium/high
confidence; everything else is `review_required`):

| Field | 18 Dec filled | 21 Dec filled | 21 Dec accepted |
|---|---:|---:|---:|
| Third Party Type | 452 | 627 | 0 (provisional vocabulary) |
| Third Party Category | 0 | 627 | 0 (provisional vocabulary) |
| Country/Territory | 20 | **590** | 298 |
| Nature of Relationship | 624 | 655 | 0 (provisional vocabulary) |
| Therapeutic Area | 96 | **673** | 0 (product mapping) |
| Service Line Category | 679 | 691 | 568 |
| Type of Document | 697 | 702 | 574 |
| Main Business Agreement | 466 | 466 | 386 |
| Organization | 680 | 680 | 461 |
| Protocol | 424 | 424 | 385 (CTSRPs; PVAs have none) |
| Effective Date | 566 | **619** | 421 |
| Products | 96 | **676** | 501 |
| Third Party Name | 383 | **700** | 436 |
| Contractual obligations | — | 649 | review only |
| Financial terms | — | 8 | review only (PV agreements rarely state amounts) |

253 agreement fields were filled from documents of the same contract (MPTL, summaries, ACRDs, contact lists).
Coverage is not accuracy: accuracy is established only by §5. A 707-row review worksheet was generated
in the run folder (`ground_truth_worksheet.csv`, git-ignored).

## 7. Data extraction matrix (minimum data set)

The business's minimum data set is the SDEA system's contract view: one row per agreement with its
linked documents and **Organization, Type, Version, Effective Date, Products, Countries (of Third Party)**.
`src/processing/extraction_matrix.py` builds it from a run (automatically at the end of every run with a
register): documents are grouped by the register ContractID; MPTLs, contact lists, ACRDs and summaries of
the same contract fill what the agreement does not state (e.g. distributor products from the latest MPTL,
CTSRP countries from the ACRD). Every cell records its source and whether it needs review.

Measured on the 21 Dec run (716 agreements, replay `replay_20261221_145536`):

| Field | Filled | Needs review |
|---|---:|---:|
| Organization | 705 (98.5 %) | 272 |
| Type | 716 (100 %) | 207 |
| Version | 671 (93.7 %; termination letters shown as N/A) | 131 |
| Effective Date | 673 (94.0 %) | 250 |
| Products | 679 (94.8 %) | 192 |
| Countries (of Third Party) | 628 (87.7 %) | 328 |

553 agreements have all six fields. The remaining gaps are listed with their reason in the UI's
**Missing Data** tab (mostly old CTSRPs and termination letters that do not state the value).
View it in the dashboard (`python demo/server.py`, http://127.0.0.1:8765, tabs Overview · Extraction
Matrix · Agreement Details · Review Queue · Missing Data · All Documents) or open
`extraction_matrix.csv` in the run folder.

## 8. Known limitations and open dependencies

| Item | Status | Owner |
|---|---|---|
| SDA system lists for Third Party Type/Category, Nature of Relationship | Provisional vocabulary in use | Business (Etisri) |
| Production metadata snapshots for cross-validation | Tool ready (`validate`); data not yet supplied | Business (Etisri) |
| Complete template list (13–17), HDA template | Template repository has 16 templates; HDA missing | Business (Shakti) |
| Exact originating-template provenance | Not verified (ranking only) | Needs genuine document/template pairs |
| Legacy `.doc` (2 registered documents) | Not supported | — |
| Permission metadata | Needs a broader grant than `Sites.Selected` Read | IT |
