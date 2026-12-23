import unittest
from pathlib import Path

from src.extraction.metadata_extractor import extract_correspondence_organization_mentions
from src.processing.bulk_processor import process_document


ROOT = Path(__file__).resolve().parent
EMAIL = [
    {"page": 1, "text": (
        "Dear All\nPlease be advised that the amendment overwrites the existing SDEA\n"
        "between BMS and Pharmasset.  Therefore both must be read together.\n"
        "BMS are the sponsors of the study.\n"
        "Kind regards\n \nKaren\nSenior Director Drug Safety\nGilead Sciences International Limited\n"
        "Flowers Building\nTel +44 (0)1223 897313\n"
    )},
    {"page": 2, "text": "z Assigned to Gilead from Pharmasset\nz Contact list is within the amendment\n"},
]


class CorrespondenceOrganizationTests(unittest.TestCase):
    def test_mentions_keep_roles_and_are_not_contracting_parties(self):
        mentions = extract_correspondence_organization_mentions(EMAIL)
        self.assertEqual(
            [(m["name"], m["role"], m["page"]) for m in mentions],
            [
                ("Gilead Sciences International Limited", "SENDER_ORGANIZATION", 1),
                ("BMS", "REFERENCED_AGREEMENT_PARTY", 1),
                ("Pharmasset", "REFERENCED_AGREEMENT_PARTY", 1),
                ("BMS", "STUDY_SPONSOR", 1),
                ("Gilead", "ASSIGNEE", 2),
                ("Pharmasset", "ASSIGNOR_PREVIOUS_PARTY", 2),
            ],
        )
        self.assertTrue(all(m["contracting_party"] is False for m in mentions))
        self.assertFalse(any("Bristol-Myers" in m["name"] for m in mentions))

    def test_no_mentions_without_role_wording(self):
        letter = [{"page": 1, "text": "Dear All\nThe Contact List is attached.\nKind regards\nKaren\n"}]
        self.assertEqual(extract_correspondence_organization_mentions(letter), [])

    def test_pipeline_keeps_correspondence_organization_empty_with_evidence(self):
        result = process_document(ROOT / "documents" / "1254_BMS Amendment 21JUNE12 notification email.pdf", None)
        metadata = result["metadata"]
        self.assertEqual(metadata["document_type"], "RELATED_CORRESPONDENCE")
        self.assertEqual(metadata["organization"], [])
        self.assertEqual(metadata["field_review_statuses"]["Organization"], "NOT_FOUND")
        roles = {(m["name"], m["role"]) for m in metadata["organization_mentions"]}
        self.assertIn(("Gilead Sciences International Limited", "SENDER_ORGANIZATION"), roles)
        self.assertIn(("Gilead", "ASSIGNEE"), roles)
        evidence = metadata["field_evidence"]["organization"]
        self.assertIsNone(evidence["value"])
        self.assertEqual(evidence["extraction_method"], "correspondence_organization_mentions")

    def test_agreements_are_unaffected(self):
        metadata = process_document(ROOT / "documents" / "sample_agreement9.pdf", None)["metadata"]
        self.assertNotIn("organization_mentions", metadata)
        self.assertEqual(metadata["organization"], ["Roche", "Gilead Sciences, Inc"])


if __name__ == "__main__":
    unittest.main()
