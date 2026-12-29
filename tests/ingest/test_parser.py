"""Format contracts with generated, redistributable source documents."""

from io import BytesIO

import pytest

from rag.ingest.parser import parse_file


def test_pdf_preserves_chinese_and_page_order(tmp_path, pdf_bytes):
    path = tmp_path / "POLICY.PDF"
    path.write_bytes(pdf_bytes)
    text = parse_file(str(path))
    assert "医院证明" in text
    assert text.split("\n\n") == ["Leave policy", "病假需要医院证明。"]


def test_docx_keeps_tables_between_paragraphs(tmp_path, docx_bytes):
    path = tmp_path / "policy.docx"
    path.write_bytes(docx_bytes)
    assert parse_file(str(path)).splitlines() == [
        "报销规则",
        "城市\t限额",
        "杭州\t300元",
        "附加说明",
    ]


@pytest.mark.parametrize("suffix", [".md", ".Markdown"])
def test_markdown_alias_and_bom(tmp_path, suffix):
    path = tmp_path / ("policy" + suffix)
    path.write_bytes(b"\xef\xbb\xbf# Policy")
    assert parse_file(str(path)) == "# Policy"


def test_reject_unsupported_before_file_io():
    with pytest.raises(ValueError, match="unsupported"):
        parse_file("does-not-exist.xlsx")


@pytest.mark.parametrize("name", ["bad.docx", "bad.pdf", "bad.md"])
def test_corrupt_documents_do_not_expose_content(tmp_path, name):
    path = tmp_path / name
    path.write_bytes(b"private\x00text")
    with pytest.raises(ValueError) as failure:
        parse_file(str(path))
    assert "private" not in str(failure.value)


def test_reject_encrypted_pdf(tmp_path):
    from pypdf import PdfWriter

    pdf = PdfWriter()
    pdf.add_blank_page(width=200, height=200)
    pdf.encrypt("test-only")
    path = tmp_path / "locked.pdf"
    pdf.write(path)
    with pytest.raises(ValueError, match="encrypted"):
        parse_file(str(path))


def test_reject_unsafe_archive_members(tmp_path, docx_bytes):
    from zipfile import ZipFile

    data = BytesIO(docx_bytes)
    with ZipFile(data, "a") as archive:
        archive.writestr("../outside", "unexpected")
    path = tmp_path / "bad.docx"
    path.write_bytes(data.getvalue())
    with pytest.raises(ValueError):
        parse_file(str(path))


def test_mixed_scan_is_not_partially_accepted(tmp_path, scanned_pdf):
    path = tmp_path / "scan.pdf"
    path.write_bytes(scanned_pdf)
    with pytest.raises(ValueError, match="OCR"):
        parse_file(str(path))


def test_page_budget_is_checked_before_extraction(tmp_path):
    from pypdf import PdfWriter

    pdf = PdfWriter()
    for _ in range(101):
        pdf.add_blank_page(width=200, height=200)
    path = tmp_path / "long.pdf"
    pdf.write(path)
    with pytest.raises(ValueError, match="limit"):
        parse_file(str(path))


def test_archive_expansion_budget(tmp_path, docx_bytes):
    from zipfile import ZIP_DEFLATED, ZipFile

    data = BytesIO(docx_bytes)
    with ZipFile(data, "a", compression=ZIP_DEFLATED) as archive:
        archive.writestr("word/media/padding", b"x" * (33 * 1024 * 1024))
    path = tmp_path / "large.docx"
    path.write_bytes(data.getvalue())
    with pytest.raises(ValueError, match="limit"):
        parse_file(str(path))


@pytest.mark.parametrize(
    "name, raw", [("a.pdf", b"%PDF-1.5\ninvalid"), ("b.docx", b"PK\x03\x04invalid")]
)
def test_bad_container_does_not_expose_parser_errors(tmp_path, name, raw):
    path = tmp_path / name
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="Invalid document"):
        parse_file(str(path))


async def test_worker_timeout_and_cancellation_reap_child(monkeypatch):
    import asyncio
    import sys

    from rag.config import settings
    from rag.ingest import parser

    children = []
    started = asyncio.Event()
    spawn = asyncio.create_subprocess_exec

    async def slow(*args, **kwargs):
        child = await spawn(
            sys.executable, "-c", "import time;time.sleep(15)", **kwargs
        )
        children.append(child)
        started.set()
        return child

    monkeypatch.setattr(asyncio, "create_subprocess_exec", slow)
    monkeypatch.setattr(settings, "parser_timeout_seconds", 0.05)
    with pytest.raises(TimeoutError):
        await parser.parse_upload("a.pdf", b"file")
    assert children[0].returncode is not None
    started.clear()
    monkeypatch.setattr(settings, "parser_timeout_seconds", 5.0)
    async with asyncio.timeout(2):
        task = asyncio.create_task(parser.parse_upload("a.docx", b"file"))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert children[1].returncode is not None


async def test_saturated_worker_pool_rejects_before_spawning(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock

    from rag.ingest import parser

    spawn = AsyncMock()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    with parser._admit(), parser._admit(), pytest.raises(parser.ParserBusy):
        await parser.parse_upload("a.pdf", b"file")
    spawn.assert_not_called()


async def test_ingest_file_preserves_blank_page_gap(db_session, tmp_path, pdf_bytes):
    from unittest.mock import AsyncMock

    from pypdf import PdfReader, PdfWriter

    from rag.config import settings
    from rag.ingest.pipeline import IngestPipeline
    from rag.store.repository import Repository

    pdf = PdfWriter()
    pages = PdfReader(BytesIO(pdf_bytes)).pages
    pdf.add_page(pages[0])
    pdf.add_blank_page(width=500, height=800)
    pdf.add_page(pages[1])
    path = tmp_path / "policy.pdf"
    pdf.write(path)
    mock = AsyncMock()
    mock.embed_text.return_value = [[1.0] * settings.embedding_dim] * 2
    repo = Repository(db_session)
    doc = await IngestPipeline(repo, mock).ingest_file(str(path), owner_id="alice")
    chunks = await repo.get_chunks_by_document(doc)
    assert [(c.chunk_index, c.page, c.content) for c in chunks] == [
        (0, 1, "Leave policy"),
        (1, 3, "病假需要医院证明。"),
    ]


def test_markdown_normalizes_platform_line_endings(tmp_path):
    path = tmp_path / "legacy.md"
    path.write_bytes(b"# A\r\nalpha\r# B\rbeta")
    assert parse_file(str(path)) == "# A\nalpha\n# B\nbeta"


def test_word_encrypted_container_is_recognized(tmp_path):
    path = tmp_path / "locked.docx"
    signature = bytes.fromhex("d0cf11e0a1b11ae1")
    path.write_bytes(
        signature + "EncryptionInfo\x00EncryptedPackage".encode("utf-16-le")
    )
    with pytest.raises(ValueError, match="encrypted"):
        parse_file(str(path))


def test_visible_stamp_is_not_an_empty_separator(tmp_path, pdf_bytes):
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import (
        ArrayObject,
        DecodedStreamObject,
        DictionaryObject,
        NameObject,
        RectangleObject,
    )

    writer = PdfWriter()
    writer.add_page(PdfReader(BytesIO(pdf_bytes)).pages[0])
    page = writer.add_blank_page(width=400, height=400)
    appearance = DecodedStreamObject()
    appearance.update(
        {
            NameObject("/Subtype"): NameObject("/Form"),
            NameObject("/BBox"): RectangleObject([0, 0, 300, 300]),
        }
    )
    appearance.set_data(b"0 0 300 300 re f")
    stamp = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Stamp"),
            NameObject("/Rect"): RectangleObject([0, 0, 300, 300]),
            NameObject("/AP"): DictionaryObject(
                {NameObject("/N"): writer._add_object(appearance)}
            ),
        }
    )
    page[NameObject("/Annots")] = ArrayObject([writer._add_object(stamp)])
    path = tmp_path / "stamp.pdf"
    writer.write(path)
    with pytest.raises(ValueError, match="OCR"):
        parse_file(str(path))
