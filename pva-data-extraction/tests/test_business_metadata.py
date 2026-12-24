"""Metadata extraction tests using synthetic text (no confidential documents)."""

from src.extraction.business_metadata import extract_business_metadata, normalize_date

FUJISAWA_TEXT = """SAFETY DATA EXCHANGE AGREEMENT
This Safety Data Exchange Agreement is made by and between Fujisawa Healthcare, Inc. and
Gilead Sciences, Inc. pursuant to the Amended and Restated Agreement dated June 10, 2004
between the parties concerning AmBisome (liposomal amphotericin B).
Each party shall report serious adverse events to the other within 15 calendar days.
The parties will cooperate on adverse event reporting and drug safety obligations.
IN WITNESS WHEREOF the parties have signed this Agreement."""

CLASSIFICATION = {"family": "PVA_AGREEMENT", "classification_method": "TITLE",
                  "matched_terms": ["PHARMACOVIGILANCE / SAFETY AGREEMENT"]}


def extract(text, file_name="doc.pdf", classification=None, legacy=None):
    return extract_business_metadata(text, file_name, classification or CLASSIFICATION, legacy_metadata=legacy or {})


def test_fujisawa_regression_separates_related_execution_and_effective_dates():
    fields = extract(FUJISAWA_TEXT, "132_Fujisawa SDE Agreement Executed 07 Jan 2005.pdf",
                     legacy={"effective_date": "June 10, 2004"})
    assert fields["type_of_document"]["value"] == "Safety Data Exchange Agreement"
    assert fields["related_agreement"]["value"] == "Amended and Restated Agreement"
    assert fields["related_agreement_date"]["value"] == "2004-06-10"
    assert fields["main_business_agreement"]["value"] == "Amended and Restated Agreement"
    # The related-agreement date must never become the SDEA effective date.
    assert fields["effective_date"]["value"] is None
    assert fields["effective_date"]["review_status"] == "missing"
    assert "related agreement date" in fields["effective_date"]["note"]
    assert fields["execution_date"]["value"] == "2005-01-07"
    assert fields["execution_date"]["value_type"] == "inferred"
    assert fields["execution_date"]["source"] == "filename"
    assert fields["products"]["value"] == ["AmBisome"]
    assert fields["active_ingredients"]["value"] == ["liposomal amphotericin B"]
    assert fields["active_ingredients"]["value_type"] == "explicit"
    assert fields["third_party_name"]["value"] == "Fujisawa Healthcare, Inc"  # legacy normalization drops "."
    assert "Gilead Sciences, Inc" in fields["organization"]["value"]
    assert fields["protocol"]["value"] is None
    assert fields["service_line_category"]["value"] == "Pharmacovigilance / Drug Safety"


def test_labelled_sdea_fields_are_explicit_with_evidence():
    text = ("SAFETY DATA EXCHANGE AGREEMENT\nEffective Date: 17 March 2008\nProtocol Number: GS-US-174-0196\n"
            "Therapeutic Area: HIV\nThird Party Type: Licensee\n")
    fields = extract(text)
    effective = fields["effective_date"]
    assert effective["value"] == "2008-03-17"
    assert effective["value_type"] == "explicit" and effective["confidence"] == "high"
    assert effective["review_status"] == "accepted"
    assert "Effective Date: 17 March 2008" in effective["evidence"]
    assert fields["protocol"]["value"][0] == "GS-US-174-0196"
    assert fields["therapeutic_area"]["value"] == "HIV"
    assert fields["third_party_type"]["value"] == "Licensee"


def test_pva_fields_from_labelled_docx_text():
    text = ("PHARMACOVIGILANCE AGREEMENT\nGilead entity: Gilead Sciences Ireland UC\n"
            "Distributor: Example Pharma Ltd\nMedicinal Products: Productone; Producttwo\n"
            "Allocated Territory: Ireland\nEffective Date of Agreement: 20 November 2026\n")
    fields = extract(text, "Distributor PVA.docx")
    assert fields["organization"]["value"] == ["Gilead Sciences Ireland UC", "Example Pharma Ltd"]
    assert fields["third_party_name"]["value"] == "Example Pharma Ltd"
    assert fields["products"]["value"] == ["Productone", "Producttwo"]
    assert fields["country_territory"]["value"] == ["Ireland"]
    assert fields["effective_date"]["value"] == "2026-11-20"
    assert fields["third_party_type"]["value"] == "Distributor"
    assert fields["third_party_type"]["review_status"] == "review_required"


def test_missing_fields_are_null_and_marked_missing():
    fields = extract("Some unrelated memo text.", classification={"family": None})
    for name in ("effective_date", "protocol", "products", "organization", "therapeutic_area",
                 "third_party_category", "type_of_document"):
        assert fields[name]["value"] is None
        assert fields[name]["review_status"] == "missing"


def test_multiple_products_and_organizations():
    text = ("SAFETY DATA EXCHANGE AGREEMENT between Bristol-Myers Squibb Company and Merck & Co., Inc. "
            "and Gilead Sciences, Inc. for the safety management of ATRIPLA, TRUVADA and VIREAD.")
    fields = extract(text)
    assert fields["products"]["value"] == ["Atripla", "Truvada", "Viread"]
    orgs = fields["organization"]["value"]
    assert any("Bristol-Myers Squibb" in o for o in orgs)
    assert any("Merck" in o for o in orgs)
    assert any("Gilead" in o for o in orgs)
    assert fields["therapeutic_area"]["value_type"] == "inferred"


def test_superseded_agreement_date_is_not_taken_as_effective_date():
    # OCR lost the year after "17 March"; the next date on the flattened line belongs to the
    # superseded agreement and must not become the effective date.
    text = ("Effective Date of Agreement: 17 March Version Number: 3.0 Supersedes: "
            "Safety Data Exchange Agreement 17 December 2007")
    effective = extract(text, "130_Aspen SDEA for TDF TDV effect 17Mar08.pdf")["effective_date"]
    assert effective["value"] != "2007-12-17"
    assert effective["value"] == "2008-03-17" and effective["source"] == "filename"


def test_conflicting_effective_dates_require_review():
    text = "Effective Date: 01 May 2007\nThis agreement is effective as of 30 October 2007."
    effective = extract(text)["effective_date"]
    assert effective["value"] == "2007-05-01"
    assert effective["alternatives"] == ["2007-10-30"]
    assert effective["review_status"] == "review_required"


def test_safety_timelines_and_termination_are_captured_for_review():
    fields = extract(FUJISAWA_TEXT + "\nEither party may terminate this Agreement upon 90 days notice.")
    assert any("15 calendar days" in s for s in fields["safety_reporting_timelines"]["value"])
    assert fields["termination_conditions"]["value"]
    assert fields["termination_conditions"]["review_status"] == "review_required"


def test_normalize_date_formats():
    assert normalize_date("15thJuly2012") == "2012-07-15"
    assert normalize_date("June 10, 2004") == "2004-06-10"
    assert normalize_date("17 Sept 2007") == "2007-09-17"
    assert normalize_date("07/03/2011") is None  # ambiguous day/month order


OCR_FUJISAWA = """SAFETY DATA EXCHANGE AGREEMENT
between Product Safety Management Department, Fujisawa and Global Drug Safety, Gilead Sciences Inc.
This Safety Data Exchange (SDE) Agreement is agreed by Fujisawa Healthcare, Inc. and Gilead
Sciences Inc. in connection with the Amended and Restated Agreement between them dated
June IO, 2004 ("Licensing Agreement") and will govern safety data exchange for AmBisome."""


def test_ocr_text_dates_departments_alias_and_review():
    from src.extraction.business_metadata import fix_ocr_digits

    assert fix_ocr_digits("dated June IO, 2004 and 1O March 2008") == "dated June 10, 2004 and 10 March 2008"
    assert fix_ocr_digits("IO March is not changed without a year") == "IO March is not changed without a year"

    fields = extract_business_metadata(OCR_FUJISAWA, "132_Fujisawa SDE Agreement Executed 07 Jan 2005.pdf",
                                       CLASSIFICATION, ocr=True)
    assert fields["related_agreement_date"]["value"] == "2004-06-10"
    assert fields["effective_date"]["value"] is None
    assert fields["related_agreement"]["note"] == 'Referred to as "Licensing Agreement"'
    assert fields["nature_of_relationship"]["value"] == "Licensing"
    assert not any(o.startswith("Global Drug Safety") for o in fields["organization"]["value"] or [])
    product = fields["products"]
    assert product["value"] == ["AmBisome"]
    assert product["review_status"] == "review_required" and product["confidence"] == "low"
    assert product["source"] == "document_text (OCR)"


CTSRP = {"family": "CTSRP_AGREEMENT", "classification_method": "TITLE", "matched_terms": []}


def test_multi_product_agreement_lists_products_not_their_components():
    text = ("PHARMACOVIGILANCE AGREEMENT for the Medicinal Products Biktarvy (bictegravir, emtricitabine, "
            "tenofovir alafenamide), Epclusa (sofosbuvir/velpatasvir) and Viread (tenofovir disoproxil fumarate).")
    fields = extract(text)
    assert fields["products"]["value"] == ["Biktarvy", "Epclusa", "Viread"]
    assert fields["products"]["value_type"] == "explicit"
    assert fields["therapeutic_area"]["value"] == ["HIV", "Hepatitis C", "HIV / Hepatitis B"]
    assert fields["therapeutic_area"]["value_type"] == "inferred"


def test_generic_licensee_product_is_reported_by_ingredient():
    fields = extract("SAFETY DATA EXCHANGE AGREEMENT for tenofovir disoproxil fumarate tablets.",
                     "130_Aspen SDEA for TDF TDV effect 17Mar08.pdf")
    assert fields["products"]["value"] == ["tenofovir disoproxil fumarate"]
    assert fields["effective_date"]["value"] == "2008-03-17" and fields["effective_date"]["source"] == "filename"
    assert fields["third_party_name"]["value"] == "Aspen" and fields["third_party_name"]["value_type"] == "inferred"


def test_ctsrp_allocated_country_cro_and_gilead_group_exclusion():
    text = ("CLINICAL TRIAL SAFETY REPORTING PROCEDURE between Kite Pharma, Inc. and PPD Development, LP. "
            "The Allocated Country for which CRO has certain regulatory reporting responsibilities with respect "
            "to the Medicinal Product as set forth herein as of the Effective Date is Japan. ")
    fields = extract(text, "10114_GS-US-611-6549_JP_CTSRP_PPD_v1.0_final_signed.pdf", CTSRP,
                     legacy={})
    assert fields["country_territory"]["value"] == ["Japan"]
    assert fields["country_territory"]["method"] == "allocated_country_statement"
    assert fields["third_party_type"]["value"] == "Contract Research Organization (CRO)"
    assert fields["third_party_category"]["value"] == "Vendor / Supplier"
    assert fields["nature_of_relationship"]["value"] == "Clinical Trial Services"
    assert "Kite" not in (fields["third_party_name"]["value"] or "")


def test_territory_definition_and_regions():
    fields = extract('PHARMACOVIGILANCE AGREEMENT. "Territory" means Sweden, Norway, Denmark and the Baltic states; '
                     "and other terms.")
    assert fields["country_territory"]["value"] == ["Sweden", "Norway", "Denmark", "Baltic states"]
    assert fields["country_territory"]["confidence"] == "high"


def test_financial_terms_need_financial_context_and_ignore_zero():
    fields = extract("WORK ORDER. The annual service fee is USD 120,000 payable quarterly. Reference 0.00 USD fee. "
                     "Section $5 of the protocol.")
    assert fields["financial_terms"]["value"] == ["USD 120,000 (annual)"]
    assert fields["financial_terms"]["review_status"] == "review_required"
    assert extract("PHARMACOVIGILANCE AGREEMENT without money.")["financial_terms"]["value"] is None


def test_legacy_ctsrp_country_list_and_letter_addressee_country():
    ctsrp = ("CLINICAL TRIAL SAFETY REPORTING PROCEDURE. 5. SCOPE 5.1 This Safety Reporting Procedure defines the "
             "safety reporting responsibilities for the following countries: Russia, Belarus and Ukraine "
             "6. GENERAL TERMS 6.1 Each Party will comply with all Applicable Laws in the United Kingdom.")
    assert extract(ctsrp, classification=CTSRP)["country_territory"]["value"] == ["Russia", "Belarus", "Ukraine"]

    letter = ("Gilead Sciences, Inc. 333 Lakeside Drive Foster City, CA 94404 USA www.gilead.com 28 April 2023 "
              "Everest Medicines II Limited Room 3306 Two Exchange Square Hong Kong RE: Termination of the "
              "Pharmacovigilance Agreement")
    territory = extract(letter, "10050_Everest Gilead PVA Termination Letter FINAL.pdf")["country_territory"]
    assert territory["value"] == ["Hong Kong"] and territory["value_type"] == "inferred"


def test_financial_terms_are_linear_on_long_digit_runs():
    import time
    start = time.perf_counter()
    extract("WORK ORDER fee " + "9" * 50000)
    assert time.perf_counter() - start < 5


def test_file_name_partner_variants():
    from src.extraction.business_metadata import _file_name_partner

    assert _file_name_partner("380_GS-US-196-0116 Roche SDEA 25 Aug 2009") == "Roche"
    assert _file_name_partner("1588_PVA BMS-Gilead ATV-COBI_Final_effective 12 Dec 2012") == "BMS"
    assert _file_name_partner("585_CO-US-164-0220_DAIDS(A5257)_ISR_28Apr2009") == "DAIDS ISR"
    assert _file_name_partner("3225_Gilead fully executed_18May2015") is None


MENARINI_TEXT = (
    "Amended and Restated Pharmacovigilance Agreement By and between Gilead Sciences International, Ltd. and "
    "A. Menarini Asia-Pacific Holdings Pte. Ltd. for the Safety Management of Multiple Gilead Medicinal Products "
    "1. BACKGROUND This Amended and Restated Pharmacovigilance Agreement dated as of the latest signature date "
    "(the \"Effective Date\") is made by and between Gilead and A Menarini Asia- Pacific Holdings Pte Ltd. "
    "Table 1 Timelines for Exchange: From Distributor to Gilead Type of Report Timeline Distributor to Gilead in "
    "Calendar Days (from Day 0) Format Means of Exchange All Fatal/Life-threatening AEs No later than 3 Source "
    "Documentation E-mail or Fax All non-serious AEs No later than 10 Source Documentation E-mail or Fax "
    "Table 2 Timelines for Exchange: From Gilead to Distributor Type of Report Timeline Gilead to Distributor in "
    "Calendar Days Format Means of Exchange All SARs originating in the Allocated Territories 12 CIOMS-I Secure "
    "E-mail Page 10 of 36 "
    "16. REVIEW OF AGREEMENT 16.1 The Parties will review this Agreement every two years as needed. "
    "17. TERMINATION OF THE AGREEMENT 17.1. This Agreement will terminate with respect to a Medicinal Product "
    "upon expiration of the Distribution Agreement for such Medicinal Product. 17.2. Gilead and Distributor "
    "agree to implement the necessary procedures to ensure Pharmacovigilance obligations are met. "
    "IN WITNESS WHEREOF the Parties have signed. SIGNED for and on behalf of Gilead Date 12 December 2018 "
    "SIGNED for and on behalf of Distributor Date 27 December 2018")


def test_section_and_table_based_clauses_title_and_company_name_territory():
    fields = extract(MENARINI_TEXT, "7193_Menarini APAC FINAL PVA v3.0.pdf")
    assert fields["agreement_title"]["value"] == "Amended and Restated Pharmacovigilance Agreement"
    terms = fields["termination_conditions"]
    assert terms["method"] == "termination_section"
    assert terms["value"][0].startswith("17.1 This Agreement will terminate")
    assert len(terms["value"]) == 2
    assert fields["safety_reporting_timelines"]["value"] == [
        "Distributor → Gilead: All Fatal/Life-threatening AEs: 3 calendar days",
        "Distributor → Gilead: All non-serious AEs: 10 calendar days",
        "Gilead → Distributor: All SARs originating in the Allocated Territories: 12 calendar days"]
    # "Asia-Pacific" in the company name is not the territory.
    assert "Asia Pacific" not in (fields["country_territory"]["value"] or [])
    # Effective Date = latest signature date.
    assert fields["effective_date"]["value"] == "2018-12-27"
    assert fields["effective_date"]["method"] == "latest_signature_date"
    assert any(o.startswith("17.2 [Gilead]") for o in fields["contractual_obligations"]["value"])


def test_contract_scope_uses_documents_of_the_agreement_date():
    from datetime import date
    from src.processing.contract_enrichment import current_scope_document, scope_documents

    def doc(family, eff, name):
        return {"classification": {"family": family}, "file": {"file_name": name},
                "supporting_metadata": {"effective_date": {"value": eff}}}

    notice_2018 = doc("PVA_NOTIFICATION", "2018-12-27", "notice 2018")
    mptl_2017 = doc("MPTL", "2017-05-01", "mptl 2017")
    mptl_2024 = doc("MPTL", "2024-12-10", "mptl 2024")
    scope = scope_documents(date(2018, 12, 27), [mptl_2024, mptl_2017, notice_2018])
    assert scope == [notice_2018, mptl_2017]  # the 2024 MPTL is a later scope
    assert current_scope_document([mptl_2024, mptl_2017, notice_2018]) is mptl_2024


def test_territories_use_sdea_country_master():
    from src.extraction import reference_data
    from src.processing.ground_truth_validation import compare

    text = ("Territory means Vietnam, South Korea, Aruba, Bermuda and Netherlands Antilles. "
            "Office in Parsippany, New Jersey; turkey farm.")
    found = [t[0] for t in reference_data.find_territories(text, include_regions=False)]
    assert found == ["Viet Nam", "Korea (South)", "Aruba", "Bermuda", "Netherlands Antilles"]
    assert reference_data.country_master()["Viet Nam"]["country_id"] == 276
    assert compare(["Viet Nam", "Eswatini"], "Vietnam, Swaziland", "country_territory")[0] == "CORRECT"
