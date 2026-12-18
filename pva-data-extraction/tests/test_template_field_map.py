from src.template_matching.template_field_map import extraction_summary, map_fields_to_template, template_for_record

TEMPLATE = {"file_name": "CTSRP Model.docx",
            "placeholders": ["Add protocol number here", "Insert Name of CRO", "Insert Study Drugs",
                             "0.X for drafts and X.0 for final version"]}


def field(value, value_type="explicit", review="accepted"):
    if value is None:
        return {"value": None, "value_type": "missing", "review_status": "missing"}
    return {"value": value, "value_type": value_type, "review_status": review}


FIELDS = {
    "protocol": field(["GS-US-1-0001"]),
    "organization": field(["Gilead Sciences, Inc", "Acme CRO Ltd"]),
    "products": field(None),
    "agreement_version": field("1.0"),
    "effective_date": field("2020-01-01", "inferred", "review_required"),
    "third_party_category": field(None),
}


def test_fields_are_linked_to_template_placeholders():
    links = {r["field"]: r for r in map_fields_to_template(FIELDS, TEMPLATE)}
    assert links["protocol"] == {"field": "protocol", "value_extracted": True,
                                 "template_placeholder": "Add protocol number here", "status": "filled"}
    assert links["organization"]["template_placeholder"] == "Insert Name of CRO"
    assert links["products"]["status"] == "not_filled"          # template has the field, value missing
    assert links["effective_date"]["status"] == "extracted_only"  # value found, no placeholder for it
    assert links["third_party_category"]["status"] == "missing"


def test_no_template_means_no_links_and_summary_counts():
    links = map_fields_to_template(FIELDS, None)
    assert {r["status"] for r in links} == {"extracted_only", "missing"}
    summary = extraction_summary(FIELDS, map_fields_to_template(FIELDS, TEMPLATE))
    assert summary["fields_total"] == 6 and summary["extracted"] == 4
    assert summary["explicit"] == 3 and summary["inferred"] == 1 and summary["missing"] == 2
    assert summary["template_fields_linked"] == 4 and summary["template_fields_filled"] == 3


def test_template_for_record_uses_best_template_only():
    repo = [TEMPLATE]
    assert template_for_record({"template_match": {"best_template": "CTSRP Model.docx"}}, repo) is TEMPLATE
    assert template_for_record({"template_match": {"status": "NO_TEMPLATE_FOR_DOCUMENT_TYPE",
                                                   "best_template": None}}, repo) is None
