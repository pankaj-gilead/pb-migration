"""SharePoint integration tests (no network: HTTP is faked).

Run: python -m unittest test_sharepoint_integration -v
"""
import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path, PurePath
from unittest import mock

import openpyxl

from src.processing import bulk_processor, sharepoint_processor as spp
from src.sharepoint import inventory as inv
from src.sharepoint.sp_config import (
    SharePointConfig, describe_configuration, missing_settings, read_env_file,
)
from src.sharepoint.sp_reader import SharePointError, SharePointReader

ROOT = Path(__file__).resolve().parent
DOCUMENTS = ROOT / "documents"
sys.path.insert(0, str(ROOT / "demo"))
import server  # noqa: E402  (demo/server.py)

CONFIG = SharePointConfig(
    tenant_id="tenant", client_id="client", site_url="https://example.sharepoint.com/sites/s",
    library="Lib", cert_pfx_path="cert.pfx", cert_password="cert-secret", client_secret="client-secret",
)


def workbook_bytes(rows, cached=True):
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Sheet1"
    sheet.append(list(inv.REQUIRED_COLUMNS))
    for row in rows:
        sheet.append(row if cached else row[:6] + [None, None])
    lookup = workbook.create_sheet("Sheet2")
    lookup.append(["ContractID", "ClassID", "PVA/CTSRP"])
    lookup.append([10, 1, "PVA"])
    types = workbook.create_sheet("Sheet3")
    for pair in ((1, "Agreement"), (2, "Summary"), (3, "Contact List"), (4, "Medicinal Product")):
        types.append(list(pair))
    data = io.BytesIO()
    workbook.save(data)
    data.seek(0)
    return data


class FakeResponse:
    def __init__(self, status, body=None, content=b"", headers=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self._content = content
        self.headers = headers or {}

    def json(self):
        return self._body

    def iter_content(self, size):
        for start in range(0, len(self._content), size):
            yield self._content[start:start + size]

    def close(self):
        pass


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        return self.responses.pop(0)


class FakeTokens:
    def __init__(self):
        self.invalidated = 0

    def get_token(self):
        return "token"

    def invalidate(self):
        self.invalidated += 1


class ConfigTests(unittest.TestCase):
    def test_env_parsing_and_no_secret_exposure(self):
        with tempfile.TemporaryDirectory() as folder:
            env = Path(folder) / ".env"
            env.write_text(
                "# comment\nTENANT_ID=abc\nCERT_PFX_PATH=\"C:\\\\certs\\\\a.pfx\"\n"
                "PVA_SHAREPOINT_LIBRARY = Lib # trailing\n# CERT_PASSWORD=commented\n",
                encoding="utf-8",
            )
            values = read_env_file(env)
        self.assertEqual(values["CERT_PFX_PATH"], "C:\\certs\\a.pfx")
        self.assertEqual(values["PVA_SHAREPOINT_LIBRARY"], "Lib")
        self.assertNotIn("CERT_PASSWORD", values)
        self.assertNotIn("cert-secret", repr(CONFIG))
        self.assertNotIn("client-secret", repr(CONFIG))
        self.assertNotIn("cert-secret", json.dumps(describe_configuration(CONFIG)))
        self.assertEqual(CONFIG.auth_method, "certificate")
        incomplete = SharePointConfig("", "c", "https://x/sites/s", "L")
        self.assertEqual(missing_settings(incomplete), ["TENANT_ID", "CERT_PFX_PATH", "CERT_PASSWORD"])


class InventoryTests(unittest.TestCase):
    def rows(self):
        return [
            [1, 10, 1, "a.pdf", None, 1, "PVA", "Agreement"],
            [2, 10, 2, " lead.pdf", None, 1, "PVA", "Summary"],
            [2, 10, 2, "dup-id.pdf", None, 1, "PVA", "Summary"],
            [3, 10, 3, None, None, 1, "PVA", "Contact List"],
            [4, 10, 9, "bad.pdf", None, 1, "PVA", "not found"],
            [5, 10, 4, "a.pdf", None, 0, "PVA", "Medicinal Product"],
        ]

    def test_validation_flags_and_raw_names(self):
        records, issues = inv.load_inventory(workbook_bytes(self.rows()))
        by_row = {r["row"]: r for r in records}
        self.assertEqual(by_row[3]["name"], " lead.pdf")  # leading space preserved for exact match
        self.assertIn(inv.DUPLICATE_DOCUMENT_ID, by_row[3]["flags"])
        self.assertIn(inv.MISSING_FILENAME, by_row[5]["flags"])
        self.assertEqual(by_row[6]["document_type"], None)
        self.assertIn(inv.INVALID_DOCUMENT_TYPE, by_row[6]["flags"])
        self.assertIn("INACTIVE", by_row[7]["flags"])
        self.assertIn("DUPLICATE_FILENAME", by_row[2]["flags"])
        self.assertEqual([r["document_id"] for r in records if inv.eligible(r)], [1, 3])
        self.assertTrue(issues)

    def test_uncached_formulas_use_workbook_lookup_tables(self):
        records, _ = inv.load_inventory(workbook_bytes(self.rows()[:1], cached=False))
        self.assertEqual(records[0]["document_type"], "Agreement")
        self.assertEqual(records[0]["classtype"], "PVA")
        self.assertIn("DOCUMENT_TYPE_FROM_WORKBOOK_LOOKUP", records[0]["flags"])

    def test_resolution_requires_unique_exact_match(self):
        files = [
            {"name": "1_a.pdf", "folder": "/lib/documents", "unique_id": "u1", "etag": "e"},
            {"name": "2_b.pdf", "folder": "/lib/x", "unique_id": "u2", "etag": "e"},
            {"name": "2_b.pdf", "folder": "/lib/y", "unique_id": "u3", "etag": "e"},
            {"name": "3_", "folder": "/lib/documents", "unique_id": "u4", "etag": "e"},
            {"name": "4_other.pdf", "folder": "/lib/documents", "unique_id": "u5", "etag": "e"},
        ]
        index = inv.build_file_index(files)
        record = lambda i, n: {"document_id": i, "name": n}  # noqa: E731
        self.assertEqual(inv.resolve_record(record(1, "A.PDF"), index)["file"]["unique_id"], "u1")
        ambiguous = inv.resolve_record(record(2, "b.pdf"), index)
        self.assertEqual((ambiguous["status"], ambiguous["file"]), (inv.AMBIGUOUS_MATCH, None))
        missing = inv.resolve_record(record(3, None), index)
        self.assertEqual((missing["status"], missing["file"]["unique_id"], missing["match_method"]),
                         (inv.RESOLVED, "u4", inv.MATCH_METHOD_NAME_MISSING))
        missing = inv.resolve_record(record(6, None), index)
        self.assertEqual((missing["status"], missing["file"]), (inv.MISSING_FILENAME, None))
        not_found = inv.resolve_record(record(4, "expected.pdf"), index)
        self.assertEqual((not_found["status"], not_found["file"]), (inv.DOCUMENT_NOT_FOUND, None))
        self.assertEqual(not_found["candidates"], ["4_other.pdf"])


class ReaderTests(unittest.TestCase):
    def reader(self, responses):
        tokens = FakeTokens()
        reader = SharePointReader(CONFIG, tokens, session=FakeSession(responses), sleep=lambda s: None)
        return reader, tokens

    def test_throttling_and_server_errors_are_retried(self):
        reader, _ = self.reader([
            FakeResponse(429, headers={"Retry-After": "0"}), FakeResponse(503),
            FakeResponse(200, content=b"%PDF-1.4 data"),
        ])
        self.assertEqual(reader.download_file("u1", 1024), b"%PDF-1.4 data")
        self.assertEqual(len(reader.session.calls), 3)

    def test_expired_token_is_refreshed_once(self):
        reader, tokens = self.reader([FakeResponse(401), FakeResponse(200, content=b"x")])
        self.assertEqual(reader.download_file("u1", 10), b"x")
        self.assertEqual(tokens.invalidated, 1)
        reader, _ = self.reader([FakeResponse(401), FakeResponse(401)])
        with self.assertRaises(SharePointError) as error:
            reader.download_file("u1", 10)
        self.assertEqual(error.exception.code, "AUTHENTICATION_FAILED")

    def test_error_codes(self):
        for status, code in ((403, "PERMISSION_DENIED"), (404, "DOCUMENT_NOT_FOUND")):
            reader, _ = self.reader([FakeResponse(status, body={"error": {"message": "m"}})])
            with self.assertRaises(SharePointError) as error:
                reader.download_file("u1", 10)
            self.assertEqual(error.exception.code, code)
        reader, _ = self.reader([FakeResponse(200, content=b"x" * 20)])
        with self.assertRaises(SharePointError) as error:
            reader.download_file("u1", 10)
        self.assertEqual(error.exception.code, "DOCUMENT_TOO_LARGE")

    def test_listing_pages_and_skips_folders(self):
        reader, _ = self.reader([
            FakeResponse(200, body={"value": [
                {"FSObjType": 1, "FileLeafRef": "documents", "FileRef": "/lib/documents"},
                {"FSObjType": 0, "FileLeafRef": "1_a.pdf", "FileRef": "/lib/documents/1_a.pdf",
                 "UniqueId": "u1", "Id": 5, "File": {"ETag": "\"{U1},1\"", "Length": "42"}},
            ], "odata.nextLink": "next"}),
            FakeResponse(200, body={"value": []}),
        ])
        files = reader.list_library_files()
        self.assertEqual(len(files), 1)
        self.assertEqual((files[0]["folder"], files[0]["size"], files[0]["etag"]),
                         ("/lib/documents", 42, "\"{U1},1\""))


def plan_item(document_id, document_type="Agreement", name="a.pdf", etag="e1"):
    record = {"document_id": document_id, "contract_id": 1, "document_type_id": 1, "name": name,
              "creation_date": None, "active": 1, "classtype": "PVA",
              "document_type": document_type, "flags": []}
    sp_file = {"name": f"{document_id}_{name}", "folder": "/lib", "unique_id": f"u{document_id}",
               "etag": etag, "size": 10, "modified": None}
    return record, {"status": inv.RESOLVED, "file": sp_file, "match_method": inv.MATCH_METHOD, "candidates": []}


class BatchSelectionTests(unittest.TestCase):
    def test_checkpoint_skips_unchanged_successes_and_retries_failures(self):
        plan = [plan_item(1), plan_item(2), plan_item(3, etag="new"), plan_item(4)]
        v = spp.PARSER_VERSION
        checkpoint = {
            "1": {"etag": "e1", "status": "PROCESSED", "parser_version": v},
            "2": {"etag": "e1", "status": "NETWORK_ERROR", "parser_version": v},
            "3": {"etag": "old", "status": "PROCESSED", "parser_version": v},
        }
        default = [r["document_id"] for r, _ in spp.select_batch(plan, checkpoint, 10)]
        self.assertEqual(default, [3, 4])
        outdated = {**checkpoint, "1": {"etag": "e1", "status": "PROCESSED"}}  # older parser
        self.assertEqual([r["document_id"] for r, _ in spp.select_batch(plan, outdated, 10)], [1, 3, 4])
        retry = [r["document_id"] for r, _ in spp.select_batch(plan, checkpoint, 10, retry_failed=True)]
        self.assertEqual(retry, [2])
        self.assertEqual(len(spp.select_batch(plan, {}, 2)), 2)
        self.assertEqual([r["document_id"] for r, _ in spp.select_batch(plan, checkpoint, 10, exclude={3})], [4])
        checkpoint["1"]["status"] = "UNSUPPORTED_FORMAT"
        reprocess = spp.select_batch(plan, checkpoint, 10, reprocess_statuses={"UNSUPPORTED_FORMAT"})
        self.assertEqual([r["document_id"] for r, _ in reprocess], [1, 3, 4])

    def test_run_lock_prevents_concurrent_runs(self):
        with tempfile.TemporaryDirectory() as folder:
            lock = spp.acquire_run_lock(Path(folder))
            with self.assertRaises(spp.RunLockedError):
                spp.acquire_run_lock(Path(folder))
            lock.write_text("999999999")  # stale lock from a process that no longer exists
            spp.acquire_run_lock(Path(folder)).unlink()


class StageStatusTests(unittest.TestCase):
    """Overall/stage statuses (src/processing/sharepoint_status.py)."""

    def result(self, document_type, status="PROCESSED", template_status="NO_FAMILY_TEMPLATES",
               template_id=None, metadata=None, retrieved=True, ocr_pages=0):
        from src.processing import sharepoint_status as st
        template = None if template_status is None else {
            "template_identifier": template_id, "match_status": template_status}
        return {
            "document_type": document_type, "processing_status": status, "processing_reason": "",
            "retrieved_in_memory": retrieved, "parse": {"ocr_pages": ocr_pages},
            "template_matching": template,
            "metadata_extraction_status": metadata or (
                "COMPLETED" if document_type == "Agreement" else st.SKIPPED_BY_DOCUMENT_TYPE),
        }

    def test_every_document_type_is_processed_after_template_matching(self):
        from src.processing import sharepoint_status as st
        for document_type in ("Agreement", "Summary", "Contact List", "Medicinal Product"):
            derived = st.derive(self.result(document_type), "RESOLVED", document_type)
            self.assertEqual(derived["overall_status"], st.PROCESSED, document_type)
            self.assertEqual(derived["stages"]["template_matching"], st.TEMPLATE_NOT_FOUND)
        derived = st.derive(self.result("Summary", template_status="UNVERIFIED_CANDIDATE", template_id="T.docx",
                                        ocr_pages=2), "RESOLVED", "Summary")
        self.assertEqual(derived["stages"]["template_matching"], st.TEMPLATE_CANDIDATE_FOUND)
        self.assertEqual(derived["stages"]["ocr"], "APPLIED (2 page(s))")
        self.assertEqual(derived["stages"]["metadata_extraction"], st.SKIPPED_BY_DOCUMENT_TYPE)

    def test_incomplete_stages_are_failures_with_the_right_stage(self):
        from src.processing import sharepoint_status as st
        cases = [
            (self.result("Agreement", metadata="NOT_RUN_INSUFFICIENT_TEXT"), "metadata_extraction", False),
            (self.result("Summary", status="TEMPLATE_MATCHING_FAILED", template_status="MATCHER_ERROR: X"),
             "template_matching", True),
            (self.result("Summary", status="UNSUPPORTED_FORMAT", template_status=None, retrieved=False), "parsing", False),
            (self.result("Summary", status="NETWORK_ERROR", template_status=None, retrieved=False), "retrieval", True),
            (self.result("Summary", status="PARSE_FAILED", template_status=None), "parsing", True),
        ]
        for result, stage_name, retryable in cases:
            derived = st.derive(result, "RESOLVED", result["document_type"])
            self.assertEqual((derived["overall_status"], derived["failure_stage"], derived["retryable"]),
                             (st.FAILED, stage_name, retryable), result["processing_status"])
        self.assertEqual(st.derive(None, "RESOLVED", "Agreement")["overall_status"], st.PENDING)
        unresolved = st.derive(None, "MISSING_FILENAME", "Contact List")
        self.assertEqual((unresolved["overall_status"], unresolved["failure_stage"]), (st.FAILED, "resolution"))

    def test_totals_reconcile_with_inventory(self):
        from src.processing import sharepoint_status as st
        rows = [{"DocumentID": str(i), "DocumentType": t, "ResolutionStatus": r} for i, t, r in (
            (1, "Agreement", "RESOLVED"), (2, "Summary", "RESOLVED"), (3, "Contact List", "RESOLVED"),
            (4, "Medicinal Product", "RESOLVED"), (5, "Summary", "MISSING_FILENAME"), (6, "Agreement", "RESOLVED"))]
        results = {"1": self.result("Agreement"), "2": self.result("Summary"),
                   "3": self.result("Contact List", status="UNSUPPORTED_FORMAT", template_status=None),
                   "4": self.result("Medicinal Product")}
        report = st.reconcile(st.collect(results, rows))
        m = report["metrics"]
        self.assertEqual((m["total_inventory_documents"], m["successfully_processed"], m["pending"], m["failed"]),
                         (6, 3, 1, 2))
        self.assertEqual((m["agreements_with_metadata_completed"],
                          m["non_agreements_processed_template_matching_completed"],
                          m["unsupported_formats"], m["sharepoint_resolution_failures"]), (1, 2, 1, 1))
        self.assertTrue(all(report["checks"].values()), report["checks"])


class ConditionalExtractionTests(unittest.TestCase):
    def test_all_document_types_run_template_matching_and_only_agreements_extract(self):
        fake = {"status": "PROCESSED", "text_length": 5000, "document_type": "PVA_AGREEMENT",
                "template_candidates": [], "template_status": "NO_POSITIVE_MATCH",
                "metadata": {"field_review_statuses": {}}}
        for document_type in ("Agreement", "Summary", "Contact List", "Medicinal Product"):
            record, resolution = plan_item(20, document_type)
            with mock.patch.object(bulk_processor, "process_document", return_value=fake) as process, \
                    mock.patch.object(bulk_processor, "document_text", return_value=("Text " * 50, [])), \
                    mock.patch.object(bulk_processor, "template_candidates",
                                      return_value=([], "NO_FAMILY_TEMPLATES")) as match:
                outcome = spp.process_content(record, resolution["file"], b"%PDF data", [])
            is_agreement = document_type == "Agreement"
            self.assertEqual(process.called, is_agreement, document_type)
            self.assertEqual(match.called, not is_agreement, document_type)  # agreements match inside the pipeline
            self.assertEqual(outcome["processing_status"], "PROCESSED", document_type)
            self.assertIsNotNone(outcome["template_matching"], document_type)
            self.assertEqual(outcome["metadata_extraction_status"],
                             "COMPLETED" if is_agreement else spp.SKIPPED_BY_DOCUMENT_TYPE)

    def test_matcher_error_is_retryable_and_ocr_pages_are_recorded(self):
        from src.utils.pdf_parser import OCR_PAGES
        record, resolution = plan_item(21, "Contact List")

        def parse_with_ocr(*args, **kwargs):
            OCR_PAGES.get().extend([0, 1])
            return "Scanned contact list " * 20, [{"page": 1, "text": "x"}]
        with mock.patch.object(bulk_processor, "document_text", side_effect=parse_with_ocr), \
                mock.patch.object(bulk_processor, "template_candidates",
                                  return_value=([], "MATCHER_ERROR: ValueError: boom")):
            outcome = spp.process_content(record, resolution["file"], b"%PDF data", [])
        self.assertEqual(outcome["processing_status"], "TEMPLATE_MATCHING_FAILED")
        self.assertEqual(outcome["parse"]["ocr_pages"], 2)
        self.assertNotIn("TEMPLATE_MATCHING_FAILED", spp.FINAL_STATUSES)
        checkpoint = {"21": {"etag": "e1", "status": "TEMPLATE_MATCHING_FAILED", "parser_version": spp.PARSER_VERSION}}
        self.assertEqual(len(spp.select_batch([(record, resolution)], checkpoint, 5, retry_failed=True)), 1)
        self.assertEqual(len(spp.select_batch([(record, resolution)], checkpoint, 5)), 0)

    def test_batch_outputs_stay_in_sharepoint_folder(self):
        from config.settings import OUTPUT_FOLDER
        baseline = OUTPUT_FOLDER / "extraction_results.json"
        before = baseline.stat().st_mtime if baseline.is_file() else None
        record, resolution = plan_item(22, "Summary")
        result = {**spp.base_result(record, resolution), "processing_status": "PROCESSED",
                  "processing_reason": "", "processed_at": "t", "retrieved_in_memory": True,
                  "template_matching": spp.template_record(None, [], "NO_FAMILY"), "parse": {"ocr_pages": 0},
                  "metadata_extraction_status": spp.SKIPPED_BY_DOCUMENT_TYPE, "metadata": {},
                  "field_review_statuses": spp.skipped_field_statuses()}
        with tempfile.TemporaryDirectory() as folder:
            spp.save_batch(Path(folder), [result], {}, {"summary": {}})
            written = sorted(p.name for p in Path(folder).iterdir())
        self.assertIn("sharepoint_reconciliation_report.csv", written)
        self.assertIn("sharepoint_document_stages.csv", written)
        self.assertEqual(before, baseline.stat().st_mtime if baseline.is_file() else None)

    def test_parallel_worker_processes_match_sequential_processing(self):
        pdf = DOCUMENTS / "1252_Contact list 174-0196 25May2012.pdf"
        if not pdf.is_file():
            self.skipTest("local PDF fixture unavailable")
        data = pdf.read_bytes()
        batch = [plan_item(31, "Contact List", name="cl.pdf"), plan_item(32, "Summary", name="s.pdf")]
        reader = mock.Mock()
        reader.download_file.return_value = data
        repository = spp.load_repository()
        sequential = spp.run_batch(batch, reader, repository, 2, 10 ** 8, log=lambda m: None, process_workers=1)
        parallel = spp.run_batch(batch, reader, repository, 2, 10 ** 8, log=lambda m: None, process_workers=2)
        key = lambda r: (r["document_id"], r["processing_status"], r["metadata_extraction_status"],  # noqa: E731
                         r["template_matching"], r["parse"].get("text_length"))
        self.assertEqual(sorted(map(key, parallel)), sorted(map(key, sequential)))
        self.assertEqual({r["processing_status"] for r in parallel}, {"PROCESSED"})

    def test_non_agreement_runs_template_matching_only(self):
        record, resolution = plan_item(7, "Summary")
        with mock.patch.object(bulk_processor, "process_document") as process, \
                mock.patch.object(bulk_processor, "extract_metadata") as extract, \
                mock.patch.object(bulk_processor, "document_text", return_value=("Some correspondence text", [])), \
                mock.patch.object(bulk_processor, "template_candidates",
                                  return_value=([{"template": "T.docx", "score": 0.4}], "UNVERIFIED_CANDIDATE")) as match:
            outcome = spp.process_content(record, resolution["file"], b"bytes", [])
        process.assert_not_called()
        extract.assert_not_called()
        match.assert_called_once()
        self.assertEqual(outcome["processing_status"], "PROCESSED")
        self.assertEqual(outcome["metadata_extraction_status"], spp.SKIPPED_BY_DOCUMENT_TYPE)
        self.assertEqual(set(outcome["field_review_statuses"].values()), {spp.SKIPPED_BY_DOCUMENT_TYPE})
        self.assertEqual(len(outcome["field_review_statuses"]), 13)
        self.assertNotIn("NOT_FOUND", outcome["field_review_statuses"].values())
        self.assertEqual(outcome["metadata"], {})
        self.assertTrue(outcome["template_matching"]["review_required"])

    def test_agreement_runs_existing_pipeline_in_memory(self):
        record, resolution = plan_item(8, "Agreement")
        fake = {"status": "PROCESSED", "text_length": 5000, "document_type": "PVA_AGREEMENT",
                "template_candidates": [], "template_status": "NO_POSITIVE_MATCH",
                "metadata": {"field_review_statuses": {"Products": "EXTRACTED"}}}
        with mock.patch.object(bulk_processor, "process_document", return_value=fake) as process:
            outcome = spp.process_content(record, resolution["file"], b"bytes", [])
        args, kwargs = process.call_args
        self.assertIsInstance(args[0], PurePath)
        self.assertEqual(kwargs["content"], b"bytes")
        self.assertEqual(outcome["metadata_extraction_status"], "COMPLETED")
        self.assertEqual(outcome["template_matching"]["family"], "PVA_AGREEMENT")

    def test_empty_file_is_not_downloaded(self):
        record, resolution = plan_item(9, "Summary", name="mail.msg")
        resolution["file"]["size"] = 0
        reader = mock.Mock()
        results = spp.run_batch([(record, resolution)], reader, [], 2, 1024, log=lambda m: None)
        reader.download_file.assert_not_called()
        self.assertEqual(results[0]["processing_status"], "EMPTY_FILE")
        self.assertEqual(results[0]["metadata_extraction_status"], spp.SKIPPED_BY_DOCUMENT_TYPE)
        self.assertFalse(results[0]["retrieved_in_memory"])

    def test_email_body_and_attachments_are_parsed_for_template_matching(self):
        from email.message import EmailMessage
        message = EmailMessage()
        message["Subject"] = "Final and Effective - updated CTSRP"
        message["From"] = "a@example.com"
        message.set_content("Please find the updated agreement attached.")
        message.add_attachment(b"Safety data exchange contact list", maintype="text",
                               subtype="plain", filename="contacts.txt")
        message.add_attachment(b"\x89PNG tiny logo", maintype="image", subtype="png", filename="logo.png")
        record, resolution = plan_item(10, "Summary", name="mail.eml")
        with mock.patch.object(bulk_processor, "process_document") as process:
            outcome = spp.process_content(record, resolution["file"], message.as_bytes(), [])
        process.assert_not_called()
        self.assertEqual(outcome["processing_status"], "PROCESSED")
        self.assertEqual(outcome["metadata_extraction_status"], spp.SKIPPED_BY_DOCUMENT_TYPE)
        self.assertEqual((outcome["parse"]["format"], outcome["parse"]["attachments_parsed"],
                          outcome["parse"]["attachments_not_parsed"]), (".eml", 1, 1))
        self.assertGreater(outcome["parse"]["text_length"], 60)
        self.assertIsNotNone(outcome["template_matching"])

    def test_format_detected_when_extension_missing(self):
        from src.utils.message_parser import EmptyFileError, extract_text, sniff_extension
        self.assertEqual(sniff_extension(b"%PDF-1.7 ..."), ".pdf")
        self.assertEqual(sniff_extension(b"From: a@b.c\nSubject: x\n\nbody"), ".eml")
        self.assertEqual(sniff_extension(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 64), ".doc")
        with self.assertRaises(EmptyFileError):
            extract_text("3704_", b"")
        record, resolution = plan_item(11, "Contact List", name="")
        outcome = spp.process_content(record, resolution["file"], b"", [])
        self.assertEqual(outcome["processing_status"], "EMPTY_FILE")


class InMemoryParsingTests(unittest.TestCase):
    PDF = "1252_Contact list 174-0196 25May2012.pdf"

    def test_pdf_bytes_match_path_parsing_without_writing_cache(self):
        from src.utils.pdf_parser import read_pdf_pages
        path = DOCUMENTS / self.PDF
        if not path.is_file():
            self.skipTest("local PDF fixture unavailable")
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(bulk_processor, "OUTPUT", Path(folder)):
            text, pages = bulk_processor.document_text(PurePath(self.PDF), include_pages=True,
                                                       content=path.read_bytes())
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertEqual(pages, read_pdf_pages(path))
        self.assertTrue(text)

    def test_docx_bytes_match_path_parsing(self):
        from src.extraction.metadata_extractor import get_document_text
        from src.template_matching.rule_based_family_matcher import classify_document
        docx = next(iter(sorted(DOCUMENTS.glob("*.docx"))), None)
        if docx is None:
            self.skipTest("no local DOCX")
        data = docx.read_bytes()
        text = get_document_text(str(docx))
        self.assertEqual(get_document_text(docx.name, content=data), text)
        with mock.patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(classify_document(docx.name, text=text, content=data)["family"],
                             classify_document(str(docx), text=text)["family"])

    def test_image_wrapped_in_form_xobject_is_detected_for_ocr(self):
        import pymupdf as fitz
        from PIL import Image
        from pypdf import PdfReader
        from src.utils.pdf_parser import _resources_contain_image
        image = io.BytesIO()
        Image.new("RGB", (40, 40), "white").save(image, format="PNG")
        source = fitz.open()
        source.new_page().insert_image(fitz.Rect(0, 0, 200, 200), stream=image.getvalue())
        wrapped = fitz.open()
        wrapped.new_page().show_pdf_page(fitz.Rect(0, 0, 200, 200), source, 0)  # page = Form XObject
        page = PdfReader(io.BytesIO(wrapped.tobytes())).pages[0]
        resources = page["/Resources"].get_object()
        top_level = [x.get_object().get("/Subtype") for x in resources["/XObject"].get_object().values()]
        self.assertNotIn("/Image", top_level)
        self.assertTrue(_resources_contain_image(resources))

    def test_persistent_windows_ocr_matches_per_page_ocr(self):
        import pymupdf as fitz
        from PIL import Image
        import src.utils.windows_ocr as windows_ocr
        path = DOCUMENTS / "1256_CTSRP GS-US-334-0110 sigs.pdf"
        if not path.is_file():
            self.skipTest("scanned PDF fixture unavailable")
        with fitz.open(str(path)) as pdf:
            page = pdf[0]
            scale = min(2.0, 1900.0 / max(page.rect.width, page.rect.height))
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        with mock.patch.dict("os.environ", {"PVA_OCR_PERSISTENT": "0"}):
            expected = windows_ocr.image_to_string(image)
        with mock.patch.dict("os.environ", {"PVA_OCR_PERSISTENT": "1"}):
            first = windows_ocr.image_to_string(image)
            second = windows_ocr.image_to_string(image)  # reuses the same OCR process
        windows_ocr._stop_server()
        self.assertTrue(expected.strip())
        self.assertEqual((first, second), (expected, expected))

    def test_sideways_scanned_page_is_read_in_the_right_orientation(self):
        import pymupdf as fitz
        from PIL import Image
        from src.utils.pdf_parser import SIDEWAYS_CHECK_MAX_CHARS, _best_orientation, _word_score
        from src.utils.windows_ocr import image_to_string
        path = DOCUMENTS / "139_Diatos SDEA for Dx v3.0 effect 17Mar08.pdf"
        if not path.is_file():
            self.skipTest("scanned PDF fixture unavailable")
        with fitz.open(str(path)) as pdf:
            page = pdf[2]
            scale = min(2.0, 1900.0 / max(page.rect.width, page.rect.height))
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            upright = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        sideways = upright.rotate(90, expand=True)  # portrait text lying on its side
        with mock.patch.dict("os.environ", {"PVA_OCR_PERSISTENT": "1"}):
            raw = image_to_string(sideways)
            recovered = _best_orientation(raw, sideways, image_to_string)
            upright_text = image_to_string(upright)
        self.assertLess(len(raw.strip()), SIDEWAYS_CHECK_MAX_CHARS)
        self.assertGreater(_word_score(recovered), 20)
        self.assertEqual(recovered, upright_text)
        # A page that already reads normally keeps its text.
        self.assertEqual(_best_orientation(upright_text, upright, image_to_string), upright_text)

    def test_windows_ocr_accepts_in_memory_pdf(self):
        from pypdf import PdfReader
        from src.utils.pdf_parser import _ocr_page
        path = DOCUMENTS / "1256_CTSRP GS-US-334-0110 sigs.pdf"
        if not path.is_file():
            self.skipTest("scanned PDF fixture unavailable")
        reader = PdfReader(str(path))
        page = next((i for i, p in enumerate(reader.pages) if not (p.extract_text() or "").strip()), None)
        if page is None:
            self.skipTest("no image-only page")
        self.assertEqual(_ocr_page(path.read_bytes(), page), _ocr_page(path, page))


class SourceLinkAndTemplateTests(unittest.TestCase):
    LINKS = {"site_host": "example.sharepoint.com", "items": {
        "u1": {"drive_id": "b!drive", "item_id": "01ITEM", "name": "1_a.pdf",
               "web_url": "https://example.sharepoint.com/sites/s/Lib/documents/1_a.pdf"},
        "u9": {"drive_id": "b!drive", "item_id": "01EVIL", "name": "9_x.pdf",
               "web_url": "https://evil.example.com/9_x.pdf"},
    }}

    def test_source_link_uses_returned_web_url_or_reports_unavailable(self):
        from src.sharepoint.source_links import SOURCE_LINK_UNAVAILABLE, source_link
        link = source_link("U1", self.LINKS)  # UniqueIds compare case-insensitively
        self.assertEqual((link["status"], link["web_url"], link["drive_id"], link["item_id"]),
                         ("AVAILABLE", self.LINKS["items"]["u1"]["web_url"], "b!drive", "01ITEM"))
        for unique_id in ("missing", None, "u9"):  # unknown, absent, or not on the SharePoint host
            self.assertEqual(source_link(unique_id, self.LINKS)["status"], SOURCE_LINK_UNAVAILABLE)
            self.assertIsNone(source_link(unique_id, self.LINKS)["web_url"])

    def test_template_ids_resolve_only_to_files_inside_the_template_folder(self):
        from src.template_matching import template_catalog as tc
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / "templates"
            base.mkdir()
            (base / "A.docx").write_bytes(b"x")
            (Path(folder) / "secret.docx").write_bytes(b"x")
            repo = Path(folder) / "repo.json"
            repo.write_text(json.dumps([
                {"file_name": "A.docx", "template_type": "PVA_AGREEMENT", "template_name": "A"},
                {"file_name": "Missing.docx", "template_type": "MPTL"},
                {"file_name": "../secret.docx", "template_type": "MPTL"},
            ]), encoding="utf-8")
            catalog = tc.load_catalog(repo, base)
            a = catalog[tc.template_id("A.docx")]
            self.assertEqual((a["available"], a["preview_supported"], a["template_type"]), (True, True, "PVA_AGREEMENT"))
            self.assertFalse(catalog[tc.template_id("Missing.docx")]["available"])
            self.assertFalse(catalog[tc.template_id("../secret.docx")]["available"])
            for name in ("../secret.docx", "..", "sub/A.docx", str(base / "A.docx"), ""):
                self.assertIsNone(tc.resolve_template_file(name, base), name)
            self.assertEqual(tc.resolve_template_file("A.docx", base), (base / "A.docx").resolve())
            self.assertNotIn(str(Path(folder)), json.dumps(catalog))

    def test_candidates_keep_rank_and_are_never_marked_verified(self):
        from src.template_matching import template_catalog as tc
        catalog = {tc.template_id("A.docx"): {"template_name": "A", "template_type": "PVA_AGREEMENT",
                                             "format": "docx", "available": True, "preview_supported": True}}
        described = tc.describe_candidates(
            [{"template": "A.docx", "score": 0.5}, {"template": "Unknown.docx", "score": 0.3}], catalog, "m")
        self.assertEqual([c["rank"] for c in described], [1, 2])
        self.assertEqual(described[0]["template_id"], tc.template_id("A.docx"))
        self.assertTrue(described[0]["preview_available"])
        self.assertIsNone(described[1]["template_id"])
        self.assertEqual({c["verification_status"] for c in described}, {tc.UNVERIFIED_CANDIDATE})
        self.assertEqual(tc.verification_status([]), tc.NO_TEMPLATE_MATCH)

    def test_template_preview_endpoint_is_local_only_and_traversal_safe(self):
        from docx import Document
        from src.template_matching.template_catalog import template_id
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / "templates"
            base.mkdir()
            document = Document()
            document.add_paragraph("<script>alert(1)</script> Safety data exchange")
            document.save(base / "A.docx")
            (base / "Old.doc").write_bytes(b"\xd0\xcf\x11\xe0")
            repo = Path(folder) / "repo.json"
            repo.write_text(json.dumps([{"file_name": n, "template_type": "PVA_AGREEMENT"}
                                        for n in ("A.docx", "Old.doc", "Gone.docx")]), encoding="utf-8")
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            base_url = f"http://127.0.0.1:{httpd.server_address[1]}"

            def get(path, host=None):
                request = urllib.request.Request(base_url + path, headers={"Host": host} if host else {})
                try:
                    with urllib.request.urlopen(request) as response:
                        return response.status, response.read(), response.headers
                except urllib.error.HTTPError as error:
                    return error.code, error.read(), error.headers
            try:
                with mock.patch.object(server, "TEMPLATE_FOLDER", base), \
                        mock.patch.object(server, "TEMPLATE_REPOSITORY_FILE", repo):
                    server._CATALOG_CACHE["key"] = None
                    status, body, headers = get(f"/api/templates/{template_id('A.docx')}/preview")
                    self.assertEqual(status, 200)
                    self.assertIn("text/html", headers["Content-Type"])
                    self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
                    self.assertNotIn("script-src", headers["Content-Security-Policy"])  # no scripts allowed
                    self.assertIn("frame-ancestors 'self'", headers["Content-Security-Policy"])
                    self.assertIn(b"&lt;script&gt;", body)
                    self.assertNotIn(b"<script>", body)
                    self.assertNotIn(str(base).encode(), body)
                    self.assertEqual(get(f"/api/templates/{template_id('Gone.docx')}/preview")[0], 404)
                    self.assertIn(b"TEMPLATE_FILE_MISSING", get(f"/api/templates/{template_id('Gone.docx')}/preview")[1])
                    self.assertEqual(get(f"/api/templates/{template_id('Old.doc')}/preview")[0], 415)
                    with mock.patch("docx.Document", side_effect=PermissionError("locked")):
                        status, body, _ = get(f"/api/templates/{template_id('A.docx')}/preview")
                    self.assertEqual(status, 409)
                    self.assertIn(b"TEMPLATE_FILE_LOCKED", body)
                    for attack in ("/api/templates/..%2F..%2F.env/preview", "/api/templates/A.docx/preview",
                                   "/api/templates/tpl_000000000000/preview", "/api/templates/../../.env",
                                   "/api/templates/%2e%2e/preview"):
                        self.assertEqual(get(attack)[0], 404, attack)
                    listing = get("/api/templates")[1].decode()
                    self.assertNotIn(str(base), listing)
                    self.assertEqual(get(f"/api/templates/{template_id('A.docx')}/preview", host="evil.example")[0], 403)
                    self.assertEqual(get("/api/sharepoint/documents", host="evil.example")[0], 403)
            finally:
                server._CATALOG_CACHE["key"] = None
                httpd.shutdown()
                httpd.server_close()


class SharePointApiTests(unittest.TestCase):
    def test_payload_shows_metadata_for_agreements_only_and_hides_sharepoint_ids(self):
        agreement, _ = plan_item(1)
        summary, _ = plan_item(2, "Summary")
        stored = {"last_run": {"site": "S", "library": "L", "resolution": {"RESOLVED": 2}}, "documents": {
            "1": {**spp.base_result(agreement, plan_item(1)[1]), "processing_status": "PROCESSED",
                  "metadata_extraction_status": "COMPLETED",
                  "template_matching": spp.template_record("CTSRP_AGREEMENT", [
                      {"template": "CTSRP Model Doc v7.9_20Jan2026.docx", "score": 0.38},
                      {"template": "CTSRP Model Doc v9.0_DRAFT.docx", "score": 0.37}], "UNVERIFIED_CANDIDATE"),
                  "metadata": {"products": ["X"], "field_review_statuses": {"Products": "EXTRACTED"}},
                  "field_review_statuses": {"Products": "EXTRACTED"}},
            "2": {**spp.base_result(summary, plan_item(2, "Summary")[1]), "processing_status": "PROCESSED",
                  "metadata_extraction_status": spp.SKIPPED_BY_DOCUMENT_TYPE,
                  "template_matching": spp.template_record("PVA_AGREEMENT", [], "NO_POSITIVE_MATCH"),
                  "metadata": {}, "field_review_statuses": spp.skipped_field_statuses()},
        }}
        with tempfile.TemporaryDirectory() as folder:
            results = Path(folder) / "sharepoint_results.json"
            results.write_text(json.dumps(stored), encoding="utf-8")
            resolution = Path(folder) / "resolution.csv"
            resolution.write_text(
                "DocumentID,ContractID,Name,Classtype,DocumentType,ResolutionStatus,UniqueId,ETag\n"
                "2,10,b.pdf,PVA,Summary,RESOLVED,u2,e1\n"
                "3,10,c.pdf,CTSRP,Agreement,RESOLVED,u3,e1\n"
                "4,10,,CTSRP,Contact List,MISSING_FILENAME,,\n",
                encoding="utf-8",
            )
            server._SP_CACHE["key"] = None
            links = Path(folder) / "links.json"
            links.write_text(json.dumps(SourceLinkAndTemplateTests.LINKS), encoding="utf-8")
            with mock.patch.object(server, "SHAREPOINT_RESULTS", results), \
                    mock.patch.object(server, "SHAREPOINT_RESOLUTION", resolution), \
                    mock.patch.object(server, "SOURCE_LINKS", links):
                payload = server.build_sharepoint_payload()
                detail = server.build_sharepoint_document(1)
            server._SP_CACHE["key"] = None
        docs = {d["document_id"]: d for d in payload["documents"]}
        self.assertEqual(docs[1]["source"]["web_url"], SourceLinkAndTemplateTests.LINKS["items"]["u1"]["web_url"])
        self.assertEqual((docs[1]["source"]["drive_id"], docs[1]["source"]["item_id"]), ("b!drive", "01ITEM"))
        self.assertEqual(docs[2]["source"]["status"], "SOURCE_LINK_UNAVAILABLE")
        top, second = docs[1]["template"]["candidates"]
        self.assertEqual((top["rank"], top["file_name"], top["verification_status"], top["preview_available"]),
                         (1, "CTSRP Model Doc v7.9_20Jan2026.docx", "UNVERIFIED_CANDIDATE", True))
        self.assertEqual(second["rank"], 2)
        self.assertTrue(top["template_id"].startswith("tpl_"))
        self.assertEqual(docs[1]["template"]["verification_status"], "UNVERIFIED_CANDIDATE")
        self.assertEqual(docs[2]["template"]["verification_status"], "NO_TEMPLATE_MATCH")
        self.assertNotIn("downloaded_templates", json.dumps(payload))
        self.assertEqual(sorted(docs), [1, 2, 3, 4])
        self.assertNotIn("fields", docs[1])  # list stays small; details per document
        self.assertEqual(len(detail["fields"]), 13)
        self.assertNotIn("fields", docs[2])
        self.assertEqual(docs[2]["metadata_extraction_status"], spp.SKIPPED_BY_DOCUMENT_TYPE)
        self.assertEqual(docs[2]["processing_status"], "PROCESSED")  # processed result wins
        self.assertEqual((docs[3]["processing_status"], docs[3]["metadata_extraction_status"]),
                         ("PENDING", "NOT_RUN"))
        self.assertEqual(docs[4]["processing_status"], "MISSING_FILENAME")
        self.assertEqual([docs[i]["overall_status"] for i in (1, 2, 3, 4)],
                         ["PROCESSED", "PROCESSED", "PENDING", "FAILED"])
        self.assertEqual(docs[4]["failure_stage"], "resolution")
        metrics = payload["reconciliation"]["metrics"]
        self.assertEqual(metrics["total_inventory_documents"], len(payload["documents"]))
        self.assertTrue(all(payload["reconciliation"]["checks"].values()))
        text = json.dumps(payload) + json.dumps(detail)
        for secret in ("u1", "u2", "u3", "e1", "/lib"):
            self.assertNotIn(f'"{secret}"', text)

    def test_endpoint_reports_missing_results(self):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            with mock.patch.object(server, "SHAREPOINT_RESULTS", Path("missing.json")), \
                    mock.patch.object(server, "SHAREPOINT_RESOLUTION", Path("missing.csv")):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_address[1]}/api/sharepoint/documents")
            self.assertEqual(error.exception.code, 404)
            with urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_address[1]}/sharepoint") as response:
                self.assertEqual(response.status, 200)
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
