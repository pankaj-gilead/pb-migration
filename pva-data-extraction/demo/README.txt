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
6. Stop with Ctrl+C.

This app binds only to localhost and does not upload files.
Template candidates are unverified, not confirmed originating templates.
Do not share the dashboard or confidential output outside approved channels.

Template files must be in templates/downloaded_templates/. Matching is by exact filename (including extension), searched recursively in that folder.

PIPELINE RUNS (unified local/SharePoint pipeline)
1. Run: python -m src.processing.document_pipeline --source local --path documents
   (or --source sharepoint ...; see docs/SHAREPOINT_INTEGRATION.md)
2. Start: python demo/server.py
3. Open http://127.0.0.1:8765/runs (also linked from the dashboard sidebar).
   Each run's report.html shows status counts, what each status means, every document,
   and per-field metadata with evidence, confidence and review status.
   report.html also opens directly from disk without the server.
