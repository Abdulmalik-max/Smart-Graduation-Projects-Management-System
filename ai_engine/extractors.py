import os
import docx
from pypdf import PdfReader


def extract_text_from_file(file_path: str) -> str:
    """
        - Extracts text from .docx or .pdf proposal attachments.
    """
    if not file_path or not os.path.exists(file_path):
        return ""

    ext = os.path.splitext(file_path)[1].lower()
    extracted = []

    try:
        if ext == ".docx":
            doc = docx.Document(file_path)
            for para in doc.paragraphs:
                if para.text.strip():
                    extracted.append(para.text.strip())
            for table in doc.tables:
                for row in table.rows:
                    row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                    if row_text:
                        extracted.append(row_text)

        elif ext == ".pdf":
            reader = PdfReader(file_path)
            for page in reader.pages:
                page_text = page.extract_text()
                if page_text:
                    extracted.append(page_text.strip())
    except Exception:
        return ""

    return "\n".join(extracted)