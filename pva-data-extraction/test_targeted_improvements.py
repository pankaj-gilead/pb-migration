import unittest
from pathlib import Path

from src.processing.bulk_processor import process_document


TARGET_EXPECTATIONS = {
    "1248_CTSRP GS-US-312-0117 v1 0 sigs.pdf": {
        "territory": [
            "France", "Germany", "Italy", "United Kingdom", "United States",
        ],
        "territory_review_status": "EXTRACTED",
        "version": "1.0",
        "service_line_category_candidates": [
            "Pharmacovigilance / safety services",
        ],
    },
    "1256_CTSRP GS-US-334-0110 sigs.pdf": {
        "territory": ["United States"],
        "territory_review_status": "EXTRACTED",
    },
    "sample_agreement4.pdf": {
        "territory": ["Denmark", "Finland", "Iceland", "Norway", "Sweden"],
        "territory_review_status": "EXTRACTED",
    },
    "sample_agreement5.pdf": {
        "territory": ["Belgium", "Luxembourg", "Netherlands"],
        "territory_review_status": "EXTRACTED",
    },
    "sample_agreement19.pdf": {
        "territory": [
            "East Timor", "Fiji", "Kiribati", "Nauru", "Palau",
            "Papua New Guinea", "Samoa", "Solomon Islands", "Tonga", "Tuvalu",
            "Vanuatu",
        ],
        "territory_review_status": "EXTRACTED",
    },
    "130_Aspen SDEA for TDF TDV effect 17Mar08.pdf": {
        "territory": [
            "Algeria", "Angola", "Benin", "Botswana", "Burkina Faso",
            "Burundi", "Cameroon", "Cape Verde", "Central African Republic",
            "Chad", "Comoros", "Congo", "Cote d'Ivoire",
            "Democratic Republic of the Congo", "Djibouti", "Egypt",
            "Equatorial Guinea", "Eritrea", "Ethiopia", "Gabon", "Gambia",
            "Ghana", "Guinea", "Guinea-Bissau", "Kenya", "Lesotho", "Liberia",
            "Libya", "Madagascar", "Malawi", "Mali", "Mauritania", "Mauritius",
            "Morocco", "Mozambique", "Namibia", "Niger", "Nigeria", "Rwanda",
            "Sao Tome and Principe", "Senegal", "Seychelles", "Sierra Leone",
            "Somalia", "South Africa", "Sudan", "Swaziland", "Tanzania", "Togo",
            "Tunisia", "Uganda", "Zambia", "Zimbabwe",
        ],
        "territory_review_status": "EXTRACTED",
        "nature_of_relationship": "Manufacturing and Distribution",
        "relationship_candidates": ["Distribution"],
        "main_business_agreement": None,
        "main_business_agreement_candidates": [
            "Manufacture and Distribution Agreement dated 27 November 2007",
            "Manufacture and Distribution Agreement dated 12 October 2005",
        ],
        "main_business_agreement_review_status": "REVIEW_REQUIRED",
    },
    "132_Fujisawa SDE Agreement Executed 07 Jan 2005.pdf": {
        "main_business_agreement": (
            "Amended and Restated Agreement dated June 10, 2004"
        ),
        "nature_of_relationship": "Licensing",
        "products": ["AMBISOME"],
        "effective_date": None,
        "effective_date_status": "REVIEW_REQUIRED",
    },
    "139_Diatos SDEA for Dx v3.0 effect 17Mar08.pdf": {
        "territory": [],
        "territory_candidates": [
            "Austria", "Brazil", "Denmark", "Finland", "France", "Germany",
            "Greece", "Ireland", "Italy", "Netherlands", "Norway", "Portugal",
            "Sweden", "United Kingdom", "United States",
        ],
        "territory_review_status": "REVIEW_REQUIRED",
        "protocol_review_status": "NOT_APPLICABLE",
    },
    "136_CSC Pharmaceuticals SDEA multiple products effective 17 Sept 07.pdf": {
        "products": ["AMBISOME", "EMTRIVA", "TRUVADA", "VIREAD", "Hepsera"],
    },
    "1251_CTSRP GX-US-174-0196 v1 0.pdf": {
        "products": [],
        "product_review_status": "NOT_APPLICABLE",
        "territory": [],
        # No allocation schedule; India comes only from the CRO's reporting duty
        # to "the Regulatory Authority in India", so it stays a review candidate.
        "territory_candidates": ["India"],
        "territory_review_status": "REVIEW_REQUIRED",
        "version": "1.0",
        "service_line_category_candidates": [
            "Pharmacovigilance / safety services",
        ],
    },
    "sample_agreement6.pdf": {
        "territory": [],
        "territory_review_status": "NOT_APPLICABLE",
    },
    "sample_agreement9.pdf": {
        "protocol": ["GS-US-196-0103"],
        "protocol_candidates": ["GS-196-0103"],
        "protocol_review_status": "REVIEW_REQUIRED",
        "main_business_agreement": "Materials Transfer Agreement",
    },
    "sample_agreement12.pdf": {
        "protocol": ["GS-US-174-0121", "GS-US-174-0115"],
        "protocol_review_status": "REVIEW_REQUIRED",
        "version": "2.0",
        "nature_of_relationship": "Services",
        "territory": ["Bulgaria", "Poland", "Romania"],
        "territory_review_status": "EXTRACTED",
    },
    "131_Aspen SDEA Contact List Version 1.0 17 March 08.pdf": {
        "main_business_agreement": (
            "second Amended and Restated Safety Data Exchange Agreement"
        ),
    },
    "135_Atripla SDEA Contact List Version 2.0 FINAL 21 Mar 08.pdf": {
        "main_business_agreement": (
            "first Amended and Restated Safety Data Exchange Agreement"
        ),
    },
    "sample_agreement13.pdf": {
        "main_business_agreement": (
            "Third Amended and Restated Safety Data Exchange Agreement "
            "dated 1st January 2011"
        ),
    },
    "sample_agreement14.pdf": {
        "main_business_agreement": "Safety Data Exchange Agreement dated 20 July 2009",
    },
    "sample_agreement15.pdf": {
        "main_business_agreement": (
            "Safety Data Exchange Agreement dated 1st April 2009"
        ),
    },
    "sample_agreement16.pdf": {
        "main_business_agreement": "Safety Data Exchange Agreement dated 5th May 2011",
    },
    "TEST_PVA_CONTACT_LIST_CEDARBRIDGE.docx": {
        "main_business_agreement": "Pharmacovigilance Agreement",
    },
    "sample_agreement1.pdf": {
        "territory": ["Lebanon"],
        "territory_review_status": "EXTRACTED",
    },
    "sample_agreement8.pdf": {
        "territory": ["Mexico"],
        "territory_review_status": "EXTRACTED",
    },
    "sample_agreement17.pdf": {
        "territory": ["Lebanon"],
        "territory_review_status": "EXTRACTED",
    },
    "TEST_CTSRP_GS-US-555-0101.docx": {
        "territory": ["Canada"],
        "territory_review_status": "EXTRACTED",
    },
    "133_BMS-Merck-Gilead SDEA for Atripla effective 14Jan08.pdf": {
        "territory": [],
        "territory_review_status": "REVIEW_REQUIRED",
        "nature_of_relationship": [
            "Collaboration", "Joint Venture", "Distribution",
        ],
        "relationship_candidates": [
            "Collaboration", "Joint Venture", "Distribution",
        ],
        "relationship_review_status": "REVIEW_REQUIRED",
        "main_business_agreement": None,
        "main_business_agreement_candidates": [
            "Amended and Restated Collaboration Agreement dated as of September 28, 2006",
            "Access Distribution Agreement dated as of August 11, 2006",
            "EU MAH Shareholder Agreement dated as of September 29, 2006",
        ],
        "main_business_agreement_review_status": "REVIEW_REQUIRED",
    },
    "1247_CTSRP_contact list_GS-US-334-0110_PRA v1 0.pdf": {
        "products": [
            "GS-7977", "Peginterferon Alfa 2a", "Ribavirin",
        ],
        "main_business_agreement": "Safety Reporting Procedure dated 18 June 2012",
    },
    "1249_Contacts_List_DSPH_PPD_Clinops_GS-US-312-0117 10May12.pdf": {
        "main_business_agreement": "Safety Reporting Procedure dated 09 March 2012",
    },
    "1252_Contact list 174-0196 25May2012.pdf": {
        "main_business_agreement": "Safety Reporting Procedure dated 09 March 2012",
    },
    "1253_BMS Amendment 21JUNE12.pdf": {
        "document_type": "AMENDMENT",
        "version": None,
        "organization": [
            "Bristol-Myers Squibb Company", "Gilead Sciences, Inc",
        ],
        "organization_review_status": "REVIEW_REQUIRED",
        "effective_date_status": "NOT_FOUND",
        "main_business_agreement": (
            "Safety Data Exchange Agreement dated 20 April 2011"
        ),
    },
    "1254_BMS Amendment 21JUNE12 notification email.pdf": {
        "effective_date": "2012-05-03",
        "effective_date_status": "EXTRACTED",
        "products": ["GS-7977"],
        "main_business_agreement": None,
        "main_business_agreement_candidates": [
            "Existing SDEA between BMS and Pharmasset",
        ],
        "main_business_agreement_review_status": "REVIEW_REQUIRED",
    },
    "sample_agreement10.pdf": {
        "effective_date": "2009-01-07",
        "effective_date_status": "EXTRACTED",
    },
    "sample_agreement11.pdf": {
        "territory": ["United States"],
        "territory_review_status": "EXTRACTED",
    },
    "1255_Pharmasset - BMS SDEA 06-21-2011 FINAL.pdf": {
        "document_type": "AMENDMENT",
        "version": None,
        "organization": [
            "Bristol-Myers Squibb Company", "Gilead Sciences, Inc",
        ],
        "organization_review_status": "REVIEW_REQUIRED",
        "effective_date_status": "NOT_FOUND",
        "nature_of_relationship": "Collaboration",
        "main_business_agreement": (
            "Clinical Collaboration Agreement dated January 7, 2011"
        ),
        "therapeutic_area_candidates": ["Infectious Diseases"],
    },
    "1256_CTSRP GS-US-334-0110 sigs.pdf": {
        "nature_of_relationship": "Services",
        "relationship_review_status": "EXTRACTED",
    },
    "137_CSC Pharmaceuticals SDEA Summary multiple products effective 17 Sept 07.pdf": {},
    "141_DELTA SDEA Summary v2.0 30Oct07.pdf": {
        "effective_date_candidates": ["01 May"],
        "effective_date_status": "REVIEW_REQUIRED",
    },
    "sample_agreement18.pdf": {
        "effective_date_candidates": ["20/6/2006"],
        "effective_date_status": "REVIEW_REQUIRED",
    },
    "sample_agreement20.pdf": {
        "territory": [],
        "territory_candidates": ["Canada", "United States"],
        "territory_review_status": "REVIEW_REQUIRED",
    },
    "1258_15July12_LF Asia Group-Thailand PVA v2.0.pdf": {
        "territory": [],
        "territory_candidates": [
            "Bangladesh", "Bhutan", "Cambodia", "China", "Indonesia", "Laos",
            "Maldives", "Mongolia", "Myanmar", "Nepal", "Pakistan",
            "Philippines", "Sri Lanka", "Thailand",
        ],
        "territory_review_status": "REVIEW_REQUIRED",
        "main_business_agreement": None,
        "main_business_agreement_candidates": [
            "Distribution Agreement for AmBisome dated 11t~~~April2006",
            "Distribution Agreement for Viread/Truvada dated 30thMay2007",
            "Distribution Agreement for Atripla dated 19thOctober2009",
        ],
        "main_business_agreement_review_status": "REVIEW_REQUIRED",
        "nature_of_relationship": "Distribution",
        "therapeutic_area_candidates": [
            "Infectious Diseases",
            "Infectious Diseases / Antifungal",
            "Infectious Diseases / HIV",
        ],
    },
}

ATRIPLA_ALLOCATED_TERRITORIES = {
    country.strip()
    for country in ("""Canada|United States|France|Germany|Ireland|Italy|Spain|United Kingdom|
    Austria|Belgium|Denmark|Finland|Iceland|Luxembourg|Netherlands|Norway|
    Portugal|Sweden|Cyprus|Greece|Bulgaria|Czech Republic|Estonia|Hungary|
    Latvia|Lithuania|Malta|Poland|Romania|Slovakia|Slovenia|Liechtenstein|
    Switzerland|Afghanistan|Angola|Antigua and Barbuda|Bahamas|Bangladesh|
    Barbados|Belize|Benin|Bhutan|Bolivia|Botswana|Burkina Faso|Burundi|
    Cambodia|Cameroon|Cape Verde|Central African Republic|Chad|Comoros|Congo|
    Democratic Republic of the Congo|Djibouti|Dominica|Dominican Republic|
    Equatorial Guinea|Eritrea|Ethiopia|Gabon|Gambia|Ghana|Grenada|Guatemala|
    Guinea|Guinea-Bissau|Guyana|Haiti|Honduras|Cote d'Ivoire|Indonesia|
    Jamaica|Kenya|Kiribati|Kyrgyzstan|Laos|Lesotho|Liberia|Madagascar|Malawi|
    Maldives|Mali|Mauritania|Mauritius|Moldova|Mongolia|Mozambique|Myanmar|
    Namibia|Nepal|Nicaragua|Niger|Nigeria|Pakistan|Panama|Papua New Guinea|
    Rwanda|Saint Kitts and Nevis|Saint Lucia|Saint Vincent and the Grenadines|
    Samoa|Sao Tome and Principe|Senegal|Seychelles|Sierra Leone|
    Solomon Islands|Somalia|South Africa|Sudan|Suriname|Swaziland|Syria|
    Tajikistan|Tanzania|East Timor|Togo|Trinidad and Tobago|Tuvalu|Uganda|
    Uzbekistan|Ukraine|Vanuatu|Vietnam|Yemen|Zambia|Zimbabwe""").split("|")
}


class TargetedExtractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        documents = Path("documents")
        cls.results = {
            filename: process_document(documents / filename, None)
            for filename in TARGET_EXPECTATIONS
        }

    def test_targeted_documents_and_evidence(self):
        for filename, expected in TARGET_EXPECTATIONS.items():
            with self.subTest(document=filename):
                result = self.results[filename]
                self.assertEqual(result["status"], "PROCESSED", result["reason"])
                metadata = result["metadata"]
                for field, value in expected.items():
                    self.assertEqual(metadata.get(field), value, field)
                self.assertEqual(len(metadata["field_review_statuses"]), 13)

                if expected.get("territory_review_status") == "REVIEW_REQUIRED":
                    self.assertTrue(metadata["territory_candidates"])

                evidence = metadata["field_evidence"]
                for field, record in evidence.items():
                    if (
                        field in {"country_territory", "territory_source"}
                        or not record.get("value")
                    ):
                        continue
                    self.assertTrue(record.get("snippet"), field)
                    for item, item_record in record.get("item_evidence", {}).items():
                        self.assertTrue(item_record.get("snippet"), f"{field}: {item}")
                        if filename.lower().endswith(".pdf"):
                            self.assertIsNotNone(item_record.get("page"), f"{field}: {item}")

                territory_evidence = evidence.get(
                    "territory" if metadata.get("territory") else "territory_candidates"
                )
                if territory_evidence and filename.lower().endswith(".pdf"):
                    for item, item_record in territory_evidence["item_evidence"].items():
                        self.assertIsNotNone(item_record.get("page"), item)

                for field in (
                    "third_party_type",
                    "third_party_category",
                    "therapeutic_area",
                    "service_line_category",
                ):
                    self.assertIsNone(metadata.get(field), field)

        products = self.results[
            "137_CSC Pharmaceuticals SDEA Summary multiple products effective 17 Sept 07.pdf"
        ]["metadata"]["products"]
        self.assertIn("Hepsera", products)

    def test_ambiguous_territory_and_date_evidence_remain_review_only(self):
        summary = self.results[
            "137_CSC Pharmaceuticals SDEA Summary multiple products effective 17 Sept 07.pdf"
        ]["metadata"]
        self.assertEqual(
            summary["territory_candidates"],
            ["Bulgaria", "Czech Republic", "Poland", "Romania", "Slovakia"],
        )
        self.assertEqual(summary["territory_review_status"], "REVIEW_REQUIRED")

        grouped = self.results["sample_agreement20.pdf"]["metadata"]
        self.assertEqual(grouped["territory"], [])
        self.assertEqual(grouped["territory_candidates"], ["Canada", "United States"])

        signature_date = self.results["sample_agreement18.pdf"]["metadata"]
        self.assertIsNone(signature_date["effective_date"])
        self.assertEqual(
            signature_date["field_evidence"]["effective_date_candidates"]
            ["item_evidence"]["20/6/2006"]["page"],
            7,
        )

    def test_explicit_territory_scope_and_inapplicability_are_evidenced(self):
        scope = self.results["sample_agreement12.pdf"]["metadata"]
        self.assertIn("following countries", scope["field_evidence"]["territory"]["snippet"])
        self.assertEqual(
            scope["field_evidence"]["territory"]["item_evidence"]["Bulgaria"]["page"],
            4,
        )

        no_assignment = self.results["sample_agreement6.pdf"]["metadata"]
        evidence = no_assignment["field_evidence"]["territory"]
        self.assertEqual(evidence["status"], "NOT_APPLICABLE")
        self.assertIn("REGULATORY REPORTING", evidence["snippet"])
        self.assertIn("NA", evidence["snippet"])
        self.assertEqual(evidence["page"], 22)

        defined_scope = self.results["sample_agreement11.pdf"]["metadata"]
        evidence = defined_scope["field_evidence"]["territory"]
        self.assertIn("fifty (50) states", evidence["snippet"])
        self.assertEqual(evidence["page"], 5)

    def test_multiple_parent_agreements_remain_candidates_with_item_evidence(self):
        metadata = self.results[
            "1258_15July12_LF Asia Group-Thailand PVA v2.0.pdf"
        ]["metadata"]
        self.assertIsNone(metadata["main_business_agreement"])
        evidence = metadata["field_evidence"]["main_business_agreement_candidates"]
        self.assertEqual(len(evidence["item_evidence"]), 3)
        self.assertTrue(all(
            item["snippet"] and item["page"] == 2
            for item in evidence["item_evidence"].values()
        ))
        self.assertEqual(metadata["nature_of_relationship"], "Distribution")

    def test_aspen_governing_agreement_conflict_remains_reviewable(self):
        metadata = self.results[
            "130_Aspen SDEA for TDF TDV effect 17Mar08.pdf"
        ]["metadata"]
        self.assertIsNone(metadata["main_business_agreement"])
        evidence = metadata["field_evidence"][
            "main_business_agreement_candidates"
        ]["item_evidence"]
        self.assertEqual(
            evidence[
                "Manufacture and Distribution Agreement dated 27 November 2007"
            ]["page"],
            2,
        )
        self.assertEqual(
            evidence[
                "Manufacture and Distribution Agreement dated 12 October 2005"
            ]["page"],
            23,
        )
        self.assertEqual(
            metadata["nature_of_relationship"],
            "Manufacturing and Distribution",
        )
        relationship_evidence = metadata["field_evidence"][
            "nature_of_relationship"
        ]
        self.assertIn(
            "Manufacture and Distribution Agreement",
            relationship_evidence["snippet"],
        )

    def test_reference_obligations_and_inferred_business_candidates(self):
        cases = (
            ("130_Aspen SDEA for TDF TDV effect 17Mar08.pdf", "Infectious Diseases / HIV"),
            ("132_Fujisawa SDE Agreement Executed 07 Jan 2005.pdf",
             "Infectious Diseases / Antifungal"),
            ("133_BMS-Merck-Gilead SDEA for Atripla effective 14Jan08.pdf",
             "Infectious Diseases / HIV"),
        )
        for filename, area in cases:
            with self.subTest(document=filename):
                metadata = self.results[filename]["metadata"]
                self.assertTrue(metadata["obligation"])
                self.assertEqual(
                    metadata["field_review_statuses"]["Obligation"], "REVIEW_REQUIRED"
                )
                self.assertTrue(all(
                    obligation["source_clause"] and obligation["page"]
                    for obligation in metadata["obligation"]
                ))
                self.assertIn(area, metadata["therapeutic_area_candidates"])
                self.assertEqual(
                    metadata["field_review_statuses"]["Therapeutic Area"],
                    "INFERRED_REVIEW",
                )
                self.assertEqual(
                    metadata["service_line_category_candidates"],
                    ["Pharmacovigilance", "Drug Safety"],
                )
                self.assertEqual(
                    metadata["field_review_statuses"]["Service Line Category"],
                    "PENDING_APPROVED_MAPPING",
                )
                self.assertIsNone(metadata["therapeutic_area"])
                self.assertIsNone(metadata["service_line_category"])

        fujisawa = self.results[cases[1][0]]["metadata"]
        self.assertTrue(any(
            item["responsible_party"] == "Gilead"
            and item["reporting_timeline"] == "within 24 hours"
            and item["page"] == 2
            for item in fujisawa["obligation"]
        ))

    def test_atripla_territories_retain_party_assignments(self):
        metadata = self.results[
            "133_BMS-Merck-Gilead SDEA for Atripla effective 14Jan08.pdf"
        ]["metadata"]
        assignments = {item["party"]: item for item in metadata["territory_assignments"]}
        self.assertEqual(assignments["Bristol-Myers Squibb"]["countries"], [])
        self.assertIn("None", assignments["Bristol-Myers Squibb"]["heading_evidence"])
        gilead = {item["country"] for item in assignments["Gilead"]["countries"]}
        merck = {item["country"] for item in assignments["Merck"]["countries"]}
        self.assertIn("Canada", gilead)
        self.assertIn("United Kingdom", gilead)
        self.assertIn("Nepal", merck)
        self.assertIn("Syria", merck)
        self.assertFalse(gilead & merck)
        self.assertEqual(gilead | merck, set(metadata["territory_candidates"]))
        self.assertEqual(metadata["territory_review_status"], "REVIEW_REQUIRED")
        self.assertEqual(
            metadata["field_review_statuses"]["Effective Date"], "REVIEW_REQUIRED"
        )

    def test_aspen_distributor_allocation_uses_the_defined_party(self):
        metadata = self.results[
            "130_Aspen SDEA for TDF TDV effect 17Mar08.pdf"
        ]["metadata"]
        groups = metadata["territory_assignments"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["party"], "Aspen Pharmacare Holdings Limited")
        self.assertEqual(groups[0]["party_definition"]["page"], 2)
        self.assertIn("Distributor", groups[0]["party_definition"]["snippet"])
        self.assertEqual(groups[0]["source_pages"], [23])
        self.assertEqual(
            {item["country"] for item in groups[0]["countries"]},
            set(metadata["territory"]),
        )
        self.assertTrue(all(
            item["page"] == 23 and item["snippet"]
            for item in groups[0]["countries"]
        ))

    def test_effective_dates_use_the_explicit_effective_clause_as_evidence(self):
        for filename in (
            "sample_agreement10.pdf",
            "1254_BMS Amendment 21JUNE12 notification email.pdf",
        ):
            metadata = self.results[filename]["metadata"]
            evidence = metadata["field_evidence"]["effective_date"]
            self.assertIn("effective", evidence["snippet"].lower())
            self.assertIsNotNone(evidence["page"])

    def test_atriplas_governing_agreement_is_supported_by_source_text(self):
        result = self.results[
            "133_BMS-Merck-Gilead SDEA for Atripla effective 14Jan08.pdf"
        ]
        metadata = result["metadata"]
        evidence = metadata["field_evidence"][
            "main_business_agreement_candidates"
        ]["item_evidence"]
        self.assertIn(
            "Amended and Restated Collaboration Agreement dated as of September 28, 2006",
            evidence,
        )
        self.assertIn(
            "Access Distribution Agreement dated as of August 11, 2006",
            evidence,
        )
        self.assertIn(
            "EU MAH Shareholder Agreement dated as of September 29, 2006",
            evidence,
        )
        self.assertEqual(
            evidence[
                "Access Distribution Agreement dated as of August 11, 2006"
            ]["page"],
            2,
        )
        for value in metadata["relationship_candidates"]:
            self.assertTrue(
                metadata["field_evidence"]["relationship_candidates"]
                ["item_evidence"][value]["snippet"]
            )
        self.assertEqual(metadata["main_business_agreement"], None)
        self.assertEqual(metadata["effective_date_candidates"], [])

    def test_fujisawa_signature_page_does_not_create_an_unsupported_date(self):
        metadata = self.results[
            "132_Fujisawa SDE Agreement Executed 07 Jan 2005.pdf"
        ]["metadata"]
        self.assertIsNone(metadata["effective_date"])
        self.assertEqual(metadata["effective_date_status"], "REVIEW_REQUIRED")
        self.assertEqual(metadata.get("effective_date_candidates") or [], [])
        self.assertEqual(metadata["field_evidence"]["effective_date"]["page"], 7)
        evidence = metadata["field_evidence"]["nature_of_relationship"]
        self.assertIn("Licensing Agreement", evidence["snippet"])
        self.assertEqual(evidence["page"], 1)

    def test_sample9_governing_materials_transfer_agreement_is_evidenced(self):
        metadata = self.results["sample_agreement9.pdf"]["metadata"]
        evidence = metadata["field_evidence"]["main_business_agreement"]
        self.assertIn("entered into a Materials Transfer Agreement", evidence["snippet"])
        self.assertEqual(evidence["page"], 1)

    def test_notification_email_keeps_undated_sdea_as_a_review_candidate(self):
        metadata = self.results[
            "1254_BMS Amendment 21JUNE12 notification email.pdf"
        ]["metadata"]
        evidence = metadata["field_evidence"][
            "main_business_agreement_candidates"
        ]["item_evidence"]["Existing SDEA between BMS and Pharmasset"]
        self.assertIn("existing SDEA between BMS and Pharmasset", evidence["snippet"])
        self.assertEqual(evidence["page"], 1)

    def test_atriplas_allocated_territories_are_complete_and_evidenced(self):
        metadata = self.results[
            "133_BMS-Merck-Gilead SDEA for Atripla effective 14Jan08.pdf"
        ]["metadata"]
        candidates = set(metadata["territory_candidates"])
        self.assertEqual(candidates, ATRIPLA_ALLOCATED_TERRITORIES)
        self.assertEqual(len(candidates), 127)
        self.assertEqual(metadata["territory"], [])
        self.assertEqual(metadata["territory_review_status"], "REVIEW_REQUIRED")

        evidence = metadata["field_evidence"]["territory_candidates"]["item_evidence"]
        for country in candidates:
            with self.subTest(country=country):
                self.assertTrue(evidence[country]["snippet"])
                self.assertIn(evidence[country]["page"], (53, 54, 55))

        for country in ("United Kingdom", "Nepal", "Syria"):
            self.assertEqual(
                evidence[country]["evidence_origin"],
                "manual_source_transcription",
            )

    def test_diatos_allocations_include_manual_uk_and_protocol_is_not_applicable(self):
        metadata = self.results[
            "139_Diatos SDEA for Dx v3.0 effect 17Mar08.pdf"
        ]["metadata"]
        evidence = metadata["field_evidence"]["territory_candidates"][
            "item_evidence"
        ]["United Kingdom"]
        self.assertEqual(evidence["snippet"], "UK")
        self.assertEqual(evidence["page"], 23)
        self.assertEqual(
            evidence["evidence_origin"],
            "manual_source_transcription",
        )
        self.assertEqual(
            metadata["field_review_statuses"]["Protocol"],
            "NOT_APPLICABLE",
        )
        protocol_evidence = metadata["field_evidence"]["protocol"]
        self.assertIn(
            "No sponsored clinical studies are ongoing or planned",
            protocol_evidence["snippet"],
        )
        self.assertEqual(protocol_evidence["page"], 10)

    def test_csc_136_hepsera_is_supported_by_the_medicinal_product_list(self):
        metadata = self.results[
            "136_CSC Pharmaceuticals SDEA multiple products effective 17 Sept 07.pdf"
        ]["metadata"]
        self.assertIn("Hepsera", metadata["products"])
        evidence = metadata["field_evidence"]["products"]["item_evidence"][
            "Hepsera"
        ]
        self.assertEqual(evidence["page"], 2)
        self.assertIn("Hepsera", evidence["snippet"])

    def test_explicit_no_medicinal_product_is_not_applicable(self):
        metadata = self.results[
            "1251_CTSRP GX-US-174-0196 v1 0.pdf"
        ]["metadata"]
        self.assertEqual(
            metadata["field_review_statuses"]["Products"],
            "NOT_APPLICABLE",
        )
        evidence = metadata["field_evidence"]["products"]
        self.assertIn("no medicinal product in this study", evidence["snippet"])
        self.assertEqual(evidence["page"], 7)

    def test_sample9_uses_full_protocol_from_formal_study_title(self):
        metadata = self.results["sample_agreement9.pdf"]["metadata"]
        self.assertEqual(metadata["protocol"], ["GS-US-196-0103"])
        self.assertEqual(metadata["protocol_candidates"], ["GS-196-0103"])
        self.assertEqual(
            metadata["field_review_statuses"]["Protocol"],
            "REVIEW_REQUIRED",
        )
        evidence = metadata["field_evidence"]["protocol"]["item_evidence"][
            "GS-US-196-0103"
        ]
        self.assertIn("GS-US-196-0103", evidence["snippet"])
        self.assertEqual(evidence["page"], 1)
        candidate_evidence = metadata["field_evidence"][
            "protocol_candidates"
        ]["item_evidence"]["GS-196-0103"]
        self.assertIn("GS-196-0103", candidate_evidence["snippet"])
        self.assertEqual(candidate_evidence["page"], 1)

    def test_sample12_conflicting_protocol_identifiers_remain_review_required(self):
        metadata = self.results["sample_agreement12.pdf"]["metadata"]
        protocols = ["GS-US-174-0121", "GS-US-174-0115"]
        self.assertEqual(metadata["protocol"], protocols)
        self.assertEqual(
            metadata["field_review_statuses"]["Protocol"],
            "REVIEW_REQUIRED",
        )
        item_evidence = metadata["field_evidence"]["protocol"]["item_evidence"]
        for protocol in protocols:
            self.assertTrue(item_evidence[protocol]["snippet"])
            self.assertIsNotNone(item_evidence[protocol]["page"])

    def test_service_line_candidates_use_contracted_cro_duties_as_evidence(self):
        cases = (
            (
                "1248_CTSRP GS-US-312-0117 v1 0 sigs.pdf",
                6,
                "CRO will be responsible for undertaking",
            ),
            (
                "1251_CTSRP GX-US-174-0196 v1 0.pdf",
                5,
                "CRO will be responsible for undertaking",
            ),
        )
        for filename, page, clause in cases:
            with self.subTest(document=filename):
                metadata = self.results[filename]["metadata"]
                evidence = metadata["field_evidence"][
                    "service_line_category_candidates"
                ]["item_evidence"]["Pharmacovigilance / safety services"]
                self.assertIn(clause, evidence["snippet"])
                self.assertNotIn("Global Safety Database", evidence["snippet"])
                self.assertEqual(evidence["page"], page)

    def test_pharmasset_relationship_evidence_uses_agreement_not_email(self):
        result = self.results[
            "1255_Pharmasset - BMS SDEA 06-21-2011 FINAL.pdf"
        ]
        evidence = result["metadata"]["field_evidence"]["nature_of_relationship"]
        self.assertIn("Clinical Collaboration Agreement", evidence["snippet"])
        self.assertNotIn("E-mail:", evidence["snippet"])
        self.assertEqual(evidence["page"], 11)

    def test_pharmasset_amendment_uses_current_parties_not_original_sdea_parties(self):
        metadata = self.results[
            "1255_Pharmasset - BMS SDEA 06-21-2011 FINAL.pdf"
        ]["metadata"]
        self.assertEqual(
            metadata["organization"],
            ["Bristol-Myers Squibb Company", "Gilead Sciences, Inc"],
        )
        self.assertNotIn("Pharmasset Inc", metadata["organization"])
        self.assertEqual(
            metadata["field_review_statuses"]["Organization"],
            "REVIEW_REQUIRED",
        )
        item_evidence = metadata["field_evidence"]["organization"][
            "item_evidence"
        ]
        for party in metadata["organization"]:
            self.assertEqual(item_evidence[party]["page"], 1)

    def test_amendment_titles_control_document_type(self):
        for filename in (
            "1253_BMS Amendment 21JUNE12.pdf",
            "1255_Pharmasset - BMS SDEA 06-21-2011 FINAL.pdf",
        ):
            with self.subTest(document=filename):
                metadata = self.results[filename]["metadata"]
                evidence = metadata["field_evidence"]["document_type"]
                self.assertEqual(metadata["document_type"], "AMENDMENT")
                self.assertEqual(
                    metadata["field_review_statuses"]["Type of Document"],
                    "EXTRACTED",
                )
                self.assertIn("AMENDMENT", evidence["snippet"])
                self.assertEqual(evidence["page"], 1)
                self.assertEqual(
                    metadata["field_review_statuses"]["Organization"],
                    "REVIEW_REQUIRED",
                )


if __name__ == "__main__":
    unittest.main()
