"""Read-only SharePoint preflight: verify everything a production run needs, before running it.

    python -m src.sharepoint.preflight
    python -m src.sharepoint.preflight --library SDEADocumentRepository --skip-download

Checks (each PASS / FAIL / WARN / SKIP):
  1. configuration      tenant, client, thumbprint, site URL, library are set
  2. certificate        certificate is in the Windows store, has a private key, is not expiring
  3. token              app-only token can be acquired with the certificate
  4. site_access        the site can be read (Sites.Selected grant for this site)
  5. library            the library exists; item count
  6. enumeration        list items can be enumerated with the ID-range strategy
  7. download           one file can be downloaded into memory (nothing is written to disk)
  8. register           the document register can be read; rows, document types, duplicates

Only GET requests are sent; nothing is written to SharePoint. The report contains no secrets.
Results: output/preflight/preflight_<timestamp>.json; exit code 0 when no check FAILs.
"""

import argparse
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from config import settings

CERT_EXPIRY_WARNING_DAYS = 30


def _result(name, status, detail, **data):
    return {"check": name, "status": status, "detail": detail, **data}


def check_configuration(site_url, library):
    values = {"PVA_TENANT_ID": settings.SHAREPOINT_TENANT_ID, "PVA_CLIENT_ID": settings.SHAREPOINT_CLIENT_ID,
              "PVA_CERT_THUMBPRINT": settings.SHAREPOINT_CERT_THUMBPRINT,
              "PVA_SHAREPOINT_SITE_URL": site_url, "PVA_SHAREPOINT_LIBRARY": library}
    missing = [name for name, value in values.items() if not value]
    if missing:
        return _result("configuration", "FAIL", f"Missing: {', '.join(missing)}")
    return _result("configuration", "PASS", "All required settings are present", site_url=site_url,
                   library=library)


def check_certificate(runner=subprocess.run):
    thumbprint = settings.SHAREPOINT_CERT_THUMBPRINT
    if not thumbprint:
        return _result("certificate", "SKIP", "No thumbprint configured")
    store = settings.SHAREPOINT_CERT_STORE.rstrip("\\")
    script = (f"$c = Get-Item -LiteralPath '{store}\\{thumbprint}' -ErrorAction SilentlyContinue; "
              "if (-not $c) { 'MISSING' } else { '{0}|{1}' -f $c.HasPrivateKey, $c.NotAfter.ToString('o') }")
    try:
        completed = runner(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return _result("certificate", "FAIL", f"Could not query the certificate store: {type(exc).__name__}")
    output = (completed.stdout or "").strip()
    if not output or output == "MISSING":
        return _result("certificate", "FAIL", f"Certificate not found in {store}")
    has_key, not_after = output.split("|", 1)
    expires = datetime.fromisoformat(not_after.strip())
    if expires.tzinfo is None:
        expires = expires.astimezone()
    days_left = (expires - datetime.now(timezone.utc)).days
    if has_key.strip().lower() != "true":
        return _result("certificate", "FAIL", "Certificate has no usable private key", expires=expires.isoformat())
    if days_left < 0:
        return _result("certificate", "FAIL", "Certificate has expired", expires=expires.isoformat())
    status = "WARN" if days_left < CERT_EXPIRY_WARNING_DAYS else "PASS"
    return _result("certificate", status, f"Private key present; expires in {days_left} days",
                   expires=expires.isoformat(), days_left=days_left)


def run_preflight(site_url, library, register_path=None, download=True, sample_items=50,
                  client=None, token_provider=None, cert_runner=subprocess.run):
    results = [check_configuration(site_url, library), check_certificate(cert_runner)]
    if results[0]["status"] == "FAIL":
        return results

    from src.sharepoint.auth import AuthenticationError, WindowsCertificateTokenProvider
    from src.sharepoint.client import SharePointAccessDenied, SharePointClient

    try:
        token_provider = token_provider or WindowsCertificateTokenProvider.from_settings()
        client = client or SharePointClient(site_url, token_provider, max_retries=settings.SHAREPOINT_MAX_RETRIES,
                                            timeout=settings.SHAREPOINT_TIMEOUT_SECONDS,
                                            page_size=settings.SHAREPOINT_PAGE_SIZE,
                                            id_window=settings.SHAREPOINT_ID_WINDOW)
        token_provider.get_token(client.scope)
        results.append(_result("token", "PASS", "App-only token acquired with the certificate"))
    except (AuthenticationError, ValueError) as exc:
        results.append(_result("token", "FAIL", str(exc)[:300]))
        return results

    def guarded(name, func):
        try:
            return func()
        except SharePointAccessDenied as exc:
            results.append(_result(name, "FAIL",
                                   f"Access denied - ask IT for a Sites.Selected grant: {str(exc)[:200]}"))
        except Exception as exc:
            results.append(_result(name, "FAIL", f"{type(exc).__name__}: {str(exc)[:300]}"))
        return None

    web = guarded("site_access", client.web_info)
    if web is None:
        return results
    results.append(_result("site_access", "PASS", f"Site readable: {web.get('Title')}"))

    lib = guarded("library", lambda: client.get_library(library))
    if lib is None:
        return results
    results.append(_result("library", "PASS", f"Library found with {lib.get('ItemCount')} items",
                           item_count=lib.get("ItemCount")))

    def enumerate_sample():
        files = []
        for item in client.iter_library_items(lib["Id"]):
            if item.get("FileSystemObjectType") == 0:
                files.append(item)
            if len(files) >= sample_items:
                break
        return files

    files = guarded("enumeration", enumerate_sample)
    if files is None:
        return results
    results.append(_result("enumeration", "PASS" if files else "WARN",
                           f"{len(files)} files enumerated (sample limit {sample_items})"))

    if not download:
        results.append(_result("download", "SKIP", "Skipped (--skip-download)"))
    elif files:
        first = files[0]
        data = guarded("download", lambda: client.download(first.get("FileRef"), settings.MAX_FILE_MB * 1024 * 1024))
        if data is not None:
            results.append(_result("download", "PASS", f"Downloaded {len(data)} bytes into memory (not saved)",
                                   file_name=first.get("FileLeafRef")))
            del data
    results.append(check_register(register_path))
    results.append(_result("requests", "PASS", f"{client.request_count} read-only GET requests sent",
                           request_count=client.request_count))
    return results


def check_register(register_path):
    if not register_path:
        return _result("register", "SKIP", "No register configured (PVA_DOCUMENT_REGISTER)")
    from src.ingestion.document_register import RegisterIndex, load_register
    try:
        rows = load_register(register_path)
    except Exception as exc:
        return _result("register", "FAIL", f"{type(exc).__name__}: {str(exc)[:300]}")
    index = RegisterIndex(rows)
    types = Counter(str(r.get("DocumentType") or "").strip() or "(blank)" for r in rows)
    agreements = sum(1 for r in rows if str(r.get("DocumentType") or "").strip().casefold()
                     in settings.REGISTER_AGREEMENT_TYPES)
    status = "WARN" if index.duplicates else "PASS"
    return _result("register", status, f"{len(rows)} rows, {len(index.by_id)} unique DocumentIDs, "
                                       f"{agreements} agreements in extraction scope",
                   rows=len(rows), unique_document_ids=len(index.by_id), agreements_in_scope=agreements,
                   document_types=dict(types), duplicate_document_ids=sorted(index.duplicates)[:50])


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read-only SharePoint preflight checks.")
    parser.add_argument("--site-url", default=settings.SHAREPOINT_SITE_URL)
    parser.add_argument("--library", default=settings.SHAREPOINT_LIBRARY)
    parser.add_argument("--register", default=str(settings.DOCUMENT_REGISTER_FILE or "") or None)
    parser.add_argument("--skip-download", action="store_true")
    parser.add_argument("--output", default=str(settings.OUTPUT_FOLDER / "preflight"))
    args = parser.parse_args(argv)

    started = datetime.now(timezone.utc)
    results = run_preflight(args.site_url, args.library, args.register, download=not args.skip_download)
    for item in results:
        print(f"{item['status']:5} {item['check']:13} {item['detail']}")
    failed = [r for r in results if r["status"] == "FAIL"]
    report = {"started_at_utc": started.isoformat(), "site_url": args.site_url, "library": args.library,
              "overall": "FAIL" if failed else "PASS", "checks": results}
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"preflight_{started.strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(f"\nOverall: {report['overall']}  Report: {path}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
