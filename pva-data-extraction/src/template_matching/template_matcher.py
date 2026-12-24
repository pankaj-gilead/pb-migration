import os
import json

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from src.utils.docx_parser import read_docx
from src.utils.pdf_parser import read_pdf


REPOSITORY_FILE = "repository/template_repository.json"

MIN_CONFIDENCE = 35.0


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

    else:

        raise ValueError(
            f"Unsupported file type: {extension}"
        )


def match_template(document_path):

    repository = load_repository()

    document_text = get_document_text(
        document_path
    )

    text_length = len(document_text.strip())

    if text_length < 100:

        return {
            "status": "NO_TEXT_FOUND",
            "text_length": text_length,
            "matches": []
        }

    corpus = []
    template_lookup = []

    for template in repository:

        fingerprint = template.get(
            "fingerprint_text",
            ""
        )

        if not fingerprint:
            continue

        corpus.append(fingerprint)

        template_lookup.append(
            template
        )

    corpus.append(document_text)

    vectorizer = TfidfVectorizer(
        stop_words="english",
        lowercase=True,
        max_features=15000,
        ngram_range=(1, 2)
    )

    tfidf_matrix = vectorizer.fit_transform(
        corpus
    )

    document_vector = tfidf_matrix[-1]

    template_vectors = tfidf_matrix[:-1]

    similarities = cosine_similarity(
        document_vector,
        template_vectors
    )[0]

    ranked_matches = sorted(
        zip(template_lookup, similarities),
        key=lambda x: x[1],
        reverse=True
    )

    top_matches = []

    for template, score in ranked_matches[:5]:

        top_matches.append(
            {
                "template_type":
                    template["template_type"],

                "template_name":
                    template["template_name"],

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

    best_match = top_matches[0]

    if (
        best_match["confidence"]
        < MIN_CONFIDENCE
    ):
        return {
            "status": "NO_MATCH",
            "text_length": text_length,
            "best_confidence":
                best_match["confidence"],
            "matches":
                top_matches
        }

    return {
        "status": "MATCH_FOUND",
        "text_length": text_length,
        "best_match": best_match,
        "matches": top_matches
    }


if __name__ == "__main__":

    for i in range(1, 21):

        document_path = (
            f"documents/sample_agreement{i}.pdf"
        )

        print("\n" + "=" * 80)
        print(document_path)
        print("=" * 80)

        result = match_template(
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

        if result["status"] == "MATCH_FOUND":

            print("\nBEST MATCH")

            print(
                result["best_match"]
            )

        print("\nTOP MATCHES")

        for rank, match in enumerate(
            result["matches"],
            start=1
        ):

            print(
                f"{rank}. "
                f"{match['template_type']} | "
                f"{match['template_name']} | "
                f"{match['confidence']}%"
            )
