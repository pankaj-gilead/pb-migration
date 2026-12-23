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
    "SDEA_AGREEMENT": {
    "SAFETY DATA EXCHANGE AGREEMENT": 15,
    "SAFETY DATA EXCHANGE": 8,
    "SDEA": 5,
    "SAFETY MANAGEMENT": 4,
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

def detect_title_family(text, title_hint=None):
    """Classify by the actual document title, not later references.

    For DOCX, title_hint is the first non-empty paragraph. For PDFs, use
    the opening text and preserve the prior contact-list/CTSRP behavior.
    """
    if title_hint:
        title = normalize_text(title_hint)
        compact = re.sub(r"[^A-Z0-9]", "", title)

        def has(phrase):
            return re.sub(r"[^A-Z0-9]", "", phrase.upper()) in compact

        # A heading/title is stronger evidence than references in the body.
        if has("CONTACT LIST") or has("CONTACTS LIST"):
            if has("CLINICAL TRIAL SAFETY REPORTING") or has("CTSRP"):
                return "CTSRP_CONTACT_LIST", [title_hint]
            if has("SAFETY DATA EXCHANGE") or has("SDEA"):
                return "SDEA_CONTACT_LIST", [title_hint]
            if has("PHARMACOVIGILANCE") or has("PVA"):
                return "PVA_CONTACT_LIST", [title_hint]
        if has("CLINICAL TRIAL SAFETY REPORTING PROCEDURE") or has("SAFETY REPORTING PROCEDURE"):
            return "CTSRP_AGREEMENT", [title_hint]
        if has("SAFETY DATA EXCHANGE AGREEMENT"):
            return "SDEA_AGREEMENT", [title_hint]
        if has("PHARMACOVIGILANCE AGREEMENT"):
            return "PVA_AGREEMENT", [title_hint]
        if has("ALLOCATED COUNTRY RESPONSIBILITY"):
            return "ACRD", [title_hint]
        if has("MEDICINAL PRODUCT AND TERRITORIES LIST"):
            return "MPTL", [title_hint]
        if has("NEW PVA IMPLEMENTATION NOTIFICATION"):
            return "PVA_NOTIFICATION", [title_hint]
        if has("WORK ORDER"):
            return "WORK_ORDER", [title_hint]

    # Existing PDF behavior, but use the earliest strong title cue.
    header = normalize_text(text[:2000])
    compact_header = re.sub(r"[^A-Z0-9]", "", header)

    def contains(phrase):
        normal = normalize_text(phrase)
        compact = re.sub(r"[^A-Z0-9]", "", normal)
        return normal in header or compact in compact_header

    # Email correspondence must be classified before contact-list or agreement
    # references later in the body. This handles forwarded amendments and
    # notification emails that contain a contact-list reference.
    opening = normalize_text(text[:4000])
    if (
        re.search(r"\b(?:FROM|SENT|SUBJECT)\s*:", opening)
        or re.search(r"\bNOTIFICATION\s+EMAIL\b", opening)
    ):
        return "RELATED_CORRESPONDENCE", [
            "Email headers",
            "From/Sent/Subject",
        ]

    if re.match(
        r"^\s*(?:(?:FIRST|SECOND|THIRD|FOURTH)\s+)?AMENDMENT\b"
        r"(?:\s*(?:NO\.?|#)\s*\d+)?\s+TO\b",
        opening,
        re.IGNORECASE,
    ):
        return "AMENDMENT", ["Explicit amendment title"]

    # Contact lists are their own documents, even if they refer to an agreement.
    if contains("CONTACT LIST") or contains("CONTACTS LIST"):
        if contains("CLINICAL TRIAL SAFETY REPORTING") or contains("CTSRP"):
            return "CTSRP_CONTACT_LIST", ["CONTACT LIST", "CTSRP"]
        if contains("SAFETY DATA EXCHANGE AGREEMENT") or contains("SDEA"):
            return "SDEA_CONTACT_LIST", ["CONTACT LIST", "SDEA"]
        if contains("PHARMACOVIGILANCE AGREEMENT"):
            return "PVA_CONTACT_LIST", ["CONTACT LIST", "PVA"]
    if contains("CTSRP CHECKLIST"):
        return "CTSRP_CHECKLIST", ["CTSRP CHECKLIST"]
    if contains("NEW PVA IMPLEMENTATION"):
        return "PVA_NOTIFICATION", ["NEW PVA IMPLEMENTATION"]
    if contains("ALLOCATED COUNTRY RESPONSIBILITY"):
        return "ACRD", ["ALLOCATED COUNTRY RESPONSIBILITY"]
    if contains("MEDICINAL PRODUCT AND TERRITORIES LIST"):
        return "MPTL", ["MEDICINAL PRODUCT AND TERRITORIES LIST"]
    if contains("WORK ORDER"):
        return "WORK_ORDER", ["WORK ORDER"]
    if contains("CLINICAL TRIAL SAFETY REPORTING") or contains("SAFETY REPORTING PROCEDURE"):
        return "CTSRP_AGREEMENT", ["CLINICAL TRIAL SAFETY REPORTING"]
    if contains("SAFETY DATA EXCHANGE AGREEMENT"):
        return "SDEA_AGREEMENT", ["SAFETY DATA EXCHANGE AGREEMENT"]

    if contains("PHARMACOVIGILANCE AGREEMENT"):
        return "PVA_AGREEMENT", ["PHARMACOVIGILANCE AGREEMENT"]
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

def classify_document(document_path, text=None, content=None):
    """`content` (DOCX/PDF bytes) lets in-memory documents use the same rules;
    `document_path` then only supplies the file extension."""

    if text is None:
        text = get_document_text(document_path)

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

    # DOCX titles must be read in document order. The old parser combines
    # headings from throughout the document before paragraphs, causing
    # references to ACRD/Contact List to override the actual title.
    title_hint = None
    if os.path.splitext(document_path)[1].lower() == ".docx":
        import io
        from docx import Document
        doc = Document(document_path if content is None else io.BytesIO(content))
        title_hint = next((p.text.strip() for p in doc.paragraphs if p.text.strip()), None)

    title_family, title_matches = detect_title_family(text, title_hint)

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