import json
import os

from src.utils.pdf_parser import read_pdf
from src.utils.docx_parser import read_docx

REPOSITORY_FILE = "repository/template_repository.json"


def load_repository():

    with open(
        REPOSITORY_FILE,
        "r",
        encoding="utf-8"
    ) as f:

        return json.load(f)


def get_document_text(document_path):

    extension = os.path.splitext(
        document_path
    )[1].lower()

    if extension == ".pdf":

        data = read_pdf(document_path)
        return data  # read_pdf returns the extracted text (str)

    elif extension == ".docx":

        data = read_docx(document_path)

        return (
            " ".join(data["headings"])
            + " "
            + " ".join(data["paragraphs"])
        )

    raise ValueError(
        f"Unsupported type: {extension}"
    )


def find_matches(
    document_text,
    phrases
):

    matches = []

    doc_text = document_text.upper()

    for phrase in phrases:

        phrase = phrase.strip()

        if not phrase:
            continue

        if phrase.upper() in doc_text:

            matches.append(
                phrase
            )

    return matches


def explain_match(
    document_path,
    template_name
):

    repository = load_repository()

    document_text = get_document_text(
        document_path
    )

    template = None

    for record in repository:

        if (
            record["template_name"]
            == template_name
        ):
            template = record
            break

    if template is None:

        print(
            "Template not found"
        )

        return

    heading_matches = find_matches(
        document_text,
        template.get(
            "headings",
            []
        )
    )

    placeholder_matches = find_matches(
        document_text,
        template.get(
            "placeholders",
            []
        )
    )

    keyword_matches = find_matches(
        document_text,
        template.get(
            "keywords",
            []
        )
    )

    print("\n" + "=" * 80)

    print(
        f"TEMPLATE: "
        f"{template['template_name']}"
    )

    print(
        f"TYPE: "
        f"{template['template_type']}"
    )

    print("=" * 80)

    print(
        f"\nHeading Matches "
        f"({len(heading_matches)})"
    )

    for item in heading_matches[:20]:
        print("  ✓", item)

    print(
        f"\nPlaceholder Matches "
        f"({len(placeholder_matches)})"
    )

    for item in placeholder_matches[:20]:
        print("  ✓", item)

    print(
        f"\nKeyword Matches "
        f"({len(keyword_matches)})"
    )

    for item in keyword_matches[:30]:
        print("  ✓", item)


if __name__ == "__main__":

    explain_match(
        "documents/sample_agreement12.pdf",
        "FINAL Non-Distributor PVA Model Document v20.0 effective 07 June 2023"
    )
