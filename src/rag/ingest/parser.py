"""File and upload adapters for the shared document ingestion path."""

import asyncio
import json
import re
import signal
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from threading import BoundedSemaphore

from rag.config import settings
from rag.ingest.formats import (
    DocumentTooLarge,
    EncryptedDocument,
    InvalidDocument,
    OCRRequired,
    Section,
)

MARKDOWN = {".md", ".markdown"}
SUPPORTED = MARKDOWN | {".pdf", ".docx"}


def valid_upload_name(name: str) -> bool:
    """Share filename admission between local reviewers and HTTP uploads."""
    suffix = Path(name).suffix.lower()
    return not (
        suffix not in SUPPORTED
        or not Path(name).stem.strip()
        or len(name.encode()) > 255
        or re.search(r"[\\/:\x00-\x1f\x7f]", name)
    )


def file_limit(suffix: str) -> int:
    if suffix not in SUPPORTED:
        raise InvalidDocument("unsupported type")
    if suffix in MARKDOWN:
        return settings.max_upload_bytes
    return settings.max_binary_upload_bytes


def markdown(raw: bytes) -> list[Section]:
    if raw.startswith((b"%PDF-", b"PK\x03\x04")):
        raise InvalidDocument("Unexpected binary document")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise InvalidDocument("Invalid UTF-8") from None
    if "\x00" in text:
        raise InvalidDocument("Invalid document text")
    return [Section(text.replace("\r\n", "\n").replace("\r", "\n"))]


def load_file(path: str) -> tuple[str, bytes]:
    file = Path(path)
    suffix = file.suffix.lower()
    limit = file_limit(suffix)
    with file.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise DocumentTooLarge("size limit")
    return suffix, raw


class ParserBusy(Exception):
    """No free process slot. The caller may retry the request."""


_SLOTS = BoundedSemaphore(2)


@contextmanager
def _admit() -> Iterator[None]:
    if not _SLOTS.acquire(blocking=False):
        raise ParserBusy
    try:
        yield
    finally:
        _SLOTS.release()


def _command(suffix: str) -> list[str]:
    # Never put filenames, content, database credentials or API keys in argv.
    return [
        sys.executable,
        "-I",
        "-m",
        "rag.ingest.worker",
        suffix,
        str(settings.max_pdf_pages),
    ]


def _decode(status: int, output: bytes) -> list[Section]:
    if status == 2:
        raise EncryptedDocument("encrypted document")
    if status == 3:
        raise OCRRequired("OCR required")
    if status in (4, -signal.SIGXCPU):
        raise DocumentTooLarge("document processing limit exceeded")
    if status == 5:
        raise InvalidDocument("Invalid document")
    if status != 0:
        raise RuntimeError("Document worker unavailable")
    return [Section(text, page) for text, page in json.loads(output)]


def parse_file(path: str) -> str:
    """Synchronous local adapter. Use parse_upload from async callers."""
    suffix, raw = load_file(path)
    if suffix in MARKDOWN:
        return markdown(raw)[0].text
    with _admit():
        try:
            result = subprocess.run(
                _command(suffix),
                input=raw,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=settings.parser_timeout_seconds,
                env={},
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise TimeoutError("Document parsing timed out") from None
    return "\n\n".join(s.text for s in _decode(result.returncode, result.stdout))


async def parse_upload(source: str, raw: bytes) -> list[Section]:
    suffix = Path(source).suffix.lower()
    if len(raw) > file_limit(suffix):
        raise DocumentTooLarge("size limit")
    if suffix in MARKDOWN:
        return markdown(raw)
    with _admit():
        child = await asyncio.create_subprocess_exec(
            *_command(suffix),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={},
        )
        try:
            async with asyncio.timeout(settings.parser_timeout_seconds):
                output, _ = await child.communicate(raw)
        finally:
            # Cancellation must not leave a worker running or release its slot early.
            if child.returncode is None:
                with suppress(ProcessLookupError):
                    child.kill()
                await child.communicate()
        return _decode(child.returncode, output)


def read_markdown(path: str) -> str:
    if Path(path).suffix.lower() not in MARKDOWN:
        raise InvalidDocument("not a markdown file")
    return parse_file(path)
