<#
Starts the local dashboard, then extracts text and metadata and matches templates for every
document in the document register (read-only SharePoint, processed in memory).

Settings come from pva-data-extraction\.env (see .env.example):
  PVA_TENANT_ID, PVA_CLIENT_ID, PVA_CERT_THUMBPRINT, PVA_SHAREPOINT_SITE_URL,
  PVA_SHAREPOINT_LIBRARY, PVA_DOCUMENT_REGISTER

Usage (from any folder in a VS Code terminal):
  powershell -ExecutionPolicy Bypass -File <path>\run_register_extraction.ps1
  ... -MaxFiles 20      trial run on the first 20 registered documents
  ... -NoOcr            skip OCR for scanned PDFs (much faster, scanned files stay ocr_required)
  ... -Full             process every document again (not incremental) - use for the release run
  ... -TextCache        keep parsed text so the run can be replayed (python -m src.processing.document_pipeline
                        --source replay --replay-run <run folder>) after rule or reference-data changes
  ... -SkipPreflight    do not run the read-only SharePoint preflight first

A read-only preflight (certificate, token, site, library, sample download, register) runs first and
stops the script if any check fails.
The run is incremental unless -Full: if it stops (Ctrl+C, network, sleep), run the same command again
and documents already processed are skipped.
#>
param(
    [int]$MaxFiles = 0,
    [switch]$NoOcr,
    [switch]$Full,
    [switch]$TextCache,
    [switch]$SkipPreflight,
    [int]$Port = 8765
)

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'

if (-not (Test-Path $python)) {
    Write-Host 'Creating virtual environment and installing requirements (first run only)...'
    python -m venv .venv
    & $python -m pip install -r requirements.txt
}
if (-not (Test-Path (Join-Path $PSScriptRoot '.env'))) {
    throw 'Missing .env. Copy .env.example to .env and fill in the SharePoint and register settings.'
}

# 0. Read-only preflight: stop before a long run if access, certificate or register is not ready.
if (-not $SkipPreflight) {
    & $python -m src.sharepoint.preflight
    if ($LASTEXITCODE -ne 0) { throw 'Preflight failed - see the FAIL lines above (nothing was processed).' }
}

# 1. Dashboard (separate minimized window so it keeps running during and after extraction).
$env:PVA_DEMO_PORT = "$Port"
$listening = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($listening) {
    Write-Host "Dashboard already running on port $Port."
} else {
    $server = Start-Process -FilePath $python -ArgumentList 'demo/server.py' -WorkingDirectory $PSScriptRoot `
        -WindowStyle Minimized -PassThru
    Start-Sleep -Seconds 2
    Write-Host "Dashboard started (process $($server.Id))."
}
Start-Process "http://127.0.0.1:$Port"
Write-Host "Dashboard: http://127.0.0.1:$Port  - select the newest 'Pipeline run'; it refreshes every 30 s."

# 2. Extraction, classification, template matching and metadata for registered documents.
$pipelineArgs = @('-m', 'src.processing.document_pipeline', '--source', 'sharepoint', '--register-only')
if (-not $Full) { $pipelineArgs += '--incremental' }
if ($TextCache) { $pipelineArgs += '--text-cache' }
if ($MaxFiles -gt 0) { $pipelineArgs += @('--max-files', "$MaxFiles") }
if ($NoOcr) { $pipelineArgs += '--no-ocr' }
& $python @pipelineArgs

Write-Host ''
Write-Host "Done. The dashboard is still running at http://127.0.0.1:$Port"
Write-Host 'To stop it, close its minimized window or run: Get-Process python | Where-Object { $_.Path -like "*pva-data-extraction*" } | Stop-Process'
