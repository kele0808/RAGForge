"""Bounded extraction primitives. Do not import services or secrets here."""

import logging
from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePosixPath
from zipfile import ZipFile

MAX_TEXT_CHARS = 512 * 800
MAX_EXPANDED_BYTES = 32 * 1024 * 1024


class InvalidDocument(ValueError):
    """The supplied file cannot provide reliable text."""


class DocumentTooLarge(InvalidDocument):
    """A synchronous processing limit was exceeded."""


class OCRRequired(InvalidDocument):
    """A rendered PDF page has no readable text layer."""


class EncryptedDocument(InvalidDocument):
    """Password-protected documents are not accepted."""


@dataclass(frozen=True)
class Section:
    text: str
    page: int | None = None


class _DecodeWarnings(logging.Handler):
    """pypdf can recover a damaged stream as empty text even in strict mode."""

    failed = False

    def emit(self, record: logging.LogRecord) -> None:
        # Record only the outcome, never the untrusted log message.
        self.failed = True


def extract_pdf(raw: bytes, max_pages: int) -> list[Section]:
    from pypdf.errors import DependencyError, FileNotDecryptedError, LimitReachedError

    warnings = _DecodeWarnings(level=logging.WARNING)
    logger = logging.getLogger("pypdf.filters")
    logger.addHandler(warnings)
    try:
        pages = _read_pages(raw, max_pages)
        if warnings.failed:
            raise InvalidDocument
        return pages
    except (FileNotDecryptedError, DependencyError) as exc:
        raise EncryptedDocument from exc
    except LimitReachedError as exc:
        raise DocumentTooLarge from exc
    finally:
        logger.removeHandler(warnings)


def _read_pages(raw: bytes, max_pages: int) -> list[Section]:
    from pypdf import PdfReader

    if not raw.startswith(b"%PDF-"):
        raise InvalidDocument
    pdf = PdfReader(BytesIO(raw), strict=True)
    if pdf.is_encrypted:
        raise EncryptedDocument
    if len(pdf.pages) > max_pages:
        raise DocumentTooLarge

    sections = []
    size = 0
    for number, page in enumerate(pdf.pages, 1):
        text = page.extract_text().strip()
        if not text:
            # Preserve physical numbering across blank separator pages. Never
            # silently drop a page that paints an image, vector shape or glyph.
            for ref in page.annotations or ():
                annotation = ref.get_object()
                # Hidden and NoView annotations are not displayed by default.
                if not int(annotation.get("/F", 0)) & (2 | 32) and "/AP" in annotation:
                    raise OCRRequired
            contents = page.get_contents()
            paint = {
                b"Do",
                b"INLINE IMAGE",
                b"Tj",
                b"TJ",
                b"'",
                b'"',
                b"sh",
                b"S",
                b"s",
                b"f",
                b"F",
                b"f*",
                b"B",
                b"B*",
                b"b",
                b"b*",
            }
            if contents is not None and any(
                op in paint for _, op in contents.operations
            ):
                raise OCRRequired
            continue
        size += len(text)
        if size > MAX_TEXT_CHARS:
            raise DocumentTooLarge
        sections.append(Section(text, number))
    return sections


def _check_archive(raw: bytes) -> None:
    from defusedxml.ElementTree import fromstring

    # Protected Office packages use a compound container instead of ZIP.
    if raw.startswith(bytes.fromhex("d0cf11e0a1b11ae1")) and all(
        name.encode("utf-16-le") in raw
        for name in ("EncryptionInfo", "EncryptedPackage")
    ):
        raise EncryptedDocument
    if not raw.startswith(b"PK\x03\x04"):
        raise InvalidDocument
    with ZipFile(BytesIO(raw)) as archive:
        files = archive.infolist()
        if len(files) > 1024 or sum(f.file_size for f in files) > MAX_EXPANDED_BYTES:
            raise DocumentTooLarge
        names = set()
        for member in files:
            name = member.filename
            path = PurePosixPath(name)
            if member.flag_bits & 1:
                raise EncryptedDocument
            if (
                path.is_absolute()
                or ".." in path.parts
                or "\\" in name
                or name in names
                or name.lower().endswith("vbaproject.bin")
            ):
                raise InvalidDocument
            names.add(name)
            # Validate XML before python-docx materializes the package. Reject
            # DTDs and external entities, and never extract members to disk.
            if name.lower().endswith((".xml", ".rels")):
                fromstring(archive.read(member), forbid_dtd=True)
        if not {"[Content_Types].xml", "word/document.xml", "_rels/.rels"} <= names:
            raise InvalidDocument


def extract_docx(raw: bytes) -> list[Section]:
    from docx import Document
    from docx.table import Table

    _check_archive(raw)
    document = Document(BytesIO(raw))
    lines = []
    size = 0
    for block in document.iter_inner_content():
        if isinstance(block, Table):
            # Row delimiters preserve empty cells. Do not infer column labels.
            values = ("\t".join(cell.text for cell in row.cells) for row in block.rows)
        else:
            values = (block.text,)
        for line in values:
            size += len(line) + 1
            if size > MAX_TEXT_CHARS:
                raise DocumentTooLarge
            lines.append(line)
    return [Section("\n".join(lines))]


def extract_binary(raw: bytes, suffix: str, max_pages: int) -> list[Section]:
    """Only return fully readable documents, never partially parsed output."""
    if suffix == ".pdf":
        sections = extract_pdf(raw, max_pages)
    elif suffix == ".docx":
        sections = extract_docx(raw)
    else:
        raise InvalidDocument
    if not any(section.text.strip() for section in sections):
        raise InvalidDocument
    if any("\x00" in section.text or "\ufffd" in section.text for section in sections):
        raise InvalidDocument
    return sections
