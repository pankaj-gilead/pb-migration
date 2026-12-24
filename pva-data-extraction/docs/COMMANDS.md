# Command reference (VS Code terminal, Windows PowerShell)

Open `C:\Users\stripathi9\Documents\pb-migration` in VS Code, then **Terminal → New Terminal**.
New terminals open in the `pva-data-extraction` folder (workspace setting); **every command below runs from
that folder**. The prompt must end in `\pva-data-extraction>`; if it ends in `\pb-migration>`, run the `cd`
line first, otherwise `python -m src...` fails with "No module named 'src'". Use **one terminal for runs** and
**a second terminal for the dashboard** (the dashboard keeps its terminal busy until you press `Ctrl+C`).

## 1. Every new terminal

```powershell
cd C:\Users\stripathi9\Documents\pb-migration\pva-data-extraction
.\.venv\Scripts\Activate.ps1
```

If activation is blocked once: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`
Run one command per line (pasting two lines with a trailing comment joins them into one PowerShell input).

## 2. First-time setup (only on a new machine)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env        # then fill in tenant, client, certificate, site, library, register path
python config\settings.py          # shows the settings in effect (no secrets)
```

## 3. Check everything works (no SharePoint, no pipeline)

```powershell
python -m pytest -q                    # automated tests
python -m src.sharepoint.preflight     # read-only Sh arePoint checks: certificate, token, site, library, register
```

## 4. Typical cycle after a rule or mapping change (about 7 minutes, no download)

What is kept in `output\pipeline_runs`:

| Folder | Why it is kept |
|---|---|
| `sharepoint_20261222_094649` | Newest full SharePoint run: the **replay source** (document list, register matches) |
| `text_cache` | Text of every downloaded document (**confidential**): replays need it, so nothing is downloaded again |
| `replay_20261222_110608` | **Baseline**: the run the accuracy of new runs is compared with |

```powershell
# 1. Tests
python -m pytest -q

# 2. Re-extract every document with the current rules and reference data
python -m src.processing.document_pipeline --source replay --replay-run output\pipeline_runs\sharepoint_20261222_094649

# 3. Accuracy of the new run against the SDEA system data, next to the baseline
$new = (Get-ChildItem output\pipeline_runs -Directory -Filter replay_* | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
python -m src.processing.register_accuracy --run $new --compare output\pipeline_runs\replay_20261222_110608

# 4. Look at the results (second terminal), then open http://127.0.0.1:8765
python demo\server.py
```

Step 3 prints the match % per field (class, template class, organization, protocol, version, products,
countries) for the new run and the baseline, and writes `register_accuracy_differences.csv` in the new run
folder. The same is in the dashboard under **Results → Accuracy vs System** ("Compare with" the baseline).

## 5. Dashboard

```powershell
python demo\server.py
```

Open http://127.0.0.1:8765 in Edge or Chrome. Stop with `Ctrl+C`. One app; the sidebar groups every view and
all views follow the run chosen at the top (☰ hides the sidebar):

| Group | Views |
|---|---|
| Results | Overview · Extraction Matrix · All Fields · Agreement Details · Review Queue · Missing Data · All Documents · Accuracy vs System |
| Pipeline | Pipeline Overview · Document Journey · Field Extraction · Pipeline Runs |
| System | Architecture · Data Model |

Restart the dashboard after a new run or a code change. The first page load of a large run takes about 20 seconds.

## 6. Full run from SharePoint (about 80 minutes; only when documents changed)

```powershell
# All registered documents, keeps their text for replays
python -m src.processing.document_pipeline --source sharepoint --register-only --text-cache

# Same, plus preflight and dashboard in one command
powershell -ExecutionPolicy Bypass -File .\run_register_extraction.ps1 -Full -TextCache

# Trial run on 20 documents
powershell -ExecutionPolicy Bypass -File .\run_register_extraction.ps1 -MaxFiles 20

# Resume an interrupted run (skips documents already processed)
powershell -ExecutionPolicy Bypass -File .\run_register_extraction.ps1

# Local folder instead of SharePoint
python -m src.processing.document_pipeline --source local --path documents
```

After a new full SharePoint run, use its folder as the `--replay-run` source in section 4.

## 7. Other reports

```powershell
# Rebuild the extraction matrix (CSV/JSON) of a run
python -m src.processing.extraction_matrix --run output\pipeline_runs\<run folder>

# Compare two runs document by document
python -m src.processing.compare_runs output\pipeline_runs\<run A> output\pipeline_runs\<run B>

# Accuracy of one run against the SDEA system data (no comparison)
python -m src.processing.register_accuracy --run output\pipeline_runs\<run>

# Reviewer worksheet: create it, fill the expected values, then score it (or score an SDEA system export)
python -m src.processing.ground_truth_validation init --run output\pipeline_runs\<run> --out ground_truth.csv
python -m src.processing.ground_truth_validation validate --run output\pipeline_runs\<run> --truth ground_truth.csv
```

## 8. Reference data (SDEA system lists)

The rules search documents for the values in `config\reference_data`:

| File | Content |
|---|---|
| `territories.json` | Country master (names, aliases, flags, map codes) |
| `products.json` | Product catalog aligned with the product master (master names, molecules) |
| `contract_classes.json` | ContractID → PVA / CTSRP |
| `contract_locations.json` | ContractID → registered countries |
| `contract_products.json` | ContractID → registered products |
| `contract_master.json` | ContractID → organization, type, current version, protocol, study |

After replacing one of them with a newer SDEA export, run the cycle in section 4.

## 9. Code checks

```powershell
python -m pytest -q
```

VS Code checks the code with two tools:

| Tool | Config | Setting |
|---|---|---|
| Pylint (style and bugs) | `pva-data-extraction\.pylintrc` | 120-character lines, project imports, project conventions |
| Pylance (types) | `pyrightconfig.json` in the repository root | `standard` type checking |

`strict` type checking is not used for this project: the code has no type annotations, so strict mode reports
about 7,800 "type unknown" errors that are not defects (the repository config overrides a user-level
`"python.analysis.typeCheckingMode": "strict"`). If the Problems panel shows stale entries, save the file or run
**Developer: Reload Window**.

Same checks from the terminal (from the repository root `pb-migration`):

```powershell
npx --yes pyright --pythonpath pva-data-extraction\.venv\Scripts\python.exe
```

## 10. SharePoint document fetcher only

```powershell
python -m src.sharepoint.fetch_documents --check                  # access check
python -m src.sharepoint.fetch_documents                          # list files to a CSV (no download)
python -m src.sharepoint.fetch_documents --download downloads     # download the files
```

The fetcher is on branch `feature/sharepoint-certificate-fetcher`, folder
`C:\Users\stripathi9\Documents\pb-migration-sharepoint`, and in `sharepoint_certificate_fetcher.zip`;
run these commands there.

## 11. Where results are

| What | Where |
|---|---|
| Run results (JSON, CSV, HTML report, matrix) | `output\pipeline_runs\<source>_<timestamp>\` |
| Extraction matrix for Excel | `output\pipeline_runs\<run>\extraction_matrix.csv` |
| Accuracy against the SDEA system | `output\pipeline_runs\<run>\register_accuracy.json`, `register_accuracy_differences.csv` |
| Preflight reports | `output\preflight\` |
| Cached text (confidential; delete when the project ends) | `output\pipeline_runs\text_cache\` |

## 12. Clean up old runs

Keep the replay source, `text_cache` and the baseline; delete other run folders:

```powershell
$keep = 'sharepoint_20261222_094649','replay_20261222_110608','text_cache'
Get-ChildItem output\pipeline_runs | Where-Object { $keep -notcontains $_.Name } | Remove-Item -Recurse -Force
```

## 13. Stop things

- Dashboard or a run in the terminal: `Ctrl+C`
- Something left in the background:
  ```powershell
  Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -match 'demo\\server.py|document_pipeline' } | ForEach-Object { Stop-Process -Id $_.ProcessId }
  ```
