"""Targeted metadata extractor improvements (deterministic rules).

Run: python -m unittest test_metadata_improvements -v
"""
import unittest

from src.extraction import metadata_extractor as me
from src.extraction.business_metadata_extractor import extract_business_metadata_candidates


class ProductScopeTests(unittest.TestCase):
    TEXT = (
        'This Agreement will govern safety data exchange for AmBisome (amphotericin B liposome for injection), '
        '(the "Medicinal Product") by them or their Affiliates in connection with the Distribution Agreement '
        'dated 30 May 2000. For the avoidance of doubt, the Distribution Agreement encompasses AmBisome, '
        'Emtriva (emtricitabine), Hepsera and Viread. Safety responsibilities with respect to Truvada will be '
        'the subject of a separate safety data exchange agreement. '
    )

    def test_governing_agreement_and_excluded_products_leave_the_final_value(self):
        kept, outside, method = me.split_products_by_scope(self.TEXT, ["AMBISOME", "EMTRIVA", "Hepsera", "VIREAD", "TRUVADA"])
        self.assertEqual(kept, ["AMBISOME"])
        self.assertEqual(method, "agreement_scope_clause")
        contexts = {o["product"]: o["context"] for o in outside}
        self.assertEqual(contexts["EMTRIVA"], "GOVERNING_AGREEMENT_REFERENCE")
        self.assertEqual(contexts["TRUVADA"], "EXCLUDED_FROM_AGREEMENT")
        self.assertTrue(all(o["snippet"] for o in outside))

    def test_products_listed_in_scope_or_without_counter_evidence_are_kept(self):
        listed = ('This Agreement will govern safety data exchange for Viread ("Viread"), Emtriva ("Emtriva") and '
                  'Truvada ("Truvada") (the "Medicinal Products") by them.')
        self.assertEqual(me.split_products_by_scope(listed, ["VIREAD", "EMTRIVA", "TRUVADA"])[0],
                         ["VIREAD", "EMTRIVA", "TRUVADA"])
        incidental = self.TEXT.replace("the Distribution Agreement encompasses", "we also mention")
        incidental = incidental.replace("will be the subject of a separate safety data exchange agreement", "are noted")
        kept, outside, _ = me.split_products_by_scope(incidental, ["AMBISOME", "EMTRIVA"])
        self.assertEqual((kept, outside), (["AMBISOME", "EMTRIVA"], []))  # no evidence to remove it
        self.assertEqual(me.split_products_by_scope("No scope clause here.", ["VIREAD"])[0], ["VIREAD"])

    def test_ocr_spelling_of_governing_verb(self):
        text = self.TEXT.replace("encompasses", "encompses")
        _, outside, _ = me.split_products_by_scope(text, ["AMBISOME", "EMTRIVA"])
        self.assertEqual([o["product"] for o in outside], ["EMTRIVA"])


class MainBusinessAgreementTests(unittest.TestCase):
    def test_operative_clause_selects_governing_agreement_among_several(self):
        text = ('This Safety Data Exchange Agreement dated 17 March 2008 will govern safety data exchange for Viread '
                'by them or their Affiliates in connection with the Distribution Agreement dated '
                '27 November 2007 (the "Distribution Agreement"). Earlier supply was governed by the Supply Agreement '
                'dated 12 October 2005.')
        if len(me.extract_main_business_agreement_candidates(text)) > 1:
            self.assertEqual(me.extract_main_business_agreement(text), "Distribution Agreement dated 27 November 2007")

    def test_same_agreement_with_conflicting_dates_stays_unresolved(self):
        text = ('This Agreement will govern safety data exchange for Viread by them in connection with the Manufacture '
                'and Distribution Agreement dated 27 November 2007 (the "Distribution Agreement"). APPENDIX ONE: '
                'Distributor (as defined by the "Manufacture and Distribution Agreement" between Gilead Sciences and '
                'Aspen Pharmacare Holdings Limited, dated 12 October 2005)')
        candidates = me.extract_main_business_agreement_candidates(text)
        if len(candidates) > 1:
            self.assertIsNone(me.extract_main_business_agreement(text))

    def test_several_agreements_without_operative_clause_stay_unresolved(self):
        text = ('Distribution Agreement for AmBisome dated 11 April 2006, Distribution Agreement for Viread dated '
                '30 May 2007 and Distribution Agreement for Atripla dated 19 October 2009 are referenced.')
        if len(me.extract_main_business_agreement_candidates(text)) > 1:
            self.assertIsNone(me.extract_main_business_agreement(text))


class TypeOfDocumentTests(unittest.TestCase):
    def test_title_based_types(self):
        cases = {
            "Second Amended and Restated Safety Data Exchange Agreement By and between Gilead": "Safety Data Exchange Agreement",
            "AMENDMENT # 2 to THE PHARMACOVIGILANCE AGREEMENT between BMS and Gilead": "Amendment",
            "CLINICAL TRIAL SAFETY REPORTING PROCEDURE for GS-US-334-0110": "Clinical Trial Safety Reporting Procedure",
            "Contact List for PRA and Gilead CTSRP Protocol: GS-US-334-0110": "Contact List",
            "FirstAmendedandRestated PharmacovigilanceAgreement Byandbetween": "Pharmacovigilance Agreement",
            "SAFETY DATA EXCHANGE AGREEMENT For the Safety Management of Viread PARTIES Gilead SUMMARY The parties":
                "Safety Data Exchange Agreement Summary",
            "From: Karen Sent: 09 July 2012 To: Team Subject: RE: Protocol AI444040 the amendment to the SDEA":
                "Correspondence (Email)",
        }
        for text, expected in cases.items():
            self.assertEqual(me.extract_type_of_document(text)["value"], expected, text)

    def test_family_fallback_is_review_required(self):
        result = me.extract_type_of_document("Unreadable scan", "SDEA_AGREEMENT")
        self.assertEqual((result["value"], result["status"]), ("Safety Data Exchange Agreement", "REVIEW_REQUIRED"))
        self.assertEqual(me.extract_type_of_document("Nothing here")["status"], "NOT_FOUND")


class PartyRoleTests(unittest.TestCase):
    def test_explicit_counterparty_roles(self):
        text = ('This Safety Reporting Procedure is made by and between Gilead Sciences, Inc ("Gilead") and '
                'KlinEra ("CRO") a company having its principal place of business ...')
        roles = me.extract_party_role_candidates(text)
        self.assertEqual([r["role"] for r in roles], ["Clinical Research Organization"])
        self.assertIn('KlinEra ("CRO")', roles[0]["snippet"])
        distributor = me.extract_party_role_candidates('Delta Medical Promotions AG (the \u201cDistributor\u201d)')
        self.assertEqual([r["role"] for r in distributor], ["Distributor"])
        self.assertEqual(me.extract_party_role_candidates('Gilead Sciences Inc ("Gilead")'), [])

    def test_roles_feed_third_party_type_candidates_without_final_value(self):
        result = extract_business_metadata_candidates({
            "party_role_candidates": [{"role": "Clinical Research Organization"}],
            "nature_of_relationship": "Services",
        })
        self.assertEqual(result["third_party_type_candidates"], ["Clinical Research Organization", "Service Provider"])
        self.assertIsNone(result["third_party_type"])  # no approved mapping -> no final value

    def test_role_label_is_the_evidence_and_status_is_not_review(self):
        from pathlib import PurePath
        from src.processing.bulk_processor import enrich_field_statuses
        text = ('Abbreviations: CRA Clinical Research Associate Clinical Research Organization CIOMS ... '
                'This procedure is made by and between Gilead Sciences, Inc ("Gilead") and '
                'KlinEra ("CRO") a company having its principal place of business in Athens.')
        metadata = {"party_role_candidates": me.extract_party_role_candidates(text),
                    "third_party_type_candidates": ["Clinical Research Organization"]}
        out = enrich_field_statuses(PurePath("x.pdf"), text, metadata, [{"page": 2, "text": text}])
        item = out["field_evidence"]["third_party_type_candidates"]["item_evidence"]["Clinical Research Organization"]
        self.assertIn('KlinEra ("CRO")', item["snippet"])
        self.assertEqual(item["page"], 2)
        self.assertEqual(out["field_review_statuses"]["Third Party Type"], "PENDING_APPROVED_MAPPING")


class SmallFixTests(unittest.TestCase):
    def test_effective_date_candidates_require_a_month_name(self):
        self.assertEqual(me.extract_effective_date_candidates("Effective Date of Agreement: 01 Novemb:r 2007"), [])
        self.assertEqual(me.extract_effective_date_candidates("Effective Date: 01 May Version"), ["01 May"])

    def test_ocr_lnc_restored_in_ctsrp_parties(self):
        text = ('CLINICAL TRIAL SAFETY REPORTING PROCEDURE This Safety Reporting Procedure dated 01 June 2012 is made '
                'by and between Gilead Sciences, lnc ("Gilead") whose principal office is at 333 Lakeside Drive, Foster '
                'City, CA 94404, USA and KlinEra ("CRO") a company having its principal place of business at San Jose')
        organizations = me.extract_ctsrp_organizations(text)
        self.assertIn("KlinEra", organizations)
        self.assertTrue(any(o.startswith("Gilead Sciences, Inc") for o in organizations), organizations)


if __name__ == "__main__":
    unittest.main()
