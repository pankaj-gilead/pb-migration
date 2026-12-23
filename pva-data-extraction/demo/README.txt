PVA DOCUMENT DASHBOARD - LOCAL DEMO

1. Copy this demo folder into your pva-data-extraction project root.
2. Confirm output/extraction_results.csv exists by running:
     python -m src.processing.bulk_processor
3. From the project root run:
     python demo/server.py
4. Open http://127.0.0.1:8765 in Microsoft Edge.
5. Click a document row to see metadata, template candidate and links.
   PDF originals open in browser; DOCX text previews open in a new tab.
   DOCX original link may download depending on browser settings.
6. Open http://127.0.0.1:8765/metadata for the Document Metadata Dashboard
   (all 13 metadata fields for every production document, read from
   output/extraction_results.json via the read-only /api/documents endpoint).
   Synthetic TEST_*.docx fixtures are excluded. Candidate values are shown
   separately and are never presented as confirmed metadata.
7. Open http://127.0.0.1:8765/sharepoint for SharePoint processing results
   (inventory DocumentID/ContractID/Classtype/DocumentType, processing status,
   template matching, and the 13 metadata fields for Agreements only). Create
   results with: python -m src.processing.sharepoint_processor --inventory PATH
   This page reads output/sharepoint/sharepoint_results.json; the server itself
   never contacts SharePoint.
8. Stop with Ctrl+C. Set PVA_DEMO_PORT to use a port other than 8765.

Tests (from the project root):
     node --test "demo/tests/*.test.js"
     python -m unittest test_demo_server test_sharepoint_integration -v

This app binds only to localhost and does not upload files.
Template candidates are unverified, not confirmed originating templates.
Do not share the dashboard or confidential output outside approved channels.

Template files must be in templates/downloaded_templates/. Matching is by exact filename (including extension), searched recursively in that folder.
