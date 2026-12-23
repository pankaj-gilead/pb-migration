import unittest

from src.extraction.metadata_extractor import (
    extract_appendix_territories,
    extract_bms_protocol,
    extract_protocol,
)


class TerritoryProtocolRuleTests(unittest.TestCase):
    def test_regulatory_reporting_provision_yields_review_candidate(self):
        result = extract_appendix_territories(
            "Within Calendar Day 12, CRO will be responsible for preparing and sending "
            "such ICSRs to the Regulatory Authority in India where required in "
            "accordance with Applicable laws."
        )
        self.assertEqual(result["territories"], ["India"])
        self.assertEqual(result["status"], "REVIEW_REQUIRED")
        self.assertEqual(result["source"], "Regulatory Reporting Provision (no allocation schedule)")
        trailing = extract_appendix_territories(
            "CRO will be responsible for sending ICSRs to the Regulatory Authority in India "
            "where required in accordance with the laws of France."
        )
        self.assertEqual(trailing["territories"], ["India"])

    def test_multiple_countries_in_reporting_provision(self):
        result = extract_appendix_territories(
            "Distributor will be responsible for preparing and sending all relevant "
            "individual reports to the Regulatory Authorities in Bulgaria, Poland and "
            "Romania within fifteen days."
        )
        self.assertEqual(result["territories"], ["Bulgaria", "Poland", "Romania"])
        self.assertEqual(result["status"], "REVIEW_REQUIRED")

    def test_addresses_definitions_and_negative_statements_are_not_territories(self):
        for text in (
            "IDS Marketing (Thailand) Limited 505 Moo 2 Bangpa-in Industrial Estate, Thailand Tel: 123",
            "Business Day: Any day which is not a public holiday in Switzerland or the USA.",
            "Note - there is no ICSR reporting requirement for Israel regulatory authorities.",
            "Source documents from all EU countries and Switzerland to be sent to New Jersey, US.",
        ):
            with self.subTest(text=text):
                self.assertEqual(extract_appendix_territories(text)["territories"], [])

    def test_allocation_schedule_still_takes_precedence(self):
        result = extract_appendix_territories(
            "CRO will be responsible for sending ICSRs to the Regulatory Authority in India. "
            "Attachment I: Reporting Responsibilities Allocated by Territories for ICSRs "
            "Countries France Germany Regulatory Authority Reporting Gilead Gilead."
        )
        self.assertEqual(result["territories"], ["France", "Germany"])
        self.assertEqual(result["source"], "Allocated Territories Appendix")
        self.assertEqual(result["status"], "EXTRACTED")

    def test_reporting_provision_candidate_has_source_evidence(self):
        from src.processing.bulk_processor import _find_evidence

        text = (
            "Allocated Territories: Those countries, territories or other jurisdictions for "
            "which the CRO has responsibilities. Within Calendar Day 12, CRO will be "
            "responsible for preparing and sending such ICSRs to the Regulatory Authority "
            "in India where required."
        )
        snippet, page = _find_evidence(
            text, ["India"], [{"page": 6, "text": text}], "territory_candidates"
        )
        self.assertIn("Regulatory Authority in India", snippet)
        self.assertEqual(page, 6)

    def test_known_protocol_structures_are_preserved(self):
        self.assertEqual(
            extract_protocol("Studies GS-US-334-0110, GS-US-312-0117 and GX-US-174-0196."),
            ["GS-US-334-0110", "GS-US-312-0117", "GX-US-174-0196"],
        )
        self.assertEqual(extract_bms_protocol("submissions in relation to Protocol AI444040"), ["AI444040"])
        self.assertEqual(extract_bms_protocol("Protocol A1444040"), ["A1444040"])

    def test_protocol_not_invented_from_document_or_agreement_numbers(self):
        for text in (
            "Version 1.0 Supersedes: NA Page 4 of 14",
            "Distribution Agreement dated 30 May 2000 between Gilead and Distributor",
            "Clinical Studies for which it is Sponsor shall be reported to investigators.",
        ):
            with self.subTest(text=text):
                self.assertIsNone(extract_protocol(text))
                self.assertEqual(extract_bms_protocol(text), [])


if __name__ == "__main__":
    unittest.main()
