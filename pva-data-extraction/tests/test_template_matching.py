"""Classification vs template matching, using the repository's model templates."""

import pytest

from src.template_matching.template_match_service import classify, confidence_level, match_template
from src.utils.content_parser import ParsedContent


def parsed_from(text, title_hint=None):
    return ParsedContent(status="parsed", file_type=".docx", classification_text=text,
                         extraction_text=text, matching_text=text, title_hint=title_hint)


def template(repository, file_name):
    return next(t for t in repository if t["file_name"] == file_name)


def run(parsed, repository):
    summary, _ = classify(parsed)
    return summary, match_template(parsed, summary["family"], summary["method"], repository)


def test_exact_template_text_ranks_that_template_first(repository):
    model = template(repository, "FINAL Distributor PVA Model Document v25.0 Effective 06 February 2024.docx")
    parsed = parsed_from(" ".join(model["headings"]) + " " + model["fingerprint_text"],
                         title_hint="PHARMACOVIGILANCE AGREEMENT")
    summary, match = run(parsed, repository)
    assert summary["family"] == "PVA_AGREEMENT"
    assert match["best_template"] == model["file_name"]
    assert match["status"] == "UNVERIFIED_CANDIDATE"
    assert match["review_required"] is True
    assert match["alternatives"], "other family templates should be returned as candidates"
    assert match["extraction_rule_set"] == "pva_agreement_rules"


def test_similar_document_still_matches_within_family(repository):
    model = template(repository, "CTSRP Contact List model document v7.3_26Feb2026.docx")
    words = model["fingerprint_text"].split()
    parsed = parsed_from(" ".join(words[: len(words) // 2]), title_hint="CTSRP Contact List")
    summary, match = run(parsed, repository)
    assert summary["family"] == "CTSRP_CONTACT_LIST"
    assert match["best_template"] == model["file_name"]


def test_multiple_candidates_have_scores_and_evidence(repository):
    model = template(repository, "CTSRP Model Doc v7.9_20Jan2026.docx")
    parsed = parsed_from(model["fingerprint_text"], title_hint="CLINICAL TRIAL SAFETY REPORTING PROCEDURE")
    _, match = run(parsed, repository)
    assert match["best_template"].startswith("CTSRP Model Doc")
    assert match["alternatives"][0]["template"].startswith("CTSRP Model Doc")
    assert match["score_margin"] >= 0
    assert "text_score" in match["evidence"]


def test_unmatched_document_is_unclassified(repository):
    summary, match = run(parsed_from("Quarterly cafeteria menu and parking update."), repository)
    assert summary["family"] is None
    assert match["status"] == "UNCLASSIFIED" and match["best_template"] is None


def test_content_not_filename_drives_classification(repository):
    # Without a file name, a CTSRP body is classified by content.
    summary, _ = run(parsed_from("CLINICAL TRIAL SAFETY REPORTING PROCEDURE for study GS-US-174-0196"),
                     repository)
    assert summary["family"] == "CTSRP_AGREEMENT"


@pytest.mark.usefixtures("repository")
def test_missing_repository_is_reported():
    summary, _ = classify(parsed_from("PHARMACOVIGILANCE AGREEMENT"))
    assert match_template(parsed_from("x"), summary["family"], summary["method"], None)["status"] == \
        "REPOSITORY_UNAVAILABLE"


def test_confidence_levels_are_rule_based_and_flag_ambiguity():
    assert confidence_level("TITLE", 0.6, 0.3) == "high"
    assert confidence_level("WEIGHTED_RULES", 0.6, 0.3) == "medium"
    assert confidence_level("TITLE", 0.6, 0.58) == "low"   # ambiguous: tiny margin
    assert confidence_level("TITLE", 0.2, 0.0) == "low"


def test_ranking_ignores_template_only_structure_bonus(repository, monkeypatch):
    # The repository matcher gives the Non-Distributor model a fixed structure bonus,
    # so its final score can win even when the text matches the Distributor model better.
    import src.template_matching.template_match_service as service

    fake = [
        {"template": "Non-Distributor", "fingerprint_score": 0.383, "text_score": 0.091, "heading_score": 0.031},
        {"template": "Distributor", "fingerprint_score": 0.346, "text_score": 0.121, "heading_score": 0.038},
    ]
    monkeypatch.setattr(service, "fingerprint_match", lambda *a, **k: fake)
    match = match_template(parsed_from("x"), "PVA_AGREEMENT", "TITLE", repository)
    assert match["best_template"] == "Distributor"
    assert match["alternatives"][0] == {"template": "Non-Distributor", "match_score": 0.076,
                                        "repository_score": 0.383}


def test_sdea_is_ranked_against_pva_templates_as_equivalent(repository):
    # Business clarification: PVA and SDEA are the same document type.
    model = template(repository, "FINAL Distributor PVA Model Document v25.0 Effective 06 February 2024.docx")
    parsed = parsed_from(model["fingerprint_text"], title_hint="SAFETY DATA EXCHANGE AGREEMENT")
    summary, _ = classify(parsed)
    assert summary["family"] == "SDEA_AGREEMENT"
    match = match_template(parsed, summary["family"], summary["method"], repository,
                           document_type="Safety Data Exchange Agreement")
    assert match["status"] == "UNVERIFIED_CANDIDATE"
    assert match["best_template"] == model["file_name"] and match["template_family"] == "PVA_AGREEMENT"
    assert match["family_equivalence"]["family"] == "SDEA_AGREEMENT"
    assert match["confidence"] in ("medium", "low") and match["review_required"] is True
    assert match["extraction_rule_set"] == "sdea_rules"


def test_agreement_summary_is_not_forced_onto_a_template(repository):
    model = template(repository, "FINAL Distributor PVA Model Document v25.0 Effective 06 February 2024.docx")
    parsed = parsed_from(model["fingerprint_text"], title_hint="PHARMACOVIGILANCE AGREEMENT")
    summary, _ = classify(parsed)
    match = match_template(parsed, summary["family"], summary["method"], repository,
                           document_type="Agreement Summary")
    assert match["status"] == "NO_TEMPLATE_FOR_DOCUMENT_TYPE" and match["best_template"] is None
    assert match["closest_reference_templates"]


def test_file_name_identifies_supporting_documents():
    from src.template_matching.rule_based_family_matcher import classify_text

    body = "PHARMACOVIGILANCE AGREEMENT CONTACT LIST ALLOCATED COUNTRY RESPONSIBILITY details follow"
    cases = {
        "10040_Stendhal FINAL MPTL v8.0 Effective 26 April 2023.pdf": "MPTL",
        "1993_Neopharm PVA notification email 29May2013.pdf": "PVA_NOTIFICATION",
        "10802_Internal Memo_12Jun2024.pdf": "INTERNAL_MEMO",
        "10409_CTSRP Letter of Intent_GS-US-598-6168 v1.0_signed.pdf": "LETTER_OF_INTENT",
        "10540_Internal notification_Updated Contact list for MOU with MSD.pdf": "PVA_NOTIFICATION",
        "137_CSC Pharmaceuticals SDEA Summary multiple products effective 17 Sept 07.pdf": "AGREEMENT_SUMMARY",
        "1255_Pharmasset - BMS SDEA 06-21-2011 FINAL.pdf": "SDEA_AGREEMENT",
        "3623_GS-US-337-1903 Work order CONTACT LIST.pdf": "CTSRP_CONTACT_LIST",
        "3538_Mylan-Lupin-Teva FTC-TDF REMS Program MOU (FINAL EXECUTED) effective 21 Oct 2014.pdf": "PVA_AGREEMENT",
        "5085_MOU with MSD_GS-US-342-3921.pdf": "CTSRP_AGREEMENT",
        "8366_Lilly SDEA Fully Executed 01Nov2019_Contact List removed.pdf": "SDEA_AGREEMENT",
    }
    for name, family in cases.items():
        result = classify_text(body, None, name)
        if family is None:
            assert result["classification_method"] != "FILE_NAME", name
        else:
            assert (result["family"], result["classification_method"]) == (family, "FILE_NAME"), name


def test_email_header_wins_over_file_name_and_body():
    from src.template_matching.rule_based_family_matcher import classify_text

    text = "Subject: PVA v6.0 Harvester\nFrom: Drug Safety\nTo: Team\n\nPlease find the PVA CONTACT LIST attached."
    result = classify_text(text, None, "10036_Harvester PVA v6.0.msg")
    assert result["family"] == "PVA_NOTIFICATION"


def test_near_tie_is_reported_as_ambiguous(repository, monkeypatch):
    import src.template_matching.template_match_service as service

    fake = [{"template": "A", "fingerprint_score": 0.5, "text_score": 0.60, "heading_score": 0.0},
            {"template": "B", "fingerprint_score": 0.5, "text_score": 0.59, "heading_score": 0.0}]
    monkeypatch.setattr(service, "fingerprint_match", lambda *a, **k: fake)
    match = match_template(parsed_from("x"), "PVA_AGREEMENT", "TITLE", repository)
    assert match["status"] == "AMBIGUOUS_CANDIDATES" and match["confidence"] == "low"


def test_memo_file_name_outranks_its_email_style_header():
    from src.template_matching.rule_based_family_matcher import classify_text

    text = "From: Drug Safety\nTo: File\nSubject: PVA implementation\n\nThe contact list was updated."
    assert classify_text(text, None, "10000_Internal Memo_06APR2023.pdf")["family"] == "INTERNAL_MEMO"


def test_dissimilar_document_reports_low_similarity(repository, monkeypatch):
    import src.template_matching.template_match_service as service

    fake = [{"template": "A", "fingerprint_score": 0.1, "text_score": 0.06, "heading_score": 0.0},
            {"template": "B", "fingerprint_score": 0.1, "text_score": 0.05, "heading_score": 0.0}]
    monkeypatch.setattr(service, "fingerprint_match", lambda *a, **k: fake)
    match = match_template(parsed_from("x"), "PVA_NOTIFICATION", "FILE_NAME", repository)
    assert match["status"] == "LOW_SIMILARITY" and match["best_template"] is None
    assert [c["template"] for c in match["closest_reference_templates"]] == ["A", "B"]
