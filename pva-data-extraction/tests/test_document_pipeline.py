"""End-to-end tests of the unified pipeline in local mode with synthetic files."""

import json

from src.processing.document_pipeline import main
from tests.conftest import make_blank_pdf, make_docx


def write_inputs(root):
    (root / "nested").mkdir()
    pva = make_docx(["PHARMACOVIGILANCE AGREEMENT", "Gilead entity: Gilead Sciences, Inc.",
                     "Distributor: Example Pharma Ltd", "Effective Date of Agreement: 20 November 2026"])
    (root / "pva.docx").write_bytes(pva)
    (root / "nested" / "pva-copy.docx").write_bytes(pva)
    (root / "scan.pdf").write_bytes(make_blank_pdf())
    (root / "legacy.doc").write_bytes(b"legacy")
    (root / "broken.docx").write_bytes(b"corrupt")


def run_pipeline(tmp_path, *extra):
    out = tmp_path / "out"
    code = main(["--source", "local", "--path", str(tmp_path / "in"), "--output", str(out),
                 "--state-file", str(tmp_path / "state.json"), "--no-ocr", *extra])
    run_dir = sorted(out.iterdir())[-1]
    return code, json.loads((run_dir / "results.json").read_text(encoding="utf-8")), run_dir


def test_local_pipeline_end_to_end(tmp_path):
    (tmp_path / "in").mkdir()
    write_inputs(tmp_path / "in")
    code, report, run_dir = run_pipeline(tmp_path)
    assert code == 0
    statuses = {d["file"]["relative_path"]: d["processing"]["status"] for d in report["documents"]}
    assert statuses == {
        "broken.docx": "parse_error",          # one bad file does not stop the run
        "legacy.doc": "unsupported_format",
        "nested/pva-copy.docx": "processed",
        "pva.docx": "duplicate_content",
        "scan.pdf": "ocr_required",
    }
    processed = next(d for d in report["documents"] if d["processing"]["status"] == "processed")
    assert processed["classification"]["family"] == "PVA_AGREEMENT"
    assert processed["business_metadata"]["effective_date"]["value"] == "2026-11-20"
    assert processed["processing"]["original_saved_locally"] is False
    assert (run_dir / "results.csv").is_file() and (run_dir / "results.partial.jsonl").is_file()
    assert report["run"]["status_counts"]["processed"] == 1
    assert "File name has no extension" not in json.dumps(report)  # legacy.doc has an extension
    assert next(d for d in report["documents"] if d["file"]["file_name"] == "legacy.doc")[
        "processing"]["reason"] == "Unsupported file type: .doc"


def test_html_report_is_written_and_escapes_embedded_data(tmp_path):
    from src.processing.html_report import render_run_report

    # Windows forbids "<" and ">" in file names, so render a synthetic record directly.
    html = render_run_report({"source": "local", "status_counts": {"processed": 1}},
                             [{"file": {"file_name": "x</script><b>.txt"}, "processing": {"status": "processed"}}])
    assert "x</script><b>" not in html and "x<\\/script><b>" in html

    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "1257_").write_bytes(b"")
    _, report, run_dir = run_pipeline(tmp_path)
    assert (run_dir / "report.html").is_file()
    empty = report["documents"][0]
    assert empty["processing"]["reason"] == "File name has no extension; file is empty (0 bytes)"


def test_incremental_run_skips_unchanged_documents(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "pva.docx").write_bytes(make_docx(["PHARMACOVIGILANCE AGREEMENT"]))
    run_pipeline(tmp_path, "--incremental")
    _, report, _ = run_pipeline(tmp_path, "--incremental")
    assert report["documents"][0]["processing"]["status"] == "skipped_unchanged"


def test_size_limit_and_list_only(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "big.txt").write_bytes(b"a" * (2 * 1024 * 1024))
    _, report, _ = run_pipeline(tmp_path, "--max-file-mb", "1")
    assert report["documents"][0]["processing"]["status"] == "skipped_size_limit"
    _, report, _ = run_pipeline(tmp_path, "--list-only")
    assert report["documents"][0]["processing"]["status"] == "listed"


def test_missing_local_folder_reports_error(tmp_path):
    out = tmp_path / "out"
    assert main(["--source", "local", "--path", str(tmp_path / "missing"), "--output", str(out)]) == 2


def test_log_survives_characters_the_console_cannot_encode(monkeypatch):
    import io
    import sys
    from src.processing.document_pipeline import log

    console = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", console)
    log("[1] listed: SDEA \u2010 Example.pdf")
    console.flush()
    assert b"SDEA ? Example.pdf" in console.buffer.getvalue()
