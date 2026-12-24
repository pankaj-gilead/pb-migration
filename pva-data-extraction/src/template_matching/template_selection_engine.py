import os

from src.template_matching.rule_based_family_matcher import (
    classify_document
)

from src.template_matching.template_fingerprint_matcher import (
    fingerprint_match
)

from src.utils.pdf_parser import read_pdf
from src.utils.docx_parser import read_docx


def get_document_text(document_path):

    extension = os.path.splitext(
        document_path
    )[1].lower()

    if extension == ".pdf":
        return read_pdf(
            document_path
        )

    if extension == ".docx":

        data = read_docx(
            document_path
        )

        return " ".join(
            data.get(
                "paragraphs",
                []
            )
        )

    raise ValueError(
        f"Unsupported file type: {extension}"
    )



def identify_best_template(
        document_path
):

    classification = (
        classify_document(
            document_path
        )
    )

    family = classification[
        "family"
    ]

    document_text = (
        get_document_text(
            document_path
        )
    )

    candidates = (
        fingerprint_match(
            document_text,
            family,
            top_n=3
        )
    )

    best_match = (
        candidates[0]
        if candidates
        else None
    )

    return {

        "family":
            family,

        "family_score":
            classification[
                "score"
            ],

        "best_template":
            best_match,

        "top_candidates":
            candidates
    }


if __name__ == "__main__":

    document = (
        "documents/"
        "sample_agreement10.pdf"
    )

    result = (
        identify_best_template(
            document
        )
    )

    print(
        "\nBEST TEMPLATE MATCH"
    )

    print("=" * 80)

    print(
        f"Family : "
        f"{result['family']}"
    )

    print(
        f"Family Score : "
        f"{result['family_score']}"
    )

    best = result["best_template"] or {}

    print(
        f"Template : "
        f"{best.get('template')}"
    )

    print(
        f"Fingerprint Score : "
        f"{best.get('fingerprint_score')}"
    )
