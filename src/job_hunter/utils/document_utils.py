"""The text of a document the user hands over: a PDF or a plain text file."""
from io import BytesIO

from pypdf import PdfReader
from pypdf.errors import PyPdfError

DOCUMENTS_MAX_CHARS = 100_000  # all documents together: resumes and letters are far below it, and it bounds the prompt


class UnreadableDocument(ValueError):
    pass


def extract_text(name: str, content: bytes) -> str:
    if content.startswith(b"%PDF-"):
        try:
            text = "\n".join(page.extract_text() for page in PdfReader(BytesIO(content)).pages)
        except PyPdfError as err:
            raise UnreadableDocument(f"{name}: the PDF could not be read ({err})") from err
    else:
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError as err:
            raise UnreadableDocument(f"{name}: not a PDF or a text file") from err
    if not text.strip():
        raise UnreadableDocument(f"{name}: no text in it (a scanned PDF has only pictures)")
    return text.strip()


def combine_documents(documents: list[tuple[str, bytes]]) -> str:
    """Every (name, content) as one text, each part headed by its file name."""
    parts, chars = [], 0
    for name, content in documents:
        text = extract_text(name, content)
        chars += len(text)
        if chars > DOCUMENTS_MAX_CHARS:
            raise UnreadableDocument(f"{name}: too long, the documents together may have {DOCUMENTS_MAX_CHARS} characters")
        parts.append(f"### {name}\n\n{text}")
    return "\n\n".join(parts)
