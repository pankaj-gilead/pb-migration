"""Match a document register (Excel/CSV) to SharePoint or local files.

Ported from sharepoint-access-validator/src/match_excel_sharepoint.py.

Examples (from the pva-data-extraction folder):

    # Live, read-only listing of the SharePoint library (no downloads)
    python -m src.processing.register_matching --register "C:\\path\\document_register.xlsx" `
        --library SdeaLibrary

    # From a saved inventory: a pipeline run (results.json / results.csv)
    # or the validator's paginated_files_*.csv
    python -m src.processing.register_matching --register register.xlsx --inventory results.json

Outputs go to output/register_matching/<timestamp>/ (git-ignored):
all_matching_results.csv, one CSV per status, not_in_register.csv, matching_summary.csv/json.
"""

import argparse
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from config import settings
from src.ingestion.document_register import load_register, match_register

RESULT_FIELDS = ["register_row", "document_id", "contract_id", "register_name", "register_document_type",
                 "status", "candidate_count", "file_name", "file_path", "file_url"]
STATUS_FILES = {"MATCHED": "matched_documents.csv", "REVIEW_NAME": "review_name_mismatches.csv",
                "MISSING": "missing_documents.csv", "MISSING_ID": "missing_ids.csv",
                "AMBIGUOUS": "ambiguous_documents.csv"}


def _write_csv(path, rows, fields):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def files_from_inventory(path, library=None):
    """Read files from a pipeline results.json/results.csv or a validator inventory CSV."""
    path = Path(path)
    items = []
    if path.suffix.lower() == ".json":
        report = json.loads(path.read_text(encoding="utf-8"))
        for doc in report.get("documents", []):
            f = doc.get("file") or {}
            items.append({"file_name": f.get("file_name"), "library": f.get("location_library"),
                          "path": f.get("location_server_relative_url") or f.get("relative_path"),
                          "url": f.get("location_url")})
    else:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                items.append({"file_name": row.get("file_name"),
                              "library": row.get("library") or row.get("location_library"),
                              "path": row.get("file_path") or row.get("relative_path"),
                              "url": row.get("file_url") or row.get("location_url")})
    if library:
        items = [i for i in items if not i.get("library") or str(i["library"]).casefold() == library.casefold()]
    return items


def files_from_sharepoint(site_url, library, folder=""):
    from src.sharepoint.auth import WindowsCertificateTokenProvider
    from src.sharepoint.client import SharePointClient
    from src.sharepoint.sp_reader import iter_sharepoint_documents

    client = SharePointClient(site_url, WindowsCertificateTokenProvider.from_settings(),
                              max_retries=settings.SHAREPOINT_MAX_RETRIES,
                              timeout=settings.SHAREPOINT_TIMEOUT_SECONDS,
                              page_size=settings.SHAREPOINT_PAGE_SIZE, id_window=settings.SHAREPOINT_ID_WINDOW)
    return [{"file_name": d.file_name, "library": library, "path": d.location.get("server_relative_url"),
             "url": d.location.get("url")} for d in iter_sharepoint_documents(client, library, folder=folder)]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Match a document register to SharePoint/local files.")
    parser.add_argument("--register", default=str(settings.DOCUMENT_REGISTER_FILE or ""),
                        help="Register .xlsx/.csv with DocumentID and Name columns (default: PVA_DOCUMENT_REGISTER)")
    parser.add_argument("--sheet", help="Excel sheet (default: Sheet1)")
    parser.add_argument("--inventory", help="Saved inventory: pipeline results.json/.csv or validator CSV")
    parser.add_argument("--site-url", default=settings.SHAREPOINT_SITE_URL)
    parser.add_argument("--library", default=settings.REGISTER_LIBRARY,
                        help="SharePoint library holding the registered files (default: PVA_REGISTER_LIBRARY)")
    parser.add_argument("--folder", default="")
    parser.add_argument("--output", help="Output folder (default: output/register_matching)")
    args = parser.parse_args(argv)

    if not args.register:
        parser.error("--register is required (or set PVA_DOCUMENT_REGISTER)")
    register = load_register(args.register, args.sheet)
    if args.inventory:
        files, source = files_from_inventory(args.inventory, args.library), f"inventory:{Path(args.inventory).name}"
    else:
        if not args.site_url:
            parser.error("--site-url (or PVA_SHAREPOINT_SITE_URL) is required without --inventory")
        if not args.library:
            parser.error("--library (or PVA_REGISTER_LIBRARY) is required without --inventory")
        files, source = files_from_sharepoint(args.site_url, args.library, args.folder), "sharepoint"

    results, unregistered, summary = match_register(register, files)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out = Path(args.output) if args.output else settings.OUTPUT_FOLDER / "register_matching"
    run_dir = out / stamp
    run_dir.mkdir(parents=True, exist_ok=True)
    _write_csv(run_dir / "all_matching_results.csv", results, RESULT_FIELDS)
    for status, name in STATUS_FILES.items():
        _write_csv(run_dir / name, [r for r in results if r["status"] == status], RESULT_FIELDS)
    _write_csv(run_dir / "not_in_register.csv", unregistered, ["file_name", "file_path", "file_url", "reason"])
    summary.update(source=source, library=args.library, register=Path(args.register).name,
                   generated_at_utc=datetime.now(timezone.utc).isoformat())
    _write_csv(run_dir / "matching_summary.csv", [{"metric": k, "count": v} for k, v in summary.items()],
               ["metric", "count"])
    (run_dir / "matching_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print("\nREGISTER TO FILE MATCHING")
    for key in ("register_rows", "files", "MATCHED", "REVIEW_NAME", "MISSING", "MISSING_ID", "AMBIGUOUS",
                "not_in_register"):
        print(f"  {key}: {summary[key]}")
    print(f"Reports: {run_dir}")
    print("No documents were downloaded.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
