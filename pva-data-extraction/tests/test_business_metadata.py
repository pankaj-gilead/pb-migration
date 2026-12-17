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


def extract(text, file_name="doc.pdf", classification=CLASSIFICATION, legacy=None):
    return extract_business_metadata(text, file_name, classification, legacy_metadata=legacy or {})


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
