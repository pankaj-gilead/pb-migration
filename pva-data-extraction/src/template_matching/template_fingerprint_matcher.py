import json
import re

REPOSITORY_FILE = "repository/template_repository.json"


# =====================================================
# Load Repository
# =====================================================
PVA_TERMS = [

    "ICSR",

    "QPPV",

    "PSUR",

    "CCDS",

    "PRODUCT LABELING",

    "PRODUCT LABELLING",

    "RISK MANAGEMENT",

    "SIGNAL MANAGEMENT",

    "SAFETY INFORMATION",

    "SAFETY DATA EXCHANGE"
]

def load_repository():

    with open(
        REPOSITORY_FILE,
        "r",
        encoding="utf-8"
    ) as f:

        return json.load(f)


# =====================================================
# Normalize Text
# =====================================================

def normalize_text(text):

    text = text.upper()

    text = re.sub(
        r"\s+",
        " ",
        text
    )

    return text

def business_term_score(
        document_text
):

    text = document_text.upper()

    matches = []

    for term in PVA_TERMS:

        if term in text:

            matches.append(
                term
            )

    score = (
        len(matches)
        /
        len(PVA_TERMS)
    )

    return score, matches


from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


def fingerprint_text_score(
        document_text,
        template_text
):

    try:

        vectorizer = TfidfVectorizer(
            stop_words="english",
            max_features=10000
        )

        matrix = vectorizer.fit_transform(

            [
                document_text,
                template_text
            ]
        )

        score = cosine_similarity(

            matrix[0:1],
            matrix[1:2]

        )[0][0]

        return float(score)

    except Exception:

        return 0



# =====================================================
# Heading Score
# =====================================================

def heading_fingerprint_score(
        document_text,
        template
):

    document_text = normalize_text(
        document_text
    )

    headings = template.get(
        "headings",
        []
    )

    matches = []

    for heading in headings:

        heading = heading.strip()

        if len(heading) < 15:
            continue

        if normalize_text(
                heading
        ) in document_text:

            matches.append(
                heading
            )

    if not headings:
        return 0, []

    score = (
        len(matches)
        /
        len(headings)
    )

    return round(score, 4), matches


# =====================================================
# Keyword Score
# =====================================================

def keyword_fingerprint_score(
        document_text,
        template
):

    document_text = normalize_text(
        document_text
    )

    matches = []

    business_terms = []

    keywords = template.get(
        "keywords",
        []
    )

    for keyword in keywords:

        keyword = keyword.strip()

        if "<<" in keyword:
            continue

        if ">>" in keyword:
            continue

        if len(keyword) < 20:
            continue

        business_terms.append(
            keyword
        )

        if normalize_text(
                keyword
        ) in document_text:

            matches.append(
                keyword
            )

    if not business_terms:

        return 0, []

    score = (
        len(matches)
        /
        len(business_terms)
    )

    return (
        round(score, 4),
        matches
    )

# =====================================================
# Placeholder Score
# =====================================================

def placeholder_score(template):

    placeholders = template.get(
        "placeholders",
        []
    )

    if not placeholders:
        return 0

    valid_placeholders = 0

    for placeholder in placeholders:

        placeholder = placeholder.strip()

        if len(placeholder) > 10:

            valid_placeholders += 1

    return min(
        valid_placeholders / 50,
        1.0
    )
# =====================================================
# Structure Score
# =====================================================

def structure_score(template):

    paragraphs = template.get(
        "paragraph_count",
        0
    )

    tables = template.get(
        "table_count",
        0
    )

    score = 0

    if paragraphs > 30:
        score += 0.5

    if tables > 5:
        score += 0.5

    return score


# =====================================================
# Fingerprint Match
# =====================================================

def fingerprint_match(
        document_text,
        family,
        top_n=10,
        repository=None
):

    if repository is None:
        repository = load_repository()

    candidates = [

        template

        for template
        in repository

        if template.get(
            "template_type"
        ) == family
    ]

    results = []

    for template in candidates:

        heading_score, matched_headings = (
            heading_fingerprint_score(
                document_text,
                template
            )
        )

        keyword_score, matched_keywords = (
            keyword_fingerprint_score(
                document_text,
                template
            )
        )
        business_score, business_matches = (
            business_term_score(
                document_text
            )
        )
        text_score = (
            fingerprint_text_score(

                document_text,

                template.get(
                    "fingerprint_text",
                    ""
                )
            )
        )
        fingerprint_text = template.get(
            "fingerprint_text",
            ""
        )

        fingerprint_overlap = 0

        for term in matched_keywords:

            if term.upper() in fingerprint_text.upper():

                fingerprint_overlap += 1

        if matched_keywords:

            fingerprint_overlap = (

                fingerprint_overlap
                /
                len(
                    matched_keywords
                )
            )

        place_score = placeholder_score(
        
            template
        )

        struct_score = structure_score(
            template
        )

        final_score = (

            heading_score * 0.20 +

            business_score * 0.30 +

            text_score * 0.40 +

            struct_score * 0.10
        )

        results.append({

            "template":
                template[
                    "file_name"
                ],

            "text_score":
                round(
                    text_score,
                    4
                ),

            "family":
                family,
            "business_score":
                round(
                    business_score,
                    4
                ),

            "business_matches":
                business_matches,

            "heading_score":
                round(
                    heading_score,
                    4
                ),

            "keyword_score":
                round(
                    keyword_score,
                    4
                ),

            "placeholder_score":
                round(
                    place_score,
                    4
                ),

            "structure_score":
                round(
                    struct_score,
                    4
                ),

            "fingerprint_score":
                round(
                    final_score,
                    4
                ),

            "matched_headings":
                matched_headings[:10],

            "matched_keywords":
                matched_keywords[:10]
        })

    results.sort(

        key=lambda x:
        x["fingerprint_score"],

        reverse=True
    )

    return results[:top_n]


# =====================================================
# Report
# =====================================================

def print_results(results):

    print(
        "\nFINGERPRINT MATCH REPORT"
    )

    print(
        "=" * 80
    )

    for result in results:

        print(
            f"\nTemplate : "
            f"{result['template']}"
        )

        print(
            f"Fingerprint Score : "
            f"{result['fingerprint_score']}"
        )

        print(
            f"Heading Score : "
            f"{result['heading_score']}"
        )

        print(
            f"Keyword Score : "
            f"{result['keyword_score']}"
        )

        print(
            f"Placeholder Score : "
            f"{result['placeholder_score']}"
        )

        print(
            f"Structure Score : "
            f"{result['structure_score']}"
        )

        print(
            "\nMatched Headings"
        )

        for item in result[
            "matched_headings"
        ]:

            print(
                f" - {item}"
            )

        print(
            "\nMatched Keywords"
        )

        print(
            f"Business Score : "
            f"{result['business_score']}"
        )

        print(
            f"Text Score : "
            f"{result['text_score']}"
        )
        print(
            "\nBusiness Terms"
        )

        for term in result[
            "business_matches"
        ]:

            print(
                f" - {term}"
            )

        for item in result[
            "matched_keywords"
        ]:

            print(
                f" - {item}"
            )


# =====================================================
# Main
# =====================================================

if __name__ == "__main__":

    from src.utils.pdf_parser import (
        read_pdf
    )

    document = (
        "documents/"
        "1258_15July12_LF Asia Group-Thailand PVA v2.0.pdf"
    )

    text = read_pdf(
        document
    )

    results = fingerprint_match(

        document_text=text,

        family="PVA_AGREEMENT",

        top_n=5
    )

    print_results(
        results
    )