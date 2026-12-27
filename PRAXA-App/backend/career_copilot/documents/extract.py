"""Text out of an uploaded CV: Markdown, plain text, Word or PDF.

Everything downstream - the chunker, fit scoring, tailoring - reads Markdown,
so this module's job is to turn whatever arrived into Markdown-shaped text
with the structure that matters: section headings. The CV chunker splits on
`##` headings and splits Experience into one passage per role, so a heading
recovered here is a passage boundary there.

- **Markdown / text** is used as it is.
- **Word** keeps its structure: heading styles become `#`/`##`/`###`, list
  paragraphs become `-` bullets, tables become `a | b | c` lines.
- **PDF** has no structure to keep, only text in reading order. A line that is
  nothing but a well-known section name ("Experience", "Berufserfahrung",
  "SKILLS") is promoted to a `##` heading, which recovers most of it.

Scanned PDFs (pictures of pages) contain no text at all, and are refused with
a message saying so rather than stored as an empty CV.
"""

from __future__ import annotations

import io
import re

from career_copilot.core.errors import CopilotError

__all__ = ["ACCEPTED_SUFFIXES", "ExtractionError", "extract_cv_text"]

ACCEPTED_SUFFIXES = (".md", ".markdown", ".txt", ".docx", ".pdf")


class ExtractionError(CopilotError):
    """The upload could not be read as a CV."""

    user_message = "That file could not be read as a CV."


#: Section names that appear alone on a line in most CVs, English and German.
_SECTIONS = {
    "profile",
    "summary",
    "professional summary",
    "about me",
    "experience",
    "work experience",
    "professional experience",
    "employment history",
    "projects",
    "education",
    "skills",
    "technical skills",
    "core skills",
    "certifications",
    "certificates",
    "languages",
    "publications",
    "awards",
    "interests",
    "berufserfahrung",
    "berufliche erfahrung",
    "projekte",
    "ausbildung",
    "studium",
    "kenntnisse",
    "fähigkeiten",
    "sprachen",
    "zertifikate",
    "zertifizierungen",
    "profil",
    "über mich",
}

_BULLET_CHARS = re.compile("^\\s*[\u2022\u25cf\u25aa\u25e6\u2023\u2219\u00b7\u2013*-]\\s+")


def _suffix(filename: str) -> str:
    name = filename.lower().strip()
    return name[name.rfind(".") :] if "." in name else ""


def _promote_headings(text: str) -> str:
    """Make lone section names `##` headings, and normalise bullet characters."""
    lines: list[str] = []
    for raw in text.splitlines():
        line = raw.rstrip()
        bare = line.strip().rstrip(":").strip()
        if bare and not bare.startswith("#") and bare.lower() in _SECTIONS:
            lines.extend(["", f"## {bare.title() if bare.isupper() else bare}", ""])
            continue
        lines.append(_BULLET_CHARS.sub("- ", line))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _from_docx(content: bytes) -> str:
    from docx import Document

    try:
        document = Document(io.BytesIO(content))
    except Exception as exc:  # python-docx raises several unrelated types
        raise ExtractionError(f"not a readable .docx: {type(exc).__name__}") from exc

    lines: list[str] = []
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        style = (paragraph.style.name if paragraph.style is not None else "").lower()
        if style == "title":
            lines.extend(["", f"# {text}", ""])
        elif style.startswith("heading"):
            level = int(style[-1]) if style[-1].isdigit() else 2
            lines.extend(["", f"{'#' * min(level + 1, 4)} {text}", ""])
        elif "list" in style:
            lines.append(f"- {text}")
        else:
            lines.append(text)
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                lines.append(" | ".join(dict.fromkeys(cells)))
    return _promote_headings("\n".join(lines))


def _from_pdf(content: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            raise ExtractionError("the PDF is password-protected")
        pages = [page.extract_text() or "" for page in reader.pages]
    except PyPdfError as exc:
        raise ExtractionError(f"not a readable PDF: {type(exc).__name__}") from exc
    return _promote_headings("\n\n".join(pages))


def extract_cv_text(filename: str, content: bytes) -> str:
    """The CV's text, Markdown-shaped. Raises `ExtractionError` with a reason."""
    suffix = _suffix(filename)
    if suffix not in ACCEPTED_SUFFIXES:
        raise ExtractionError(f"unsupported file type {suffix or '(none)'}")

    if suffix == ".docx":
        text = _from_docx(content)
    elif suffix == ".pdf":
        text = _from_pdf(content)
    else:
        text = content.decode("utf-8", errors="replace").strip()

    if len(text) < 200:
        hint = (
            " - it looks like a scanned image; export the CV as a text PDF or Word file"
            if suffix == ".pdf"
            else ""
        )
        raise ExtractionError(f"only {len(text)} characters of text found{hint}")
    return text
