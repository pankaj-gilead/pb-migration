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

    "SDEA_AGREEMENT": {
        "SAFETY DATA EXCHANGE AGREEMENT": 12,
        "SDE AGREEMENT": 10,
        "SDEA": 5
    },

    "AGREEMENT_SUMMARY": {
        "AGREEMENT SUMMARY": 15,
        "SDEA SUMMARY": 15,
        "PVA SUMMARY": 15
    },

    "INTERNAL_MEMO": {
        "INTERNAL MEMO": 15,
        "MEMO TO FILE": 15,
        "NOTE TO FILE": 15
    },

    "LETTER_OF_INTENT": {
        "LETTER OF INTENT": 15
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

    # MPTL = Medicinal Products and Territories List (an appendix of distributor PVAs).
    "MPTL": {
        "MEDICINAL PRODUCTS AND TERRITORIES LIST": 20,
        "MEDICINAL PRODUCT AND TERRITORIES LIST": 20,
        "MEDICINAL PRODUCTS AND TERRITORY LIST": 20,
        "MPTL": 5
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

def detect_title_family(text, title_hint=None, file_name=None):
    """Classify by the actual document title, not later references.

    Order of evidence: DOCX title (first non-empty paragraph), e-mail header,
    business-curated file name, then the opening text of the document.
    """
    if title_hint:
        family, matches = _title_hint_family(title_hint)
        if family:
            return family, matches
    file_family, file_matches = detect_file_name_family(file_name) if file_name else (None, [])
    # A file name naming a supporting document (memo, contact list, MPTL, ...) outranks the e-mail
    # header cue: internal memos also start with From/To/Subject lines.
    if file_family and file_family not in EMAIL_HEADER_OUTRANKS:
        return file_family, file_matches
    opening = normalize_text(text[:600])
    if re.search(r"\bFROM:", opening) and re.search(r"\bSUBJECT:", opening):
        return "PVA_NOTIFICATION", ["E-MAIL HEADER"]
    if file_family:
        return file_family, file_matches
    return _header_family(text)


def _title_hint_family(title_hint):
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
        if has("PHARMACOVIGILANCE AGREEMENT"):
            return "PVA_AGREEMENT", [title_hint]
        if has("SAFETY DATA EXCHANGE AGREEMENT"):
            return "SDEA_AGREEMENT", [title_hint]
        if has("ALLOCATED COUNTRY RESPONSIBILITY"):
            return "ACRD", [title_hint]
        if has("MEDICINAL PRODUCT AND TERRITORIES LIST") or has("MEDICINAL PRODUCTS AND TERRITORIES LIST"):
            return "MPTL", [title_hint]
        if has("NEW PVA IMPLEMENTATION NOTIFICATION"):
            return "PVA_NOTIFICATION", [title_hint]
        if has("WORK ORDER"):
            return "WORK_ORDER", [title_hint]
    return None, []


def _header_family(text):
    # Existing PDF behavior, but use the earliest strong title cue.
    header = normalize_text(text[:2000])
    compact_header = re.sub(r"[^A-Z0-9]", "", header)

    def contains(phrase):
        normal = normalize_text(phrase)
        compact = re.sub(r"[^A-Z0-9]", "", normal)
        return normal in header or compact in compact_header

    # Internal memos often mention contact lists or ACRDs; their own header wins.
    if re.search(r"\b(?:INTERNAL MEMO(?:RANDUM)?|MEMO TO FILE|NOTE TO FILE)\b", header[:400]):
        return "INTERNAL_MEMO", ["INTERNAL MEMO"]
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
    if contains("MEDICINAL PRODUCT AND TERRITORIES LIST") or contains("MEDICINAL PRODUCTS AND TERRITORIES LIST"):
        return "MPTL", ["MEDICINAL PRODUCTS AND TERRITORIES LIST"]
    if contains("WORK ORDER"):
        return "WORK_ORDER", ["WORK ORDER"]
    if contains("CLINICAL TRIAL SAFETY REPORTING") or contains("SAFETY REPORTING PROCEDURE"):
        return "CTSRP_AGREEMENT", ["CLINICAL TRIAL SAFETY REPORTING"]
    if contains("PHARMACOVIGILANCE AGREEMENT"):
        return "PVA_AGREEMENT", ["PHARMACOVIGILANCE / SAFETY AGREEMENT"]
    if contains("SAFETY DATA EXCHANGE AGREEMENT"):
        return "SDEA_AGREEMENT", ["SAFETY DATA EXCHANGE AGREEMENT"]
    return None, []


# =====================================================
# Detect Family From the File Name
# =====================================================

# Ordered: the first matching rule wins. Supporting documents (contact lists, notifications,
# memos, summaries, MPTLs, ACRDs) are checked before agreements because their names usually
# also mention the agreement they belong to ("... PVA Contact List", "PVA notification email").
_PROTOCOL_IN_NAME = r"\bG[SX] ?[A-Z]{2} ?\d{3} ?\d{3,4}\b"
# File-name families an e-mail header outranks ("PVA v6.0 Harvester.msg" is an e-mail, not a PVA).
EMAIL_HEADER_OUTRANKS = {"CTSRP_AGREEMENT", "SDEA_AGREEMENT", "PVA_AGREEMENT", "PVA_NOTIFICATION"}
FILE_NAME_RULES = [
    ("PVA_NOTIFICATION", r"\bNOTIFICATION\b|\bNOTIFY\b|\bINFORM\b|\bE ?MAIL\b|\bMSG\b|\bFINAL AND EFFECTIVE\b"),
    ("CONTACT_LIST", r"\bCONTACTS? ?LIST\b(?! REMOVED)|\bCONTACT DETAILS\b"),
    ("INTERNAL_MEMO", r"\bMEMO\b|\bINTERNAL MEMO|\bMEMO TO FILE\b|\bNOTE TO FILE\b|\bFILE NOTE\b"
                      r"|\bMEMORANDUM\b(?! OF UNDERSTANDING)"),
    ("LETTER_OF_INTENT", r"\bLOI\b|\bLETTER OF INTENT\b"),
    ("CTSRP_CHECKLIST", r"\bCHECKLIST\b"),
    ("AGREEMENT_SUMMARY", r"\bSUMMARY\b"),
    ("MPTL", r"\bMPTL\b|\bMEDICINAL PRODUCTS? AND TERRITOR"),
    ("ACRD", r"\bACRD\b|\bALLOCATED COUNTRY"),
    ("WORK_ORDER", r"\bWORK ORDER\b"),
    ("CTSRP_AGREEMENT", r"\bCTSRP\b|\bSRP\b|\bSAFETY REPORTING PROCEDURE\b"),
    ("SDEA_AGREEMENT", r"\bSDEA\b|\bSDE AGREEMENT\b|\bSDEAGREEMENT|\bSAFETY DATA EXCHANGE\b"),
    ("PVA_AGREEMENT", r"\bPVA\b|\bPHARMACOVIGILANCE AGREEMENT\b"),
    # Memoranda of understanding are safety agreements: study MOUs (protocol in the name) are CTSRP-like.
    ("MOU", r"\bMOU\b|\bMEMORANDUM OF UNDERSTANDING\b"),
]


def normalize_file_name(file_name):
    """'1255_Pharmasset - BMS SDEA 06-21-2011 FINAL.pdf' -> 'PHARMASSET BMS SDEA 06 21 2011 FINAL'."""
    stem = re.sub(r"\.[A-Za-z0-9]{2,4}$", "", os.path.basename(str(file_name or "")))
    stem = re.sub(r"^\d+_", "", stem)
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9]+", " ", stem.upper())).strip()


def detect_file_name_family(file_name):
    """Classify by the (business-curated) file name. Returns (family, [matched rule]) or (None, [])."""
    name = normalize_file_name(file_name)
    if not name:
        return None, []
    for family, pattern in FILE_NAME_RULES:
        match = re.search(pattern, name)
        if not match:
            continue
        if family == "CONTACT_LIST":
            if re.search(r"\bCTSRP\b|\bSRP\b|\bWORK ORDER\b|" + _PROTOCOL_IN_NAME, name):
                return "CTSRP_CONTACT_LIST", ["FILE NAME: CONTACT LIST (CTSRP)"]
            if re.search(r"\bSDEA\b", name):
                return "SDEA_CONTACT_LIST", ["FILE NAME: CONTACT LIST (SDEA)"]
            return "PVA_CONTACT_LIST", ["FILE NAME: CONTACT LIST"]
        if family == "MOU":
            if re.search(_PROTOCOL_IN_NAME, name):
                return "CTSRP_AGREEMENT", ["FILE NAME: MOU (study)"]
            return "PVA_AGREEMENT", ["FILE NAME: MOU"]
        return family, [f"FILE NAME: {match.group(0).strip()}"]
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

    # DOCX titles must be read in document order. The old parser combines
    # headings from throughout the document before paragraphs, causing
    # references to ACRD/Contact List to override the actual title.
    title_hint = None
    if os.path.splitext(document_path)[1].lower() == ".docx":
        from docx import Document
        doc = Document(document_path)
        title_hint = next((p.text.strip() for p in doc.paragraphs if p.text.strip()), None)

    return classify_text(text, title_hint)


def classify_text(text, title_hint=None, file_name=None):
    """Classify already-extracted text (used for in-memory SharePoint content).

    `text` must be built the same way as get_document_text(); `title_hint`
    is the first non-empty DOCX paragraph, or None for other formats.
    `file_name` (optional) is used as title evidence; the register names
    documents by type ("... MPTL ...", "... notification email ...").
    """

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

    title_family, title_matches = detect_title_family(text, title_hint, file_name)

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
            "classification_method": "FILE_NAME" if title_matches and str(title_matches[0]).startswith("FILE NAME")
            else "TITLE"
        }

    best_family = max(
        all_scores,
        key=lambda family: all_scores[family]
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
