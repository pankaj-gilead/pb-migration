"""Link extracted metadata fields to the fill-in fields (placeholders) of the matched template.

Model templates mark the values a user must fill in with placeholder instructions such as
"Add protocol number here", "Insert Name of CRO" or "Insert Study Drugs"
(repository/template_repository.json -> "placeholders").

The link is made with a fixed keyword table (FIELD_PLACEHOLDER_KEYWORDS): a field is linked to the
shortest placeholder of the matched template that contains its first matching keyword. It is a rule-based
lookup, not a proof that the value was typed into that placeholder.

Per field the result says:
    filled          value extracted and the template has a matching placeholder
    not_filled      the template has a matching placeholder but no value was extracted
    extracted_only  value extracted, but the template has no matching placeholder
    missing         no value and no matching placeholder
"""

FIELD_PLACEHOLDER_KEYWORDS = {
    "protocol": ["protocol number", "protocol"],
    "organization": ["name of cro", "name of other party", "name of distributor", "gilead unit",
                     "gilead entity", "gilead address", "other party"],
    "agreement_parties": ["name of cro", "name of other party", "name of distributor", "other party"],
    "third_party_name": ["name of cro", "name of other party", "name of distributor", "other party"],
    "products": ["study drug", "brand name", "medicinal product", "product"],
    "product_names": ["study drug", "brand name", "medicinal product", "product"],
    "active_ingredients": ["/inn", "inn/", "active ingredient", "active substance"],
    "agreement_version": ["0.x for drafts", "version"],
    "effective_date": ["effective date", "date of draft or final", "effective"],
    "execution_date": ["signature", "date signed"],
    "related_agreement": ["underlying agreement", "underlying greement", "amended and restated", "licen",
                          "distribution agreement"],
    "main_business_agreement": ["underlying agreement", "underlying greement", "licen", "distribution agreement"],
    "related_agreement_date": ["date of the underlying", "agreement date"],
    "country_territory": ["territor", "country", "countries"],
    "therapeutic_area": ["therapeutic area"],
    "safety_reporting_timelines": ["calendar days", "timeline"],
    "regulatory_responsibilities": ["responsib"],
    "termination_conditions": ["terminat"],
    "agreement_title": ["title"],
}


def template_entry(repository, template_file_name):
    if not repository or not template_file_name:
        return None
    return next((t for t in repository if t.get("file_name") == template_file_name), None)


def _has_value(value):
    return value not in (None, "", [])


def map_fields_to_template(business_metadata, template):
    """Return a list of {field, value_extracted, template_placeholder, status} for every field."""
    placeholders = [p for p in (template or {}).get("placeholders", []) if isinstance(p, str)]
    lowered = [(p, p.casefold()) for p in placeholders]
    rows = []
    for name, data in (business_metadata or {}).items():
        extracted = _has_value((data or {}).get("value"))
        placeholder = None
        for keyword in FIELD_PLACEHOLDER_KEYWORDS.get(name, []):
            # Prefer the shortest matching instruction: "Insert Name of CRO" over a long conditional paragraph.
            hits = [original for original, low in lowered if keyword in low]
            placeholder = min(hits, key=len) if hits else None
            if placeholder:
                break
        if placeholder:
            status = "filled" if extracted else "not_filled"
        else:
            status = "extracted_only" if extracted else "missing"
        rows.append({"field": name, "value_extracted": extracted,
                     "template_placeholder": placeholder[:160] if placeholder else None, "status": status})
    return rows


def extraction_summary(business_metadata, field_map=None):
    """Counts used by the field-extraction screen."""
    fields = business_metadata or {}
    values = [d or {} for d in fields.values()]
    summary = {
        "fields_total": len(values),
        "extracted": sum(_has_value(d.get("value")) for d in values),
        "explicit": sum(d.get("value_type") == "explicit" for d in values),
        "normalized": sum(d.get("value_type") == "normalized" for d in values),
        "inferred": sum(d.get("value_type") == "inferred" for d in values),
        "accepted": sum(d.get("review_status") == "accepted" for d in values),
        "review_required": sum(d.get("review_status") == "review_required" for d in values),
        "missing": sum(d.get("review_status") == "missing" for d in values),
    }
    if field_map is not None:
        summary["template_fields_linked"] = sum(r["status"] in ("filled", "not_filled") for r in field_map)
        summary["template_fields_filled"] = sum(r["status"] == "filled" for r in field_map)
    return summary


def template_for_record(record, repository):
    """The matched template, or None when no template applies (e.g. SDEAs)."""
    match = record.get("template_match") or {}
    return template_entry(repository, match.get("best_template"))
