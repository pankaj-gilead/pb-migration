import os
import json

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from src.utils.docx_parser import read_docx
from src.utils.pdf_parser import read_pdf


FAMILY_REPOSITORY_FILE = (
    "repository/family_repository.json"
)


def load_family_repository():

    with open(
        FAMILY_REPOSITORY_FILE,
        "r",
        encoding="utf-8"
    ) as f:

        return json.load(f)


def get_document_text(document_path):

    extension = os.path.splitext(
        document_path
    )[1].lower()

    if extension == ".docx":

        data = read_docx(
            document_path
        )

        return (
            " ".join(data["headings"])
            + " "
            + " ".join(data["paragraphs"])
        )

    elif extension == ".pdf":

        data = read_pdf(
            document_path
        )

        return data  # read_pdf returns the extracted text (str)

    raise ValueError(
        f"Unsupported file type: {extension}"
    )


def match_family(document_path):

    family_repository = (
        load_family_repository()
    )

    document_text = (
        get_document_text(
            document_path
        )
    )

    text_length = len(
        document_text.strip()
    )

    if text_length < 100:

        return {
            "status":
                "NO_TEXT_FOUND",
            "text_length":
                text_length
        }

    corpus = []
    families = []

    for family in family_repository:

        corpus.append(
            family["fingerprint"]
        )

        families.append(
            family
        )

    corpus.append(document_text)

    vectorizer = TfidfVectorizer(
        stop_words="english",
        lowercase=True,
        max_features=20000,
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

    results = []

    for family, score in zip(
        families,
        similarities
    ):

        results.append(
            {
                "family":
                    family["family"],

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

    results.sort(
        key=lambda x: x["confidence"],
        reverse=True
    )

    return {
        "status":
            "MATCH_FOUND",

        "text_length":
            text_length,

        "best_match":
            results[0],

        "all_matches":
            results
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
                result["best_match"]
            )

            print(
                "\nALL FAMILIES"
            )

            for item in result[
                "all_matches"
            ]:

                print(
                    f"{item['family']} : "
                    f"{item['confidence']}%"
                )
