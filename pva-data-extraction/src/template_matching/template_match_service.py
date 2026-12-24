"""Document classification and template matching as two separate steps.

1. Classification (rule_based_family_matcher.classify_text): which document
   family is this? e.g. PVA_AGREEMENT, CTSRP_CONTACT_LIST.
2. Template matching: which known model template within that family is most
   similar? Uses the repository's fingerprint_match() to compute evidence.

Why templates are re-ranked here
--------------------------------
fingerprint_match()'s final score adds two components that do not compare
the document with the template:
  - business_score depends only on the document (identical for every template);
  - structure_score depends only on the template (e.g. the Non-Distributor PVA
    model always gets 1.0, the Distributor model 0.5).
Together they add a fixed bias that can outrank the actual text evidence. This
module therefore ranks candidates by document-vs-template evidence only:

    match_score = 0.75 * text_score (TF-IDF cosine) + 0.25 * heading_score

The repository score is still reported as `repository_score` for comparison.

Document types without any model template
------------------------------------------
The template repository has no agreement-summary, internal-memo or termination-letter
model. Such documents are classified but not assigned a template; status is
NO_TEMPLATE_FOR_DOCUMENT_TYPE (or NO_FAMILY_TEMPLATES) and the nearest templates are
listed only as `closest_reference_templates`.

SDEA = PVA
----------
The business confirmed (SDEA Data Extraction meeting, 18 Dec) that PVA and SDEA (SDA)
agreements are effectively the same document type; the PVA model documents are the
current SDEA templates. SDEA_AGREEMENT documents are therefore ranked against the
PVA_AGREEMENT templates (`template_family`), flagged with `family_equivalence`, and their
confidence is capped at "medium" because legacy SDEAs pre-date the current PVA models.

Confidence levels are NOT probabilities and are not calibrated against known
document/template pairs:
    high   - title-based classification, match_score >= 0.45, margin >= 0.10
    medium - match_score >= 0.30 and margin >= 0.05
    low    - any other positive score
Candidates are always UNVERIFIED (exact provenance not yet validated).
"""

import io
import json
from contextlib import redirect_stdout

from config.settings import EXACT_TEMPLATE_IDENTIFICATION_VERIFIED, TEMPLATE_REPOSITORY_FILE
from src.template_matching.rule_based_family_matcher import classify_text
from src.template_matching.template_fingerprint_matcher import fingerprint_match

TEXT_WEIGHT, HEADING_WEIGHT = 0.75, 0.25
HIGH_SCORE, HIGH_MARGIN = 0.45, 0.10
MEDIUM_SCORE, MEDIUM_MARGIN = 0.30, 0.05
AMBIGUOUS_MARGIN = 0.02
# Below this best score, a family with several templates reports LOW_SIMILARITY instead of a candidate.
MIN_MATCH_SCORE = 0.10

# business_metadata `type_of_document` values for which no model template exists.
DOCUMENT_TYPES_WITHOUT_TEMPLATES = {
    "Agreement Summary": "The template repository has no agreement-summary model template.",
    "Termination Document": "Termination letter templates are legacy .doc files not in the template repository.",
    "Internal Memo": "The template repository has no internal-memo model template.",
    "Letter of Intent": "The template repository has no letter-of-intent model template.",
}

# Families ranked against another family's templates (see "SDEA = PVA" above).
TEMPLATE_FAMILY_EQUIVALENTS = {"SDEA_AGREEMENT": "PVA_AGREEMENT"}
EQUIVALENCE_BASIS = ("PVA and SDEA agreements are the same document type (business clarification, "
                     "SDEA Data Extraction meeting 18 Dec); PVA model documents are the SDEA templates.")

EXTRACTION_RULE_SETS = {
    "PVA_AGREEMENT": "pva_agreement_rules",
    "SDEA_AGREEMENT": "sdea_rules",
    "PVA_CONTACT_LIST": "contact_list_rules",
    "SDEA_CONTACT_LIST": "contact_list_rules",
    "CTSRP_CONTACT_LIST": "contact_list_rules",
    "CTSRP_AGREEMENT": "ctsrp_rules",
    "CTSRP_CHECKLIST": "checklist_rules",
    "PVA_NOTIFICATION": "notification_rules",
    "AGREEMENT_SUMMARY": "summary_rules",
    "INTERNAL_MEMO": "memo_rules",
    "LETTER_OF_INTENT": "letter_of_intent_rules",
    "ACRD": "acrd_rules",
    "MPTL": "mptl_rules",
    "WORK_ORDER": "work_order_rules",
}
SDEA_RULE_SET = "sdea_rules"
TITLE_LEVEL_METHODS = ("TITLE", "FILE_NAME")


def load_template_repository(path=TEMPLATE_REPOSITORY_FILE):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, list) else None
    except (OSError, ValueError):
        return None


def confidence_level(classification_method, top_score, second_score):
    margin = top_score - second_score
    if classification_method in TITLE_LEVEL_METHODS and top_score >= HIGH_SCORE and margin >= HIGH_MARGIN:
        return "high"
    if top_score >= MEDIUM_SCORE and margin >= MEDIUM_MARGIN:
        return "medium"
    return "low"


def match_score(candidate):
    return round(TEXT_WEIGHT * float(candidate.get("text_score") or 0)
                 + HEADING_WEIGHT * float(candidate.get("heading_score") or 0), 4)


EMAIL_TYPES = (".eml", ".msg")


def classify(parsed, file_name=None, contract_class=None):
    # An e-mail subject is not a document title ("RE: PVA contact list" is still an e-mail), and an
    # e-mail's file name ("MPTL Side Letter.msg") names its topic, not its type: the header decides.
    is_email = parsed.file_type in EMAIL_TYPES
    title_hint = None if is_email else parsed.title_hint
    classification = classify_text(parsed.classification_text, title_hint, None if is_email else file_name)
    summary = {
        "family": classification.get("family"),
        "status": classification.get("status"),
        "method": classification.get("classification_method"),
        "rule_score": classification.get("score"),
        "matched_terms": classification.get("matched_terms", []),
        "all_scores": {k: v for k, v in (classification.get("all_scores") or {}).items() if v},
    }
    align_with_contract_class(summary, classification, contract_class)
    return summary, classification


# The SDEA system's contract class (PVA / CTSRP) decides the agreement and contact-list family:
# e.g. a "CTMA Supplement" registered under a PVA contract is ranked against PVA templates and
# extracted with PVA rules. Measured on run replay_20261222_110608, the classifier's family
# contradicted the contract class for 22 of 707 agreements (3.1%).
FAMILY_FOR_CLASS = {
    ("PVA_AGREEMENT", "CTSRP"): "CTSRP_AGREEMENT",
    ("SDEA_AGREEMENT", "CTSRP"): "CTSRP_AGREEMENT",
    ("CTSRP_AGREEMENT", "PVA"): "PVA_AGREEMENT",
    ("PVA_CONTACT_LIST", "CTSRP"): "CTSRP_CONTACT_LIST",
    ("SDEA_CONTACT_LIST", "CTSRP"): "CTSRP_CONTACT_LIST",
    ("CTSRP_CONTACT_LIST", "PVA"): "PVA_CONTACT_LIST",
}


def align_with_contract_class(summary, classification, contract_class):
    """Correct a family that contradicts the contract's class; the classifier's family is kept as
    `classifier_family` and the decision as `class_check`."""
    if not contract_class:
        return
    summary["contract_class"] = contract_class
    family = summary.get("family")
    aligned = FAMILY_FOR_CLASS.get((family, contract_class))
    if aligned:
        summary.update(family=aligned, classifier_family=family, class_check="corrected_by_contract_class")
        classification["family"] = aligned
        classification["classifier_family"] = family
    elif family:
        summary["class_check"] = "no_conflict"


def _candidate(match):
    return {"template": match["template"], "match_score": match_score(match),
            "repository_score": round(float(match.get("fingerprint_score") or 0), 4)}


def match_template(parsed, family, classification_method, repository, top_n=3, document_type=None):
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
        "ranking": "match_score = 0.75 x text_score + 0.25 x heading_score",
    }
    if document_type == "Safety Data Exchange Agreement":
        result["extraction_rule_set"] = SDEA_RULE_SET
    if not family:
        result["status"] = "UNCLASSIFIED"
        return result
    if repository is None:
        result["status"] = "REPOSITORY_UNAVAILABLE"
        return result
    template_family = TEMPLATE_FAMILY_EQUIVALENTS.get(family, family)
    result["template_family"] = template_family
    if template_family != family:
        result["family_equivalence"] = {"family": family, "templates_of": template_family,
                                        "basis": EQUIVALENCE_BASIS}
    family_size = sum(1 for t in repository if t.get("template_type") == template_family)
    if not family_size:
        result["status"] = "NO_FAMILY_TEMPLATES"
        result["note"] = f"The template repository has no {family} model template."
        return result

    try:
        with redirect_stdout(io.StringIO()):
            matches = fingerprint_match(parsed.matching_text, template_family, top_n=family_size,
                                        repository=repository)
    except Exception as exc:
        result["status"] = f"MATCHER_ERROR: {type(exc).__name__}"
        return result

    ranked = sorted((m for m in matches or [] if match_score(m) > 0), key=match_score, reverse=True)
    if not ranked:
        result["status"] = "NO_POSITIVE_MATCH"
        return result

    if document_type in DOCUMENT_TYPES_WITHOUT_TEMPLATES:
        result.update(
            status="NO_TEMPLATE_FOR_DOCUMENT_TYPE",
            note=(f"Classified as {family}, but the document is a {document_type}. "
                  f"{DOCUMENT_TYPES_WITHOUT_TEMPLATES[document_type]} Closest templates are shown "
                  "for reference only and are not matches."),
            closest_reference_templates=[_candidate(m) for m in ranked[:top_n]],
        )
        return result

    top = ranked[0]
    top_score = match_score(top)
    if top_score < MIN_MATCH_SCORE and family_size > 1:
        # Every template is dissimilar (e.g. an e-mail vs. the notification forms): near-equal tiny
        # scores are not a meaningful ranking.
        result.update(status="LOW_SIMILARITY", note=(
            f"Best match score {top_score} is below {MIN_MATCH_SCORE}; the document does not resemble any "
            f"{template_family} model template. Closest templates are shown for reference only."),
            closest_reference_templates=[_candidate(m) for m in ranked[:top_n]])
        return result
    second = match_score(ranked[1]) if len(ranked) > 1 else 0.0
    level = confidence_level(classification_method, top_score, second)
    if template_family != family and level == "high":
        level = "medium"
    margin = round(top_score - second, 4)
    result.update(
        status="VERIFIED_MATCH" if EXACT_TEMPLATE_IDENTIFICATION_VERIFIED else "UNVERIFIED_CANDIDATE",
        best_template=top["template"],
        score=top_score,
        score_margin=margin,
        confidence=level,
        alternatives=[_candidate(m) for m in ranked[1:top_n]],
        evidence={
            "text_score": top.get("text_score"),
            "heading_score": top.get("heading_score"),
            "repository_score": top.get("fingerprint_score"),
            "matched_headings": top.get("matched_headings", [])[:10],
        },
        review_required=not EXACT_TEMPLATE_IDENTIFICATION_VERIFIED or level != "high",
    )
    if len(ranked) > 1 and margin < AMBIGUOUS_MARGIN:
        result["status"] = "AMBIGUOUS_CANDIDATES"
        result["note"] = "Top candidates score almost the same; the best template cannot be told apart."
    return result
