import os
import re

from src.utils.pdf_parser import read_pdf
from src.utils.docx_parser import read_docx


# =====================================================
# Family Rules
# =====================================================

FAMILY_RULES = {

    "PVA_AGREEMENT": {
        "PHARMACOVIGILANCE AGREEMENT": 10,
        "SAFETY DATA EXCHANGE": 5,
        "SAFETY INFORMATION": 3,
        "ICSR": 3,
        "PRODUCT LABELING": 4,
        "PRODUCT LABELLING": 4,
        "SIGNAL MANAGEMENT": 4,
        "RISK MANAGEMENT": 4,
        "QPPV": 3,
        "PSUR": 3,
        "PBRER": 3,
        "CCDS": 3
    },

    "PVA_NOTIFICATION": {
        "NOTIFICATION LETTER": 10,
        "PVA NOTIFICATION": 10,
        "NEW PVA IMPLEMENTATION": 15
    },

    "PVA_CONTACT_LIST": {
        "CONTACT LIST": 5,
        "SAFETY CONTACT": 5,
        "PHARMACOVIGILANCE CONTACT": 10
    },

    "SDEA_CONTACT_LIST": {
        "CONTACT LIST": 5,
        "SAFETY DATA EXCHANGE AGREEMENT": 10,
        "SDEA CONTACT LIST": 15
    },

    "CTSRP_AGREEMENT": {
        "CLINICAL TRIAL SAFETY REPORTING": 10,
        "SERIOUS ADVERSE EVENT": 5,
        "SAE": 3,
        "SAR": 3,
        "SUSAR": 3,
        "INVESTIGATOR": 2,
        "CLINICAL STUDY": 3
    },

    "CTSRP_CHECKLIST": {
        "CHECKLIST": 10,
        "CTSRP CHECKLIST": 15
    },

    "CTSRP_CONTACT_LIST": {
        "CTSRP CONTACT": 15,
        "CONTACT DIRECTORY": 10
    },

    "ACRD": {
        "ALLOCATED COUNTRY RESPONSIBILITY": 15,
        "ALLOCATED COUNTRIES": 5,
        "DSUR": 5
    },

    "WORK_ORDER": {
        "WORK ORDER": 20,
        "STATEMENT OF WORK": 15,
        "SOW": 5
    },

    "MPTL": {
        "MASTER PRODUCT TRANSFER LETTER": 20,
        "MATERIAL PRODUCT TRANSFER LETTER": 20,
        "MASTER PRODUCT TRANSFER": 15,
        "MPTL": 3
    }
}


# =====================================================
# Document Text Loader
# =====================================================

def get_document_text(document_path):

    extension = os.path.splitext(
        document_path
    )[1].lower()

    if extension == ".pdf":
        data = read_pdf(document_path)

    elif extension == ".docx":
        data = read_docx(document_path)

    else:
        raise ValueError(
            f"Unsupported file type: {extension}"
        )

    if isinstance(data, str):
        return data

    if isinstance(data, dict):

        parts = []

        for key in ["headings", "paragraphs"]:

            values = data.get(key, [])

            if isinstance(values, list):
                parts.extend(
                    str(value)
                    for value in values
                )

            elif isinstance(values, str):
                parts.append(values)

        return " ".join(parts)

    raise TypeError(
        "Parser returned an unsupported data structure"
    )


# =====================================================
# Normalize Text
# =====================================================

def normalize_text(text):

    text = str(text).upper()

    text = re.sub(
        r"\s+",
        " ",
        text
    )

    return text.strip()


# =====================================================
# Detect Family From Document Title
# =====================================================

def detect_title_family(text):

    # Examine the beginning of the document.
    # This prevents later references to other agreements
    # from overriding the document's actual title.

    header = normalize_text(text[:2000])

    compact_header = re.sub(
        r"[^A-Z0-9]",
        "",
        header
    )

    def contains(phrase):

        normal = normalize_text(phrase)

        compact = re.sub(
            r"[^A-Z0-9]",
            "",
            normal
        )

        return (
            normal in header
            or compact in compact_header
        )

    contact_list = (
        contains("CONTACT LIST")
        or contains("CONTACTS LIST")
    )

    ctsrp = (
        contains("CLINICAL TRIAL SAFETY REPORTING")
        or contains("SAFETY REPORTING PROCEDURE")
        or contains("CTSRP")
    )

    sdea = (
        contains("SAFETY DATA EXCHANGE AGREEMENT")
        or contains("SDEA")
    )

    pva = contains(
        "PHARMACOVIGILANCE AGREEMENT"
    )

    # Contact lists take priority over the agreement
    # they reference.

    if contact_list and ctsrp:
        return (
            "CTSRP_CONTACT_LIST",
            ["CONTACT LIST", "CTSRP"]
        )

    if contact_list and sdea:
        return (
            "SDEA_CONTACT_LIST",
            [
                "CONTACT LIST",
                "SAFETY DATA EXCHANGE AGREEMENT"
            ]
        )

    if contact_list and pva:
        return (
            "PVA_CONTACT_LIST",
            [
                "CONTACT LIST",
                "PHARMACOVIGILANCE AGREEMENT"
            ]
        )

    if contains("CTSRP CHECKLIST"):
        return (
            "CTSRP_CHECKLIST",
            ["CTSRP CHECKLIST"]
        )

    if contains("NEW PVA IMPLEMENTATION"):
        return (
            "PVA_NOTIFICATION",
            ["NEW PVA IMPLEMENTATION"]
        )

    if contains("ALLOCATED COUNTRY RESPONSIBILITY"):
        return (
            "ACRD",
            ["ALLOCATED COUNTRY RESPONSIBILITY"]
        )

    if contains("MEDICINAL PRODUCT AND TERRITORIES LIST"):
        return (
            "MPTL",
            ["MEDICINAL PRODUCT AND TERRITORIES LIST"]
        )

    if contains("WORK ORDER"):
        return (
            "WORK_ORDER",
            ["WORK ORDER"]
        )

    if ctsrp:
        return (
            "CTSRP_AGREEMENT",
            ["CLINICAL TRIAL SAFETY REPORTING"]
        )

    if pva or sdea:
        return (
            "PVA_AGREEMENT",
            ["PHARMACOVIGILANCE / SAFETY AGREEMENT"]
        )

    return None, []


# =====================================================
# Weighted Rule Scoring
# =====================================================

def calculate_rule_scores(text):

    text = normalize_text(text)

    all_scores = {}
    all_matches = {}

    for family, rules in FAMILY_RULES.items():

        score = 0
        matches = []

        for phrase, weight in rules.items():

            # Match the phrase as a complete expression.
            pattern = (
                r"(?<![A-Z0-9])"
                + re.escape(phrase)
                + r"(?![A-Z0-9])"
            )

            if re.search(pattern, text):

                score += weight
                matches.append(phrase)

        all_scores[family] = score
        all_matches[family] = matches

    return all_scores, all_matches


# =====================================================
# Main Classifier
# =====================================================

def classify_document(document_path):

    text = get_document_text(
        document_path
    )

    normalized_text = normalize_text(text)

    all_scores, all_matches = (
        calculate_rule_scores(normalized_text)
    )

    # Do not classify documents without usable text.
    if not normalized_text:

        return {
            "status": "NO_TEXT",
            "text_length": 0,
            "family": None,
            "score": 0,
            "matched_terms": [],
            "all_scores": all_scores,
            "classification_method": "NONE"
        }

    title_family, title_matches = (
        detect_title_family(text)
    )

    if title_family:

        return {
            "status": "MATCH_FOUND",
            "text_length": len(text),
            "family": title_family,
            "score": all_scores.get(
                title_family,
                0
            ),
            "matched_terms": title_matches,
            "all_scores": all_scores,
            "classification_method": "TITLE"
        }

    best_family = max(
        all_scores,
        key=all_scores.get
    )

    best_score = all_scores[best_family]

    # Avoid returning a family when no rules matched.
    if best_score == 0:

        return {
            "status": "NO_MATCH",
            "text_length": len(text),
            "family": None,
            "score": 0,
            "matched_terms": [],
            "all_scores": all_scores,
            "classification_method": "NONE"
        }

    return {
        "status": "MATCH_FOUND",
        "text_length": len(text),
        "family": best_family,
        "score": best_score,
        "matched_terms": all_matches[best_family],
        "all_scores": all_scores,
        "classification_method": "WEIGHTED_RULES"
    }


# =====================================================
# Explain Classification
# =====================================================

def explain_document(document_path):

    result = classify_document(
        document_path
    )

    print("\nCLASSIFICATION REPORT")
    print("=" * 60)

    print(
        f"Status : {result['status']}"
    )

    print(
        f"Family : {result['family']}"
    )

    print(
        f"Method : {result['classification_method']}"
    )

    print(
        f"Score : {result['score']}"
    )

    print("\nMatched Terms:")

    for term in result["matched_terms"]:
        print(f" - {term}")

    print("\nAll Scores:")

    for family, score in sorted(
        result["all_scores"].items(),
        key=lambda item: item[1],
        reverse=True
    ):
        print(f"{family}: {score}")


# =====================================================
# Main
# =====================================================

if __name__ == "__main__":

    document = (
        "documents/"
        "1252_Contact list 174-0196 25May2012.pdf"
    )

    explain_document(document)