from src.utils.pdf_parser import read_pdf

pdf_file = "documents/sample_agreement12.pdf"

data = read_pdf(pdf_file)

print(data["text"][:5000])
