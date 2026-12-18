# Milestones & Action Tracker — SharePoint Metadata Extractor Integration

Branch: `feature/shiva-sharepoint-metadata-extractor` · Owner: Shiva · Last updated: 17 Dec 2026

Legend: ✅ Done · 🟡 In progress / partial · ⬜ Not started · ⛔ Blocked (needs someone else)

Technical details: [SHAREPOINT_INTEGRATION.md](./SHAREPOINT_INTEGRATION.md)

---

## Summary

| # | Milestone | Status | Evidence |
|---|---|---|---|
| M1 | Certificate authentication (Windows Certificate Store) | ✅ Done | Graph and SharePoint tokens obtained; `Sites.Selected` in SharePoint token |
| M2 | SharePoint REST access to `<dev-site>` | ✅ Done | Web, lists, libraries, listing, download all HTTP 200 |
| M3 | In-memory parsing (PDF, DOCX, XLSX, TXT, CSV) | ✅ Done | ReferenceLibrary: 19 processed / 24 OCR-required / 2 unsupported (before OCR) |
| M4 | Large-library inventory (list-view threshold) | ✅ Done | `SdeaLibrary`: {library files} files listed with ID-range queries |
| M5 | Integration into `pb-migration` on personal branch | ✅ Done | Branch created locally from `main` (5e683d0), no upstream set |
| M6 | Unified pipeline: local + SharePoint, same output schema | ✅ Done | `python -m src.processing.document_pipeline` |
| M7 | Classification vs template matching separated | ✅ Done | `template_match_service.py` |
| M8 | Field-level metadata with evidence and review status | ✅ Done | `business_metadata.py` (27 fields) |
| M9 | Automated tests | ✅ Done | 65 pytest tests passing (one runs real Windows OCR); bulk-processor output unchanged |
| M10 | Permission metadata | ⛔ Blocked | HTTP 403 reading role assignments with current grant |
| M11 | <project-site> `Templates Folder` access | ⛔ Blocked | HTTP 403 on site |
| M12 | OCR for scanned PDFs | ✅ Done | Windows OCR (adapted from `ocr` repo): local 46/48 processed, 0 left needing OCR; Fujisawa 11/11 fields ([details](./OCR_REPO_EVALUATION.md)) |
| M13 | Verified template provenance & metadata accuracy | 🟡 Partial | Ranking fixed to use document evidence only; SDEAs no longer forced onto PVA templates ([3.10](./CHANGES_AND_CODE_ORIGIN.md)); not yet verified against genuine known pairs |
| M14 | Code review, push, pull request | ⬜ Not started | Waiting for your approval — nothing has been pushed |
| M15 | Frontend for results | ✅ Done | Existing repo dashboard (`demo/`) shows any pipeline run via a data-source selector; plus `report.html` per run |
| M16 | Change log & code origin documented | ✅ Done | [CHANGES_AND_CODE_ORIGIN.md](./CHANGES_AND_CODE_ORIGIN.md) |
| M17 | Validator sync: SDEA register matching | ✅ Done | Ported `match_excel_sharepoint.py`; {register rows}/{register rows} register rows matched live, identical to validator; {unregistered files} SharePoint files not in Active register |
| M18 | Classifier accuracy vs register | 🟡 Issues found | Register sample of 60 files: 5 consistent, 6 mismatch (e-mails, memos, an MPTL labelled PVA agreement) |
| M19 | Field extraction screen | ✅ Done | Dashboard `/fields`: field coverage, fields extracted per document, document × field grid, per-field evidence and linked template placeholder; works on runs in progress |
| M21 | Full run on all registered documents | ✅ Done | 3,370 documents in 63 min, no errors: 2,106 processed (229 OCR), 668 too little text, 466 unsupported (mostly .msg e-mails), 130 duplicates |
| M22 | Document journey and data structures pages | ✅ Done | Dashboard `/document` (every step for every document, with explanations) and `/data-model` (document and template data structures, how they are compared) |
| M20 | Architecture diagrams | ✅ Done | [architecture.html](./architecture.html) (dashboard `/architecture`): source projects, workflow, components, sequence, data model and tables, status lifecycle (Mermaid, works offline) |

---

## ✅ Done — available now

### Authentication & access
- [x] Windows-certificate client assertion signing (no private-key export, no secrets) — `src/sharepoint/windows_cert_signer.ps1`
- [x] Token acquisition with caching, expiry refresh, and one automatic retry on HTTP 401 — `src/sharepoint/auth.py`
- [x] Clear authorization errors: HTTP 403 reported as "needs site-level Sites.Selected grant", never bypassed or retried

### SharePoint source (Mode A)
- [x] Library enumeration and file discovery with ID-range windows (threshold-safe) — `src/sharepoint/client.py`
- [x] Fixed prototype bug: HTTP 400 caused by `File_x0020_Size`; now uses `File/Length` with automatic minimal-field fallback
- [x] Retry with exponential backoff, `Retry-After` honored, throttling detected
- [x] Nested folders, folder scoping (`--folder`), system `Forms/` files excluded, duplicate IDs removed
- [x] File metadata: name, extension, URL, site, library, folder, size, created/modified, created/modified by, unique ID, version
- [x] Custom SharePoint columns (`--include-fields`) — verified 45/45
- [x] Content downloaded into memory only, with a size limit; originals never saved

### Local source (Mode B)
- [x] Recursive folder scan with relative paths — `src/ingestion/local_source.py`
- [x] Same parser, classifier, matcher, and extractor as SharePoint mode

### Processing
- [x] In-memory parser for PDF/DOCX/XLSX/TXT/CSV — `src/utils/content_parser.py`
- [x] Scanned PDFs read with Windows OCR (local, batched, in memory); OCR values flagged for review — `src/utils/windows_ocr.py`
- [x] Existing repository classifier and template matcher reused (no behavior change)
- [x] Template result: best candidate, alternatives, score, margin, confidence level, evidence, rule set, review flag
- [x] Business, SDEA, and additional fields with value, source, evidence, method, confidence, review status
- [x] Effective date vs execution date vs related-agreement date kept separate (Fujisawa regression test)
- [x] Duplicate-content detection (SHA-256), incremental mode, partial results saved per document
- [x] One failing file never stops the run

### Reporting, config, safety
- [x] JSON + CSV + JSONL + **visual HTML report** per run in `output/pipeline_runs/` (git-ignored)
- [x] Local dashboard: `python demo/server.py` → http://127.0.0.1:8765/runs lists every run and opens its report
- [x] Unsupported files explained in plain words (e.g. `1257_` and `1259_`: "File name has no extension; file is empty (0 bytes)")
- [x] `.env.example`, `PVA_*` settings, `.gitignore` for secrets, certificates, and generated results
- [x] `requirements.txt` updated with verified imports
- [x] 47 automated tests with synthetic fixtures only

---

## 🟡 In progress / partially done

| Item | What is done | What remains | Next action |
|---|---|---|---|
| Template provenance (M13) | Candidates ranked within family; synthetic exact-match tests pass | Validate against real document/template pairs; calibrate confidence thresholds | Collect 10–20 confirmed pairs from the business |
| Metadata accuracy | Rules + evidence on all fields; 5 documents manually reviewed previously | Broader manual review; extend `metadata_ground_truth.csv` | Review `results.csv` columns flagged `review_required` |
| SDEA support | SDEAs detected as document type; reported as `NO_TEMPLATE_FOR_DOCUMENT_TYPE` instead of a wrong PVA template | No SDEA model template or SDEA family in the template repository (26 local SDEAs affected) | Add SDEA model template(s) to `templates/` and rebuild repository |

---

## ⛔ Blocked — needs someone else

| Item | Blocker | Who can unblock | Ask |
|---|---|---|---|
| <project-site> `Templates Folder` (M11) | HTTP 403 on `https://<tenant>.sharepoint.com/teams/<project-site>` | SharePoint / Entra ID admin | Grant app `<app-registration>` **Sites.Selected Read** on the <project-site> site |
| Permission metadata (M10) | HTTP 403 on `HasUniqueRoleAssignments` / `RoleAssignments` | SharePoint admin | Decide whether permission reporting is needed; if yes, a higher site permission is required |
| Delegated / service-account access | Not established; not used | Project lead | Confirm whether only app-only certificate access is approved |

---

## ⬜ Next steps (not started)

1. [ ] Review this branch locally (`git diff main`), then approve push.
2. [ ] Push `feature/shiva-sharepoint-metadata-extractor` and open a pull request (only after approval).
3. [ ] Request <project-site> site grant (see Blocked).
4. [x] ~~Approve OCR integration~~ — approved and integrated 17 Dec 2026.
5. [ ] Ask the SharePoint owner whether the empty files `1257_` and `1259_` in ReferenceLibrary are placeholders that should hold documents.
5. [ ] Add SDEA model templates and a dedicated SDEA family.
6. [ ] Remove tracked `__pycache__/` files and decide on confidential PDFs/reports already committed to `main`.
7. [ ] Run `SdeaLibrary` full processing in batches with `--incremental` once scope is agreed.

---

## How to update this page

Change the status icon and move the item between sections when it changes.
Add evidence (command, count, or report name) for every item marked ✅.


