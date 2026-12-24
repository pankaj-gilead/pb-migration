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

    raw = io.BytesIO()
    console = io.TextIOWrapper(raw, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", console)
    log("[1] listed: SDEA \u2010 Example.pdf")
    console.flush()
    assert b"SDEA ? Example.pdf" in raw.getvalue()


def write_contract(root, tmp_path):
    """One contract: agreement (no products/territory in its text) + MPTL + contact list."""
    root.mkdir()
    (root / "101_Acme PVA FINAL.docx").write_bytes(make_docx([
        "PHARMACOVIGILANCE AGREEMENT", "Between Gilead Sciences, Inc. and Acme Pharma Ltd",
        "Effective Date of Agreement: 20 November 2026",
        "Acme shall report serious adverse events to Gilead within 15 calendar days."]))
    (root / "102_Acme FINAL MPTL v1.0.docx").write_bytes(make_docx([
        "MEDICINAL PRODUCTS AND TERRITORIES LIST", "Product: Truvada", "Territory: Thailand"]))
    (root / "103_Acme PVA Contact List.docx").write_bytes(make_docx(["PVA CONTACT LIST", "QPPV: J. Smith"]))
    register = tmp_path / "register.csv"
    register.write_text("DocumentID,ContractID,Name,DocumentType\n"
                        "101,7,Acme PVA FINAL.docx,Agreement\n102,7,Acme FINAL MPTL v1.0.docx,Medicinal Product\n"
                        "103,7,Acme PVA Contact List.docx,Contact List\n", encoding="utf-8")
    return register


def test_agreement_scope_contract_enrichment_and_manifest(tmp_path):
    register = write_contract(tmp_path / "in", tmp_path)
    code, report, run_dir = run_pipeline(tmp_path, "--register", str(register))
    assert code == 0
    docs = {d["register"]["document_id"]: d for d in report["documents"]}
    agreement, mptl, contacts = docs["101"], docs["102"], docs["103"]

    # Data extraction only for the agreement; template mapping for every document.
    assert agreement["extraction_scope"] == "in_scope" and "products" in agreement["business_metadata"]
    assert mptl["extraction_scope"] == "out_of_scope" and set(mptl["business_metadata"]) == {"type_of_document"}
    assert mptl["classification"]["family"] == "MPTL" and mptl["template_match"]["status"] != "NOT_ATTEMPTED"
    assert contacts["classification"]["family"] == "PVA_CONTACT_LIST"

    # The agreement's products/territory come from the MPTL of the same contract, flagged for review.
    products = agreement["business_metadata"]["products"]
    assert products["value"] == ["Truvada"] and products["source"] == "related_document"
    assert products["value_type"] == "inferred" and products["review_status"] == "review_required"
    assert agreement["business_metadata"]["country_territory"]["value"] == ["Thailand"]
    assert agreement["business_metadata"]["therapeutic_area"]["value"] == ["HIV"]
    assert agreement["contract_enrichment"]["contract_id"] == "7"
    assert any(o.startswith("Acme") for o in agreement["business_metadata"]["contractual_obligations"]["value"])

    manifest = report["run"]["manifest"]
    assert manifest["register"]["documents"] == 3 and manifest["template_repository"]["sha256"]
    assert "products.json" in manifest["reference_data"]
    assert (run_dir / "manifest.csv").read_text(encoding="utf-8-sig").count("\n") == 4


def test_replay_reproduces_a_run_from_the_text_cache(tmp_path):
    from src.processing.compare_runs import compare_runs

    register = write_contract(tmp_path / "in", tmp_path)
    cache = tmp_path / "cache"
    _, _, live_dir = run_pipeline(tmp_path, "--register", str(register), "--text-cache",
                                  "--text-cache-folder", str(cache))
    out = tmp_path / "replay_out"
    assert main(["--source", "replay", "--replay-run", str(live_dir), "--text-cache-folder", str(cache),
                 "--output", str(out), "--register", str(register)]) == 0
    replay_dir = next(out.iterdir())
    summary, rows = compare_runs(live_dir, replay_dir)
    assert summary["documents_b"] == 3 and summary["differences"] == 0, rows


def test_ground_truth_worksheet_and_system_export_scoring(tmp_path):
    import csv
    from src.processing.ground_truth_validation import initialize, validate

    register = write_contract(tmp_path / "in", tmp_path)
    _, _, run_dir = run_pipeline(tmp_path, "--register", str(register))
    sheet = tmp_path / "truth.csv"
    assert initialize(run_dir, sheet) == 1
    rows = list(csv.DictReader(sheet.open(encoding="utf-8-sig")))
    rows[0].update({"effective_date__expected": "20 Nov 2026", "effective_date__status": "VALUE",
                    "products__expected": "Truvada; Descovy", "products__status": "VALUE",
                    "protocol__status": "NOT_APPLICABLE"})
    with sheet.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    report = validate(run_dir, sheet)
    fields = report["by_field"]
    assert fields["effective_date"]["CORRECT"] == 1 and fields["protocol"]["CORRECT"] == 1
    assert fields["products"]["PARTIAL"] == 1 and fields["products"]["item_recall_percent"] == 50.0
    assert fields["third_party_type"]["UNREVIEWED"] == 1 and fields["third_party_type"]["scored"] == 0

    export = tmp_path / "sdea_export.csv"
    export.write_text("ContractID,Country/Territory,Effective Date\n7,Vietnam,2026-11-20\n", encoding="utf-8")
    report = validate(run_dir, export, tmp_path / "v2")
    assert report["truth_kind"] == "system_export"
    assert report["by_field"]["country_territory"]["INCORRECT"] == 1
    assert report["by_field"]["effective_date"]["CORRECT"] == 1
    assert "Vietnam" in (tmp_path / "v2" / "delta.csv").read_text(encoding="utf-8-sig")


def test_replay_without_cached_text_is_not_reported_as_processed(tmp_path):
    register = write_contract(tmp_path / "in", tmp_path)
    _, _, live_dir = run_pipeline(tmp_path, "--register", str(register))  # no --text-cache
    out = tmp_path / "replay_out"
    main(["--source", "replay", "--replay-run", str(live_dir), "--text-cache-folder", str(tmp_path / "empty"),
          "--output", str(out), "--register", str(register)])
    report = json.loads((next(out.iterdir()) / "results.json").read_text(encoding="utf-8"))
    assert {d["processing"]["status"] for d in report["documents"]} == {"replay_text_unavailable"}


def test_incremental_run_still_enriches_from_unchanged_supporting_documents(tmp_path):
    register = write_contract(tmp_path / "in", tmp_path)
    run_pipeline(tmp_path, "--register", str(register), "--incremental")
    # Only the agreement changes; the MPTL is skipped as unchanged in the second run.
    agreement = tmp_path / "in" / "101_Acme PVA FINAL.docx"
    agreement.write_bytes(make_docx(["PHARMACOVIGILANCE AGREEMENT", "Between Gilead Sciences, Inc. and Acme Pharma Ltd",
                                     "Effective Date of Agreement: 21 November 2026"]))
    import os
    import time
    later = time.time() + 60
    os.utime(agreement, (later, later))
    _, report, _ = run_pipeline(tmp_path, "--register", str(register), "--incremental")
    docs = {d["register"]["document_id"]: d for d in report["documents"]}
    assert docs["102"]["processing"]["status"] == "skipped_unchanged"
    assert docs["101"]["processing"]["status"] == "processed"
    assert docs["101"]["business_metadata"]["products"]["value"] == ["Truvada"]


def test_extraction_matrix_row_per_agreement_with_linked_documents(tmp_path):
    register = write_contract(tmp_path / "in", tmp_path)
    _, _, run_dir = run_pipeline(tmp_path, "--register", str(register))
    matrix = json.loads((run_dir / "extraction_matrix.json").read_text(encoding="utf-8"))
    assert matrix["coverage"]["agreements"] == 1
    row = matrix["rows"][0]
    assert row["agreement"]["name"] == "101_Acme PVA FINAL.docx"
    assert [d["name"] for d in row["mptl"]] == ["102_Acme FINAL MPTL v1.0.docx"]
    assert [d["name"] for d in row["contact_lists"]] == ["103_Acme PVA Contact List.docx"]
    # Products come from the contract's MPTL, shown with the SDEA display code.
    assert row["products"]["display"] == "Truvada (FTC/TDF)" and row["products"]["source"].startswith("MPTL")
    assert row["countries"]["value"] == ["Thailand"]
    assert row["effective_date"]["display"] == "20 Nov 2026"
    assert row["organization"]["value"] and row["type"]["display"].endswith("(PVA)") is False  # no Classtype column
    csv_text = (run_dir / "extraction_matrix.csv").read_text(encoding="utf-8-sig")
    assert "Medicinal Products and Territories List" in csv_text and "Truvada" in csv_text


def test_matrix_version_and_file_name_date_fallbacks():
    from src.processing.extraction_matrix import _file_name_date, version_cell

    termination = {"file": {"file_name": "12151_Avenzo_PVA_Termination Letter eff 20 August 2026.pdf"},
                   "business_metadata": {"agreement_version": {"value": None}}}
    assert version_cell(termination)["display"] == "N/A"
    assert _file_name_date("1018_256-0102_CTSRP_24Aug11.pdf") == "2011-08-24"
    assert _file_name_date("9251_20220217_CPC_termination letter.pdf") == "2022-02-17"
