import json
import os

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from src.utils.pdf_parser import read_pdf
from src.utils.docx_parser import read_docx

from src.template_matching.rule_based_family_matcher import (
    classify_document
)

REPOSITORY_FILE = "repository/template_repository.json"

STOP_HEADINGS = {

    "PREPARATION",

    "LITERATURE",

    "DOCUMENTATION",

    "DEFINITIONS",

    "APPENDIX",

    "BACKGROUND",

    "REFERENCES"
}


# =====================================================
# Load Document
# =====================================================

def load_document_text(document_path):

    ext = os.path.splitext(
        document_path
    )[1].lower()

    if ext == ".pdf":

        text = read_pdf(
            document_path
        )

        return {

            "headings": [],

            "text": text,

            "combined_text": text
        }

    elif ext == ".docx":

        data = read_docx(
            document_path
        )

        paragraphs = data.get(
            "paragraphs",
            []
        )

        headings = data.get(
            "headings",
            []
        )

        text = " ".join(
            paragraphs
        )

        return {

            "headings":
                headings,

            "text":
                text,

            "combined_text":
                " ".join(headings)
                + " "
                + text
        }

    raise ValueError(
        f"Unsupported file type: {ext}"
    )


# =====================================================
# Repository
# =====================================================

def load_repository():

    with open(
        REPOSITORY_FILE,
        "r",
        encoding="utf-8"
    ) as f:

        return json.load(f)


# =====================================================
# TF-IDF
# =====================================================

def text_similarity(
        document_text,
        template_text
):

    try:

        corpus = [
            document_text,
            template_text
        ]

        vectorizer = TfidfVectorizer(
            stop_words="english",
            max_features=5000
        )

        matrix = vectorizer.fit_transform(
            corpus
        )

        score = cosine_similarity(
            matrix[0:1],
            matrix[1:2]
        )[0][0]

        return float(score)

    except Exception:

        return 0


# =====================================================
# Section Matching
# =====================================================

def section_similarity(
        document_text,
        template_headings
):

    document_text = document_text.upper()

    matches = []

    for heading in template_headings:

        heading = heading.strip()

        if len(heading) < 15:
            continue

        if heading.upper() in STOP_HEADINGS:
            continue

        if heading.upper() in document_text:

            matches.append(
                heading
            )

    if not template_headings:

        return 0, []

    score = (
        len(matches)
        /
        len(template_headings)
    )

    return score, matches


# =====================================================
# Family Evidence Matching
# =====================================================

def family_term_similarity(
        matched_terms,
        document_text
):

    document_text = document_text.upper()

    matches = 0

    for term in matched_terms:

        if term.upper() in document_text:

            matches += 1

    if not matched_terms:

        return 0

    return (
        matches
        /
        len(matched_terms)
    )


# =====================================================
# Main Matcher
# =====================================================

def identify_template(document_path):

    repository = load_repository()

    print(
        "\nRepository Template Types"
    )

    types = sorted(
        set(
            item["template_type"]
            for item in repository
        )
    )

    for t in types:

        print("-", t)

    print(
        "\nRepository Families"
    )

    for t in types:

        print("-", t)

    document = load_document_text(
        document_path
    )

    classification = classify_document(
        document_path
    )

    print(
        "\nClassification Result"
    )

    print(
        classification
    )

    family = classification[
        "family"
    ]

    print(
        f"\nDetected Family : {family}"
    )

    print(
        f"Family Score : "
        f"{classification['score']}"
    )

    print(
        f"Repository Family : "
        f"{family}"
    )

    family_templates = []

    for template in repository:

        if template.get(
            "template_type"
        ) == family:

            family_templates.append(
                template
            )

    if not family_templates:

        print(
            f"\nNo templates found "
            f"for family: {family}"
        )

        return {
            "confidence": 0,
            "matches": []
        }

    results = []

    for template in family_templates:

        section_score, matched_sections = (

            section_similarity(

                document[
                    "combined_text"
                ],

                template.get(
                    "headings",
                    []
                )
            )
        )

        family_term_score = (

            family_term_similarity(

                classification[
                    "matched_terms"
                ],

                document[
                    "combined_text"
                ]
            )
        )

        text_score = (
            text_similarity(

                document[
                    "combined_text"
                ],

                template.get(
                    "fingerprint_text",
                    ""
                )
            )
        )

        # PDF headings unavailable
        heading_score = section_score

        keyword_score = 0

        final_score = (

            family_term_score * 0.40 +

            section_score * 0.40 +

            text_score * 0.20
        )

        results.append({

            "template":

                template[
                    "file_name"
                ],

            "family":

                family,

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

            "section_score":

                round(
                    section_score,
                    4
                ),

            "text_score":

                round(
                    text_score,
                    4
                ),

            "family_term_score":

                round(
                    family_term_score,
                    4
                ),

            "final_score":

                round(
                    final_score,
                    4
                ),

            "matched_sections":

                matched_sections[:10],

            "matched_terms":

                classification[
                    "matched_terms"
                ]
        })

    results.sort(

        key=lambda x:
        x["final_score"],

        reverse=True
    )

    if len(results) >= 2:

        top_score = (
            results[0][
                "final_score"
            ]
        )

        second_score = (
            results[1][
                "final_score"
            ]
        )

        confidence = round(

            top_score
            /
            max(
                top_score
                +
                second_score,
                0.0001
            ),

            2
        )

    else:

        confidence = 1.0

    return {

        "confidence":
            confidence,

        "matches":
            results
    }


# =====================================================
# Main
# =====================================================

if __name__ == "__main__":

    document = (
        "documents/1258_15July12_LF Asia Group-Thailand PVA v2.0.pdf"
    )

    result = identify_template(
        document
    )

    matches = result[
        "matches"
    ]

    print(
        f"\nTemplate Confidence : "
        f"{result['confidence']}"
    )

    print(
        "\nTOP MATCHES"
    )

    print("=" * 80)

    for match in matches[:5]:

        print(
            f"\nTemplate : "
            f"{match['template']}"
        )

        print(
            f"Family : "
            f"{match['family']}"
        )

        print(
            f"Heading Score : "
            f"{match['heading_score']}"
        )

        print(
            f"Keyword Score : "
            f"{match['keyword_score']}"
        )

        print(
            f"Section Score : "
            f"{match['section_score']}"
        )

        print(
            f"Text Score : "
            f"{match['text_score']}"
        )

        print(
            f"Family Term Score : "
            f"{match['family_term_score']}"
        )

        print(
            f"Final Score : "
            f"{match['final_score']}"
        )

        print(
            "\nFamily Evidence:"
        )

        for term in match[
            "matched_terms"
        ]:

            print(
                f" - {term}"
            )

        print(
            "\nMatched Sections:"
        )

        for section in match[
            "matched_sections"
        ]:

            print(
                f" - {section}"
            )
