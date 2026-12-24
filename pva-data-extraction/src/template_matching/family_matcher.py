import json
import os

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from src.utils.docx_parser import read_docx
from src.utils.pdf_parser import read_pdf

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

    if extension == ".docx":

        data = read_docx(document_path)

        return (
            " ".join(data["headings"])
            + " "
            + " ".join(data["paragraphs"])
        )

    elif extension == ".pdf":

        data = read_pdf(document_path)

        return data  # read_pdf returns the extracted text (str)

    raise ValueError(
        f"Unsupported file type: {extension}"
    )


def build_family_repository(repository):

    families = {}

    for template in repository:

        family = template.get(
            "template_type",
            "UNKNOWN"
        )

        fingerprint = template.get(
            "fingerprint_text",
            ""
        )

        if family not in families:

            families[family] = []

        families[family].append(
            fingerprint
        )

    family_repository = {}

    for family, texts in families.items():

        family_text = "\n".join(texts)

        family_repository[
            family
        ] = family_text

    return family_repository


def match_family(document_path):

    repository = load_repository()

    family_repository = (
        build_family_repository(
            repository
        )
    )

    document_text = get_document_text(
        document_path
    )

    text_length = len(
        document_text.strip()
    )

    if text_length < 100:

        return {
            "status": "NO_TEXT_FOUND",
            "text_length": text_length
        }

    family_names = list(
        family_repository.keys()
    )

    corpus = []

    for family in family_names:

        corpus.append(
            family_repository[
                family
            ]
        )

    corpus.append(document_text)

    vectorizer = TfidfVectorizer(
        stop_words="english",
        lowercase=True,
        max_features=15000,
        ngram_range=(1, 2)
    )

    tfidf_matrix = (
        vectorizer.fit_transform(
            corpus
        )
    )

    document_vector = (
        tfidf_matrix[-1]
    )

    family_vectors = (
        tfidf_matrix[:-1]
    )

    similarities = (
        cosine_similarity(
            document_vector,
            family_vectors
        )[0]
    )

    family_scores = []

    for family, score in zip(
        family_names,
        similarities
    ):

        family_scores.append(
            {
                "family": family,
                "similarity":
                    round(
                        float(score),
                        4
                    ),
                "confidence":
                    round(
                        float(score) * 100,
                        2
                    )
            }
        )

    family_scores.sort(
        key=lambda x: x["confidence"],
        reverse=True
    )

    return {
        "status": "MATCH_FOUND",
        "text_length": text_length,
        "best_family":
            family_scores[0],
        "family_scores":
            family_scores
    }


if __name__ == "__main__":

    for i in range(1, 21):

        document_path = (
            f"documents/sample_agreement{i}.pdf"
        )

        if not os.path.exists(
            document_path
        ):
            continue

        print("\n" + "=" * 80)
        print(document_path)
        print("=" * 80)

        result = match_family(
            document_path
        )

        print(
            f"Status: "
            f"{result['status']}"
        )

        print(
            f"Text Length: "
            f"{result['text_length']}"
        )

        if (
            result["status"]
            == "MATCH_FOUND"
        ):

            print(
                "\nBEST FAMILY"
            )

            print(
                result[
                    "best_family"
                ]
            )

            print(
                "\nTOP FAMILIES"
            )

            for item in result[
                "family_scores"
            ]:

                print(
                    f"{item['family']} : "
                    f"{item['confidence']}%"
                )
