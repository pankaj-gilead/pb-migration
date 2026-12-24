import json
import re

SIGNATURE_FILE = (
    "repository/template_signatures.json"
)


def load_signatures():

    with open(
        SIGNATURE_FILE,
        "r",
        encoding="utf-8"
    ) as f:

        return json.load(f)


def normalize(text):

    text = text.upper()

    text = re.sub(
        r"\s+",
        " ",
        text
    )

    return text


def score_signature(
        document_text,
        signature
):

    document_text = normalize(
        document_text
    )

    score = 0

    matched_sections = []

    matched_terms = []

    # ---------------------
    # Signature Sections
    # ---------------------

    for section in signature[
        "signature_sections"
    ]:

        if normalize(
            section
        ) in document_text:

            score += 10

            matched_sections.append(
                section
            )

    # ---------------------
    # Signature Terms
    # ---------------------

    for term in signature[
        "signature_terms"
    ]:

        if normalize(
            term
        ) in document_text:

            score += 5

            matched_terms.append(
                term
            )

    # ---------------------
    # Mandatory Sections
    # ---------------------

    for section in signature[
        "mandatory_sections"
    ]:

        if normalize(
            section
        ) in document_text:

            score += 20

    return {

        "template":

            signature[
                "template_name"
            ],

        "template_type":

            signature[
                "template_type"
            ],

        "score":
            score,

        "matched_sections":

            matched_sections,

        "matched_terms":

            matched_terms
    }


def find_best_template(
        document_text,
        family
):

    signatures = (
        load_signatures()
    )

    candidates = [

        s

        for s in signatures

        if s[
            "template_type"
        ] == family
    ]

    results = []

    for signature in candidates:

        result = (
            score_signature(
                document_text,
                signature
            )
        )

        results.append(
            result
        )

    results.sort(

        key=lambda x:
        x["score"],

        reverse=True
    )

    return results


if __name__ == "__main__":

    from src.utils.pdf_parser import (
        read_pdf
    )

    document = (
        "documents/"
        "1251_CTSRP GX-US-174-0196 v1 0.pdf"
    )

    text = read_pdf(
        document
    )

    from src.template_matching.rule_based_family_matcher import (
        classify_document
    )

    classification = classify_document(
        document
    )

    family = classification["family"]
    print(
        f"\nDetected Family: {family}"
    )

    matches = find_best_template(
        text,
        family
    )

    print(
        "\nTEMPLATE MATCHES"
    )

    print("=" * 80)

    for match in matches[:5]:

        print(
            match["template"]
        )

        print(
            "Score:",
            match["score"]
        )

        print(
            "Sections:",
            len(
                match[
                    "matched_sections"
                ]
            )
        )

        print(
            "Terms:",
            len(
                match[
                    "matched_terms"
                ]
            )
        )

        print()
