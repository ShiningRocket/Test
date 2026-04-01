"""
Document ingestion service.

Returns a structured document dict:
  {
    "path": str,
    "pages": [
      {
        "page_num": int,        # 1-indexed
        "text": str,            # extracted plain text
        "tables": [             # list of tables; each table is list of rows; each row is list of cell strings
          [["cell", ...], ...]
        ]
      },
      ...
    ]
  }

PDF extraction uses pdfplumber (text + tables). Falls back to pypdf text-only
if pdfplumber is unavailable or the page yields no text.
DOCX extraction flattens paragraphs and table cells into text pages.
"""

from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger(__name__)


def _load_pdf(file_path: Path) -> dict:
    pages: list[dict] = []
    try:
        import pdfplumber

        with pdfplumber.open(str(file_path)) as pdf:
            for i, page in enumerate(pdf.pages, start=1):
                text = page.extract_text() or ""
                raw_tables = page.extract_tables() or []
                # Normalize table cells: convert None → "" and cast to str
                clean_tables: list[list[list[str]]] = []
                for table in raw_tables:
                    clean_rows = [
                        [str(cell).strip() if cell is not None else "" for cell in row]
                        for row in table
                    ]
                    if any(any(c for c in row) for row in clean_rows):
                        clean_tables.append(clean_rows)

                pages.append({"page_num": i, "text": text, "tables": clean_tables})

    except Exception as exc:
        logger.warning("pdfplumber failed (%s); falling back to pypdf text-only.", exc)
        from pypdf import PdfReader

        reader = PdfReader(str(file_path))
        for i, page in enumerate(reader.pages, start=1):
            pages.append(
                {"page_num": i, "text": page.extract_text() or "", "tables": []}
            )

    return {"path": str(file_path), "pages": pages}


def _load_text_file(file_path: Path) -> dict:
    content = file_path.read_text(encoding="utf-8", errors="ignore").strip()
    # Treat the whole file as one page; no tables.
    return {
        "path": str(file_path),
        "pages": [{"page_num": 1, "text": content, "tables": []}],
    }


def _load_docx(file_path: Path) -> dict:
    from docx import Document as DocxDocument

    doc = DocxDocument(str(file_path))
    text_parts: list[str] = []

    for p in doc.paragraphs:
        if p.text and p.text.strip():
            text_parts.append(p.text.strip())

    tables: list[list[list[str]]] = []
    for table in doc.tables:
        rows = [
            [cell.text.strip() for cell in row.cells]
            for row in table.rows
        ]
        if rows:
            text_parts.append(" | ".join(" | ".join(row) for row in rows))
            tables.append(rows)

    return {
        "path": str(file_path),
        "pages": [{"page_num": 1, "text": "\n".join(text_parts), "tables": tables}],
    }


def load_document(file_path: Path) -> dict:
    """
    Load a document from disk and return a structured page dict.
    Supports: .pdf, .txt, .md, .docx
    """
    suffix = file_path.suffix.lower()
    if suffix == ".pdf":
        return _load_pdf(file_path)
    if suffix in {".txt", ".md"}:
        return _load_text_file(file_path)
    if suffix == ".docx":
        return _load_docx(file_path)
    raise ValueError(f"Unsupported file type: {suffix}")


def get_full_text(document: dict) -> str:
    """Concatenate all page text from a loaded document."""
    return "\n\n".join(p.get("text", "") for p in document.get("pages", []))


# Legacy compatibility: keep old function name working
def extract_text_from_document(file_path: Path) -> str:
    doc = load_document(file_path)
    return get_full_text(doc)
