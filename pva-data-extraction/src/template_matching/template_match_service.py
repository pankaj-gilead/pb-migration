"""Document classification and template matching as two separate steps.

1. Classification (rule_based_family_matcher.classify_text): which document
   family is this? e.g. PVA_AGREEMENT, CTSRP_CONTACT_LIST.
2. Template matching (template_fingerprint_matcher.fingerprint_match): which
   known model template within that family is most similar?

The repository's existing matchers are reused unchanged. This module adds a
consistent result shape, alternative candidates, matching evidence, and a
categorical, rule-based confidence level.

Confidence levels are NOT probabilities and are not calibrated against
known document/template pairs. They are defined as:
    high   - title-based classification, top score >= 0.45 and margin >= 0.10
    medium - top score >= 0.30 and margin >= 0.05
    low    - any other positive score
A top candidate is always reported as UNVERIFIED_CANDIDATE, following the
repository's rule that exact template provenance is not yet verified.
"""

import io
import json
from contextlib import redirect_stdout

from config.settings import EXACT_TEMPLATE_IDENTIFICATION_VERIFIED, TEMPLATE_REPOSITORY_FILE
from src.template_matching.rule_based_family_matcher import classify_text
from src.template_matching.template_fingerprint_matcher import fingerprint_match

HIGH_SCORE, HIGH_MARGIN = 0.45, 0.10
MEDIUM_SCORE, MEDIUM_MARGIN = 0.30, 0.05

EXTRACTION_RULE_SETS = {
    "PVA_AGREEMENT": "pva_agreement_rules",
    "PVA_CONTACT_LIST": "contact_list_rules",
    "SDEA_CONTACT_LIST": "contact_list_rules",
    "CTSRP_CONTACT_LIST": "contact_list_rules",
    "CTSRP_AGREEMENT": "ctsrp_rules",
    "CTSRP_CHECKLIST": "checklist_rules",
    "PVA_NOTIFICATION": "notification_rules",
    "ACRD": "acrd_rules",
    "MPTL": "mptl_rules",
    "WORK_ORDER": "work_order_rules",
}


def load_template_repository(path=TEMPLATE_REPOSITORY_FILE):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, list) else None
    except (OSError, ValueError):
        return None


def confidence_level(classification_method, top_score, second_score):
    margin = top_score - second_score
    if classification_method == "TITLE" and top_score >= HIGH_SCORE and margin >= HIGH_MARGIN:
        return "high"
    if top_score >= MEDIUM_SCORE and margin >= MEDIUM_MARGIN:
        return "medium"
    return "low"


def classify(parsed):
    classification = classify_text(parsed.classification_text, parsed.title_hint)
    return {
        "family": classification.get("family"),
        "status": classification.get("status"),
        "method": classification.get("classification_method"),
        "rule_score": classification.get("score"),
        "matched_terms": classification.get("matched_terms", []),
        "all_scores": {k: v for k, v in (classification.get("all_scores") or {}).items() if v},
    }, classification


def match_template(parsed, family, classification_method, repository, top_n=3):
    result = {
        "status": "NOT_ATTEMPTED",
        "best_template": None,
        "alternatives": [],
        "score": None,
        "score_margin": None,
        "confidence": None,
        "evidence": {},
        "verified": EXACT_TEMPLATE_IDENTIFICATION_VERIFIED,
        "extraction_rule_set": EXTRACTION_RULE_SETS.get(family, "generic_rules"),
        "review_required": True,
    }
    if not family:
        result["status"] = "UNCLASSIFIED"
        return result
    if repository is None:
        result["status"] = "REPOSITORY_UNAVAILABLE"
        return result
    if not any(t.get("template_type") == family for t in repository):
        result["status"] = "NO_FAMILY_TEMPLATES"
        return result

    try:
        with redirect_stdout(io.StringIO()):
            matches = fingerprint_match(parsed.matching_text, family, top_n=max(top_n, 2),
                                        repository=repository)
    except Exception as exc:
        result["status"] = f"MATCHER_ERROR: {type(exc).__name__}"
        return result

    positive = [m for m in matches or [] if isinstance(m.get("fingerprint_score"), (int, float))
                and m["fingerprint_score"] > 0]
    if not positive:
        result["status"] = "NO_POSITIVE_MATCH"
        return result

    top = positive[0]
    second = positive[1]["fingerprint_score"] if len(positive) > 1 else 0.0
    level = confidence_level(classification_method, top["fingerprint_score"], second)
    result.update(
        status="VERIFIED_MATCH" if EXACT_TEMPLATE_IDENTIFICATION_VERIFIED else "UNVERIFIED_CANDIDATE",
        best_template=top["template"],
        score=round(float(top["fingerprint_score"]), 4),
        score_margin=round(float(top["fingerprint_score"] - second), 4),
        confidence=level,
        alternatives=[{"template": m["template"], "score": round(float(m["fingerprint_score"]), 4)}
                      for m in positive[1:top_n]],
        evidence={
            "text_score": top.get("text_score"),
            "heading_score": top.get("heading_score"),
            "business_score": top.get("business_score"),
            "structure_score": top.get("structure_score"),
            "matched_headings": top.get("matched_headings", [])[:10],
            "business_terms": top.get("business_matches", [])[:10],
        },
        review_required=not EXACT_TEMPLATE_IDENTIFICATION_VERIFIED or level != "high",
    )
    if len(positive) > 1 and result["score_margin"] < MEDIUM_MARGIN:
        result["ambiguous"] = True
    return result
