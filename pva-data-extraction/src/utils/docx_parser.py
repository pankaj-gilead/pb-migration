from docx import Document


def read_docx(doc_path):
    doc = Document(doc_path)

    paragraphs = []
    headings = []
    tables = []

    for para in doc.paragraphs:

        text = para.text.strip()

        if not text:
            continue

        paragraphs.append(text)

        # Capture headings
        if para.style is not None and (para.style.name or "").startswith("Heading"):
            headings.append(text)

    # Capture tables
    for table in doc.tables:

        table_data = []

        for row in table.rows:
            row_data = [cell.text.strip() for cell in row.cells]
            table_data.append(row_data)

        tables.append(table_data)

    return {
        "paragraphs": paragraphs,
        "headings": headings,
        "tables": tables
    }
