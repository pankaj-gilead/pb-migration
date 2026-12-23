import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.extraction.metadata_extractor import extract_effective_date_candidates
from src.extraction.obligation_extractor import extract_obligations, extract_timeline
from src.processing.bulk_processor import (
    apply_signature_date_evidence,
    enrich_field_statuses,
    extract_signature_date_candidates,
    extract_territory_assignments,
    normalize_signature_date_candidates,
    save_signature_date_manual_review,
)
from test_three_documents import _lost_values, collect_field_evidence


class ReferenceRuleTests(unittest.TestCase):
    def test_obligations_exclude_definitions_and_capture_parties_and_timeline(self):
        pages = [
            {"page": 1, "text": (
                "1 DEFINITIONS\nEach Party shall mean a signatory.\n"
                "An example: Gilead must report a hypothetical event.\n"
                "2 SAFETY PROCEDURES\n"
                "Gilead and Merck shall notify the other Party within five (5) "
                "Business Days of receipt. Until each Party agrees to terminate "
                "the Agreement, it remains in force."
            )},
        ]
        result = extract_obligations(
            pages, ["Gilead Sciences, Inc", "Merck & Co., Inc"]
        )
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["responsible_party"], "Gilead and Merck")
        self.assertEqual(result[0]["reporting_timeline"], "within five (5) Business Days")
        self.assertEqual(result[0]["page"], 1)
        self.assertIn("shall notify", result[0]["source_clause"])

    def test_effective_date_candidates_do_not_backtrack_inside_month(self):
        self.assertEqual(
            extract_effective_date_candidates(
                "Effective Date of Agreement: 17 March 2008"
            ),
            [],
        )
        self.assertEqual(
            extract_effective_date_candidates("Effective Date: 01 May"),
            ["01 May"],
        )

    def test_table_intro_does_not_consume_following_obligation(self):
        pages = [{
            "page": 3,
            "text": (
                "Fujisawa and GSI will exchange data according to the timelines below: "
                "Serious reports 8 days. GSI must notify Fujisawa within 24 hours."
            ),
        }]
        result = extract_obligations(pages, ["Fujisawa Healthcare, Inc"])
        self.assertEqual(len(result), 2)
        self.assertTrue(result[0]["source_clause"].endswith("timelines below"))
        self.assertEqual(result[1]["reporting_timeline"], "within 24 hours")

    def test_timeline_units_triggers_and_ocr_wording_are_preserved(self):
        examples = (
            ("within 24 hours of receipt", "within 24 hours", 24, "hours", "of receipt"),
            ("within thirty (30) days after approval", "within thirty (30) days",
             30, "days", "after approval"),
            ("within five (5) Business Days of notice", "within five (5) Business Days",
             5, "business days", "of notice"),
            ("within one (I) Business Day of receipt", "within one (I) Business Day",
             1, "business day", "of receipt"),
            ("no later than two (2) Business Days after receipt",
             "no later than two (2) Business Days", 2, "business days", "after receipt"),
            ("within sixty (60) days of the data lock point", "within sixty (60) days",
             60, "days", "of the data lock point"),
            ("as soon as possible", "as soon as possible", None, None, None),
            ("promptly upon request", "promptly upon request", None, None, "upon request"),
        )
        for clause, wording, value, unit, trigger in examples:
            with self.subTest(clause=clause):
                result = extract_timeline(clause)
                self.assertEqual(result["reporting_timeline"], wording)
                self.assertEqual(result["timeline_value"], value)
                self.assertEqual(result["timeline_unit"], unit)
                self.assertEqual(result["trigger_event"], trigger)
        self.assertIsNone(extract_timeline("within one (2) days")["timeline_value"])
        self.assertEqual(
            extract_timeline("promptly of any loss, misuse, or disclosure")["trigger_event"],
            "of any loss, misuse, or disclosure",
        )

    def test_section_number_artifacts_are_removed_only_from_action(self):
        pages = [{
            "page": 5,
            "text": (
                "Gilead shall perform follow up activities as per internal "
                "4.5 4.5.1 4.5.2 procedures within one (I) Business Day of receipt."
            ),
        }]
        result = extract_obligations(pages, ["Gilead Sciences, Inc"])[0]
        self.assertIn("4.5 4.5.1 4.5.2", result["source_clause"])
        self.assertNotIn("4.5", result["action"])
        self.assertEqual(result["timeline_value"], 1)
        self.assertEqual(result["trigger_event"], "of receipt")
        self.assertEqual(result["extraction_status"], "REVIEW_REQUIRED")

    def test_table_reference_is_retained_without_inventing_a_deadline(self):
        pages = [{
            "page": 5,
            "text": "Gilead shall send reports within the timelines set out in Table I and 2.",
        }]
        result = extract_obligations(pages, ["Gilead Sciences, Inc"])[0]
        self.assertEqual(result["reporting_table_reference"], "Table I and 2")
        self.assertIsNone(result["timeline_value"])
        self.assertEqual(result["timeline_resolution"], "TABLE_REFERENCE_REVIEW_REQUIRED")
        self.assertIn("TIMELINE_IN_REFERENCED_TABLE", result["review_reasons"])

    def test_joint_responsible_parties_use_defined_aliases(self):
        pages = [
            {"page": 1, "text": (
                '"GSI" shall refer to Gilead Sciences Inc.; "DSP\' shall refer to '
                "Dainippon Sumitomo Pharma Co., Ltd."
            )},
            {"page": 3, "text": "DSP and GSI will exchange AE data according to the timelines below:"},
        ]
        result = extract_obligations(pages, ["Gilead Sciences Inc"])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["responsible_party"], "DSP and GSI")
        self.assertEqual(result[0]["responsible_parties"], ["DSP", "GSI"])
        self.assertEqual(result[0]["reporting_table_reference"], "timelines below")
        self.assertIsNone(result[0]["timeline_value"])
        curly = [
            {"page": 1, "text": "Dainippon Sumitomo Pharma Co., Ltd. (\u201cDSP\u201d) and Gilead"},
            {"page": 2, "text": "DSP and Gilead shall notify each other of any query?"},
        ]
        result = extract_obligations(curly, ["Gilead Sciences Inc"])
        self.assertEqual(result[0]["responsible_parties"], ["DSP", "Gilead"])
        self.assertEqual(result[0]["ocr_flags"], [])

    def test_bullets_and_subject_changes_split_merged_statements(self):
        pages = [{"page": 2, "text": (
            "z Clarity re signal detection - each Party is responsible for its compound, "
            "whereas BMS is responsible\nfor the study\n"
            "z Contact list is within the amendment\n"
            "z As sponsor of the study, BMS do all regulatory submissions\n  \n"
            "If there are any questions please do not hesitate to contact me."
        )}]
        result = extract_obligations(pages, [])
        self.assertEqual(
            [(item["responsible_party"], item["source_clause"]) for item in result],
            [
                ("each Party", "each Party is responsible for its compound"),
                ("BMS", "BMS is responsible for the study"),
                ("BMS", "BMS do all regulatory submissions"),
            ],
        )
        self.assertNotIn("PARTY_NOT_IN_RECOGNIZED_PARTIES", result[0]["review_reasons"])
        self.assertIn("PARTY_NOT_IN_RECOGNIZED_PARTIES", result[1]["review_reasons"])
        self.assertIn("DESCRIPTIVE_WORDING_NOT_OPERATIVE", result[2]["review_reasons"])
        self.assertTrue(all(item["extraction_status"] == "REVIEW_REQUIRED" for item in result))
        self.assertFalse(any("Contact list" in item["source_clause"] for item in result))

    def test_split_fallback_does_not_invent_parties_or_promote_terms(self):
        pages = [{"page": 2, "text": (
            "\u2022 Reports will be sent to the regulator\n"
            "\u2022 SAE reports shall be forwarded within 24 hours\n"
            "\u2022 ICSR shall be reviewed by Gilead\n"
        )}]
        self.assertEqual(extract_obligations(pages, ["Gilead Sciences, Inc"]), [])

    def test_blank_line_ends_a_statement(self):
        pages = [{"page": 2, "text": (
            "\u2022 As sponsor of the study, BMS do all regulatory submissions\n  \n"
            "If there are any questions please contact me.\n"
        )}]
        result = extract_obligations(pages, [])
        self.assertEqual(result[0]["source_clause"], "BMS do all regulatory submissions")

    def test_normalization_preserves_cross_references_numbers_and_parties(self):
        header = "Gilead Sciences International Limited"
        pages = [
            {"page": page, "text": (
                f"{header}\n5\n14.2.1\n10.1.4\n"
                "Distributor shall forward any final PSUR to Gilead Sciences International "
                "Limited within sixty (60) days of the data lock point, consistent "
                "with Section 10.1.4 and the arrangements described in Section 14.2.1.\n"
                "Distributor shall send reports covered by Section 5 to Gilead "
                f"within five (5) Business Days.\nPage {page} of 3\n"
            )}
            for page in (1, 2, 3)
        ]
        result = extract_obligations(pages, ["Gilead Sciences, Inc"])
        self.assertEqual(len(result), 2)
        first, second = result
        for text in (first["normalized_clause"], first["action"]):
            self.assertIn("within sixty (60) days", text)
            self.assertIn("Section 10.1.4", text)
            self.assertIn("Section 14.2.1", text)
            self.assertIn("Gilead Sciences International Limited", text)
        self.assertIn("PAGE_ARTIFACT_INSIDE_CLAUSE", first["ocr_flags"])
        self.assertEqual(first["normalization_status"], "REVIEW_REQUIRED")
        self.assertEqual((first["timeline_value"], first["timeline_unit"]), (60, "days"))
        self.assertIn("Section 5 to Gilead", second["action"])
        self.assertEqual(first["responsible_parties"], ["Distributor"])
        self.assertTrue(first["source_clause"].startswith("Distributor shall forward any final PSUR"))

    def test_outline_number_runs_removed_but_cross_reference_runs_kept(self):
        pages = [{"page": 4, "text": (
            "Gilead shall perform follow up as per internal 4.5 4.5.1 4.5.2 procedures. "
            "Gilead shall comply with Sections 5.3.2 5.4 of the Agreement."
        )}]
        first, second = extract_obligations(pages, ["Gilead Sciences, Inc"])
        self.assertNotIn("4.5", first["normalized_clause"])
        self.assertIn("4.5 4.5.1 4.5.2", first["source_clause"])
        self.assertIn("Sections 5.3.2 5.4", second["normalized_clause"])

    def test_introductory_recitals_are_not_duties(self):
        pages = [{"page": 11, "text": (
            "NOW, THEREFORE, the Parties agree to enter into this SDEA to set forth "
            "guidelines and procedures for the exchange of safety information. "
            "The Parties agree as follows: "
            "The Parties agree to comply with this SDEA."
        )}]
        self.assertEqual(
            [item["source_clause"] for item in extract_obligations(pages, [])],
            ["The Parties agree to comply with this SDEA"],
        )

    def test_subordinate_clause_is_not_split(self):
        pages = [{"page": 4, "text": (
            "Gilead shall notify the Distributor, which shall forward the report to the "
            "Regulatory Authority, within 24 hours of receipt."
        )}]
        result = extract_obligations(pages, ["Gilead Sciences, Inc"])
        self.assertEqual(len(result), 1)
        self.assertIn("which shall forward the report", result[0]["source_clause"])
        self.assertEqual(result[0]["timeline_value"], 24)

    def test_ocr_bullet_lines_and_explicit_deadline_after_asap(self):
        pages = [{"page": 4, "text": (
            "\u2022 Droguerie will be responsible for the submission of reports in\n"
            "Lebanon (cases originating in Lebanon)\n"
            "\u2022 Droguerie will confirm the actual date of submission to Gilead as soon "
            "as possible but no later\nthan 2 weeks after submission.\n"
        )}]
        result = extract_obligations(pages, ["Droguerie Mercury"])
        self.assertEqual(len(result), 2)
        self.assertTrue(result[0]["source_clause"].endswith("(cases originating in Lebanon)"))
        self.assertEqual(result[1]["reporting_timeline"], "no later than 2 weeks")
        self.assertEqual((result[1]["timeline_value"], result[1]["timeline_unit"]), (2, "weeks"))
        self.assertEqual(result[1]["additional_timeline_expressions"], ["as soon as possible"])
        self.assertEqual(result[1]["trigger_event"], "after submission")

    def test_business_calendar_and_leading_timelines(self):
        pages = [{"page": 6, "text": (
            "Distributor shall forward reports within 30 Calendar Days of receipt. "
            "Gilead shall reply within five (5) Business Days of notice. "
            "Within 24 hours, Gilead shall notify the Distributor."
        )}]
        result = extract_obligations(pages, ["Gilead Sciences, Inc"])
        self.assertEqual(
            [(item["timeline_value"], item["timeline_unit"], item["timeline_resolution"])
             for item in result],
            [(30, "calendar days", "EXPLICIT"), (5, "business days", "EXPLICIT"),
             (24, "hours", "EXPLICIT")],
        )

    def test_page_footer_is_normalized_but_source_text_is_preserved(self):
        pages = [{"page": 9, "text": "The Parties will confirm receipt of AE reports\nPage 9 of 32\n"}]
        result = extract_obligations(pages, [])[0]
        self.assertEqual(result["source_clause"], "The Parties will confirm receipt of AE reports Page 9 of 32")
        self.assertEqual(result["normalized_clause"], "The Parties will confirm receipt of AE reports")
        self.assertIn("PAGE_HEADER_OR_NUMBER_REMOVED", result["ocr_flags"])
        self.assertEqual(result["normalization_status"], "NORMALIZED")

    def test_unsafe_ocr_artifacts_are_flagged_not_rewritten(self):
        clean = [{"page": 3, "text": "Gilead shall send supporting data (e.g., laboratory results) to Roche."}]
        self.assertEqual(extract_obligations(clean, ["Gilead Sciences, Inc"])[0]["ocr_flags"], [])
        pages = [{"page": 3, "text": "Gilead shall send the rep- ort to the Distributor."}]
        result = extract_obligations(pages, ["Gilead Sciences, Inc"])[0]
        self.assertIn("rep- ort", result["source_clause"])
        self.assertIn("rep- ort", result["normalized_clause"])
        self.assertIn("POSSIBLE_BROKEN_WORD", result["ocr_flags"])
        self.assertEqual(result["normalization_status"], "REVIEW_REQUIRED")
        self.assertIn("OCR_ARTIFACTS", result["review_reasons"])

    def test_definitions_sections_close_and_non_duties_are_excluded(self):
        numbered = [{"page": 1, "text": (
            "3 Definitions\nGilead shall mean Gilead Sciences, Inc.\n"
            "4 Global Safety Database\nGilead shall maintain the global safety database."
        )}]
        self.assertEqual(
            [item["source_clause"] for item in extract_obligations(numbered, ["Gilead Sciences, Inc"])],
            ["Gilead shall maintain the global safety database"],
        )
        pointer = [{"page": 1, "text": (
            "Definitions\nThe definitions are set forth in Addendum 1. All terms are\n"
            "defined there.\nSafety Database\nGilead will forward reports to Roche."
        )}]
        self.assertEqual(len(extract_obligations(pointer, ["Gilead Sciences, Inc", "Roche"])), 1)
        rights = [{"page": 8, "text": (
            "Each Party shall have the right to audit the other Party. "
            "Each Party shall be entitled to conduct audits."
        )}]
        self.assertEqual(extract_obligations(rights, []), [])

    def test_responsible_party_is_not_inferred(self):
        pages = [{"page": 2, "text": "Reports shall be sent to Gilead within 24 hours of receipt."}]
        self.assertEqual(extract_obligations(pages, ["Gilead Sciences, Inc"]), [])

    def test_repeated_obligation_is_deduplicated_with_all_source_pages(self):
        clause = "Gilead shall notify BMS of any safety signal within 2 Business Days."
        pages = [{"page": 2, "text": clause}, {"page": 7, "text": clause.replace("  ", " ")}]
        result = extract_obligations(pages, ["Gilead Sciences, Inc"])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["page"], 2)
        self.assertEqual(result[0]["additional_source_pages"], [7])

    def test_signature_normalization_retains_numeric_ambiguity(self):
        self.assertEqual(
            normalize_signature_date_candidates("01/02/2008"),
            ["2008-01-02", "2008-02-01"],
        )
        self.assertEqual(
            normalize_signature_date_candidates("20/6/2006"),
            ["2006-06-20"],
        )
        self.assertEqual(
            normalize_signature_date_candidates("1/14/08"), ["2008-01-14"]
        )
        self.assertIsNone(normalize_signature_date_candidates("00/10/2004"))

    def test_signature_date_formats_and_ambiguous_two_digit_years(self):
        examples = {
            "7 JAN 05": ["2005-01-07"],
            "07 Jan 2005": ["2005-01-07"],
            "Jan 14, 2008": ["2008-01-14"],
            "1/14/08": ["2008-01-14"],
            "1. Mar-08": ["2008-03-01"],
            "18.Dec.2007": ["2007-12-18"],
            "20/12/07": ["2007-12-20"],
            "01/02/08": ["2008-01-02", "2008-02-01"],
        }
        for value, expected in examples.items():
            with self.subTest(value=value):
                self.assertEqual(normalize_signature_date_candidates(value), expected)
                text = f"SIGNATURES {value} Date"
                with patch("src.processing.bulk_processor._ocr_page", return_value=text):
                    result = extract_signature_date_candidates(
                        Path("agreement.pdf"), [{"page": 1, "text": text}], {}
                    )
                self.assertEqual(result[0]["normalized_candidates"], expected)

    def test_page_signature_text_preserves_individual_occurrences(self):
        pages = [{
            "page": 7,
            "text": "SIGNATURES 7 JAN 05 Date; another signature 7 JAN 05 Date",
        }]
        with patch("src.processing.bulk_processor._ocr_page", return_value=pages[0]["text"]):
            result = extract_signature_date_candidates(Path("agreement.pdf"), pages, {})
        self.assertEqual(len(result), 2)
        self.assertTrue(all(item["parsed_date"] == "2005-01-07" for item in result))
        self.assertTrue(all(item["extraction_status"] == "REVIEW_REQUIRED" for item in result))
        self.assertIn("PIVOT", result[0]["year_interpretation"])

    def test_signature_date_between_two_labels_is_not_duplicated(self):
        text = "SIGNATURES Date 7 JAN 05 Date"
        with patch("src.processing.bulk_processor._ocr_page", return_value=text):
            result = extract_signature_date_candidates(
                Path("agreement.pdf"), [{"page": 1, "text": text}], {}
            )
        self.assertEqual(len(result), 1)

    def test_signature_party_requires_an_explicit_signature_block(self):
        text = "SIGNATURES SIGNED for and on behalf of Gilead Sciences, Inc 7 JAN 05 Date"
        with patch("src.processing.bulk_processor._ocr_page", return_value=text):
            result = extract_signature_date_candidates(
                Path("agreement.pdf"), [{"page": 1, "text": text}],
                {"organization": ["Gilead Sciences, Inc"]},
            )
        self.assertEqual(result[0]["party"], "Gilead Sciences, Inc")
        self.assertIn("SIGNED for and on behalf", result[0]["signature_block"])
        no_block = text.replace("SIGNED for and on behalf of ", "")
        with patch("src.processing.bulk_processor._ocr_page", return_value=no_block):
            result = extract_signature_date_candidates(
                Path("agreement.pdf"), [{"page": 1, "text": no_block}],
                {"organization": ["Gilead Sciences, Inc"]},
            )
        self.assertIsNone(result[0]["party"])

    def test_signature_candidates_do_not_become_a_maximum_effective_date(self):
        text = "SIGNATURES 1/14/08 Date and 20/12/07 Date"
        with patch("src.processing.bulk_processor._ocr_page", return_value=text):
            candidates = extract_signature_date_candidates(
                Path("agreement.pdf"), [{"page": 1, "text": text}], {}
            )
        metadata = apply_signature_date_evidence(
            {"effective_date": None, "field_review_statuses": {}}, candidates
        )
        self.assertEqual(len(candidates), 2)
        self.assertIsNone(metadata["effective_date"])
        self.assertEqual(metadata["effective_date_status"], "REVIEW_REQUIRED")
        self.assertEqual(len(metadata["effective_date_candidates"]), 2)

    def test_textual_signature_date_remains_a_sourced_candidate(self):
        pages = [{"page": 7, "text": "DOCUMENT APPROVAL / SIGNATURES Date"}]
        with patch(
            "src.processing.bulk_processor._ocr_page",
            return_value="Jan 14, 2008 Date",
        ):
            result = extract_signature_date_candidates(Path("agreement.pdf"), pages, {})
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["value"], "Jan 14, 2008")
        self.assertEqual(result[0]["normalized_candidates"], ["2008-01-14"])
        self.assertEqual(result[0]["page"], 7)
        self.assertIn("Jan 14, 2008", result[0]["snippet"])

    def test_signature_page_prose_reference_is_not_a_signature_block(self):
        pages = [{"page": 2, "text": (
            "This Agreement dated as of the latest signature date set forth on "
            'the signature pages hereto (the "Effective Date") is made by Gilead.'
        )}]
        review_pages = []
        with patch("src.processing.bulk_processor._ocr_page") as ocr:
            result = extract_signature_date_candidates(
                Path("agreement.pdf"), pages, {}, review_pages
            )
        ocr.assert_not_called()
        self.assertEqual(result, [])
        self.assertEqual(review_pages, [])

    def test_unreadable_signature_dates_are_marked_for_review(self):
        text = (
            "SIGNED for and on behalf of Gilead Sciences, Inc Tobias Peschel Datc "
            "John F. Milligan Date ao/lalcn Date"
        )
        review_pages = []
        with patch("src.processing.bulk_processor._ocr_page", return_value=text):
            result = extract_signature_date_candidates(
                Path("agreement.pdf"), [{"page": 50, "text": text}],
                {"organization": ["Gilead Sciences, Inc"]}, review_pages,
            )
        self.assertEqual(result, [])
        self.assertEqual(len(review_pages), 1)
        self.assertEqual(review_pages[0]["page"], 50)
        self.assertEqual(review_pages[0]["date_labels"], 3)
        self.assertEqual(review_pages[0]["signatory_parties"], ["Gilead Sciences, Inc"])
        self.assertEqual(review_pages[0]["extraction_status"], "REVIEW_REQUIRED")
        self.assertEqual(review_pages[0]["reason"], "UNREADABLE_SIGNATURE_DATE")
        self.assertIn("ao/lalcn", review_pages[0]["ocr_evidence"])

    def test_review_party_matching_ignores_punctuation_only(self):
        text = "DOCUMENT APPROVAL / SIGNATURES Date Fujisawa Healthcare Inc. Date"
        review_pages = []
        with patch("src.processing.bulk_processor._ocr_page", return_value=text):
            extract_signature_date_candidates(
                Path("agreement.pdf"), [{"page": 7, "text": text}],
                {"organization": ["Fujisawa Healthcare, Inc", "Gilead Sciences, Inc"]},
                review_pages,
            )
        self.assertEqual(review_pages[0]["signatory_parties"], ["Fujisawa Healthcare, Inc"])

    def test_manual_review_report_does_not_invent_dates_or_parties(self):
        results = [{
            "file_name": "agreement.pdf",
            "metadata": {
                "signature_date_review_pages": [{
                    "page": 7, "date_labels": 2, "signatory_parties": [],
                    "ocr_evidence": "SIGNATURES Date 7 JAO Date",
                    "reason": "UNREADABLE_SIGNATURE_DATE",
                    "extraction_status": "REVIEW_REQUIRED",
                }],
                "signature_date_candidates": [{
                    "page": 8, "party": None, "original_text": "1/14/08",
                    "normalized_candidates": ["2008-01-14"], "snippet": "1/14/08 Date",
                    "extraction_status": "REVIEW_REQUIRED",
                }],
            },
        }]
        with tempfile.TemporaryDirectory() as folder:
            path = save_signature_date_manual_review(results, Path(folder) / "review.csv")
            with path.open(encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
        self.assertEqual([row["page_number"] for row in rows], ["8", "7"])
        self.assertEqual(rows[0]["extracted_date"], "1/14/08 (2008-01-14)")
        self.assertEqual(rows[1]["extracted_date"], "")
        self.assertTrue(all(row["organization"] == "UNRESOLVED" for row in rows))
        self.assertTrue(all(row["status"] == "REVIEW_REQUIRED" for row in rows))
        self.assertEqual(rows[1]["review_reason"], "UNREADABLE_SIGNATURE_DATE")

    def test_explicit_approval_promotes_therapeutic_mapping(self):
        area = "Infectious Diseases / HIV"
        metadata = {
            "therapeutic_area_candidates": [area],
            "therapeutic_area_product_sources": {area: ["VIREAD"]},
        }
        pages = [{"page": 1, "text": "The agreement concerns VIREAD."}]
        mappings = {"therapeutic_area": {area: "HIV"}}
        with patch("src.processing.bulk_processor.load_business_mappings", return_value=mappings):
            result = enrich_field_statuses(
                Path("agreement.pdf"), pages[0]["text"], metadata, pages
            )
        self.assertEqual(result["therapeutic_area"], "HIV")
        self.assertEqual(
            result["field_review_statuses"]["Therapeutic Area"], "APPROVED_MAPPING"
        )
        self.assertIn("VIREAD", result["field_evidence"]["therapeutic_area"]["snippet"])

    def test_ambiguous_same_page_territory_headings_are_not_assigned(self):
        pages = [{
            "page": 4,
            "text": (
                "APPENDIX ONE: ALLOCATED TERRITORIES FOR SAFETY REGULATORY REPORTING\n"
                "Gilead\nCanada\nMerck\nNepal"
            ),
        }]
        metadata = {
            "organization": ["Gilead Sciences, Inc", "Merck & Co., Inc"],
            "territory_candidates": ["Canada", "Nepal"],
            "field_evidence": {"territory_candidates": {"item_evidence": {
                "Canada": {"page": 4, "snippet": "Canada"},
                "Nepal": {"page": 4, "snippet": "Nepal"},
            }}},
        }
        self.assertEqual(extract_territory_assignments(pages, metadata), [])

    def test_validation_detects_lost_values_without_flagging_added_obligation_fields(self):
        obligation = {
            "responsible_party": "Gilead",
            "source_clause": "Gilead shall notify Merck",
            "page": 2,
        }
        enriched = {**obligation, "timeline_value": 1}
        self.assertFalse(_lost_values([obligation], [enriched], "Obligation"))
        self.assertTrue(_lost_values(["Canada", "Nepal"], ["Canada"], "Country/Territory"))

    def test_validation_collects_candidate_evidence(self):
        metadata = {"field_evidence": {"territory_candidates": {"item_evidence": {
            "Canada": {"page": 3, "snippet": "Canada"},
        }}}}
        self.assertEqual(
            collect_field_evidence(metadata, "territory", "territory_candidates"),
            [{"page": 3, "snippet": "Canada"}],
        )


if __name__ == "__main__":
    unittest.main()
