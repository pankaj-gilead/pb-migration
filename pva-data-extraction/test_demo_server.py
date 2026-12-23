import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "demo"))
import server  # noqa: E402  (demo/server.py)


class DemoServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        with (ROOT / "output" / "extraction_results.json").open(encoding="utf-8") as handle:
            cls.results = {r["file_name"]: r for r in json.load(handle)}

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def get(self, path):
        try:
            with urllib.request.urlopen(self.base + path) as response:
                return response.status, response.read(), response.headers
        except urllib.error.HTTPError as error:
            return error.code, error.read(), error.headers

    def test_documents_endpoint_returns_production_documents_and_13_fields(self):
        status, body, headers = self.get("/api/documents")
        self.assertEqual(status, 200)
        self.assertIn("application/json", headers["Content-Type"])
        payload = json.loads(body)
        production = sorted(n for n in self.results if not n.startswith("TEST_"))
        self.assertEqual(sorted(d["name"] for d in payload["documents"]), production)
        self.assertEqual(payload["excluded_fixtures"], len(self.results) - len(production))
        for document in payload["documents"]:
            self.assertEqual([f["label"] for f in document["fields"]], payload["field_labels"])
            self.assertEqual(len(document["fields"]), 13)

    def test_values_and_statuses_are_passed_through_unchanged(self):
        payload = server.build_documents_payload()
        for document in payload["documents"]:
            metadata = self.results[document["name"]]["metadata"]
            for field in document["fields"]:
                status = metadata["field_review_statuses"].get(field["label"], "NOT_FOUND")
                self.assertEqual(field["status"], status, (document["name"], field["label"]))
                if field["key"] != "obligation":
                    expected = metadata.get(field["key"])
                    if field["key"] == "type_of_document" and not expected:
                        expected = metadata.get("document_type")  # results saved before type_of_document existed
                    self.assertEqual(field["value"], expected if expected not in ("", [], {}) else None)
            self.assertEqual(len(document["obligations"]), len(metadata.get("obligation") or []))
            for original, shown in zip(metadata.get("obligation") or [], document["obligations"]):
                self.assertEqual(shown["source_clause"], original["source_clause"])
            for key in ("third_party_type", "third_party_category", "therapeutic_area", "service_line_category"):
                self.assertIsNone(next(f for f in document["fields"] if f["key"] == key)["value"])

    def test_payload_exposes_no_document_text_or_paths(self):
        text = json.dumps(server.build_documents_payload())
        for marker in (str(ROOT), "OneDrive", "C:\\\\", "text_length", "template_candidates"):
            self.assertNotIn(marker, text)

    def test_pages_and_static_assets(self):
        for path in ("/", "/metadata"):
            status, body, _ = self.get(path)
            self.assertEqual(status, 200, path)
            self.assertIn(b"/static/styles.css", body)
        for name in ("styles.css", "metadata.css", "metadata.js"):
            self.assertEqual(self.get(f"/static/{name}")[0], 200, name)
        for path in ("/static/server.py", "/static/../server.py", "/static/README.txt", "/static/"):
            self.assertEqual(self.get(path)[0], 404, path)

    def test_existing_results_endpoint_unchanged(self):
        status, body, _ = self.get("/api/results")
        self.assertEqual(status, 200)
        rows = json.loads(body)["rows"]
        self.assertEqual(len(rows), len(self.results))

    def test_server_binds_to_localhost_only(self):
        self.assertEqual(server.HOST, "127.0.0.1")


if __name__ == "__main__":
    unittest.main()
