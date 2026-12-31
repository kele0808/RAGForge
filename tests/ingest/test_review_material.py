"""Offline evidence must describe exactly what the production parser extracted."""

import json
import stat

import pytest

from rag.ingest.formats import Section


def test_digest_binds_bytes_name_and_ordered_extraction():
    from rag.ingest.review import review_digest

    sections = [Section("a", 1), Section("b", 2)]
    original = review_digest("a.md", b"a\r\nb", sections)
    assert len(original) == 64
    assert original == review_digest("a.md", b"a\r\nb", sections)
    assert original != review_digest("x.md", b"a\r\nb", sections)
    assert original != review_digest("a.md", b"a\nb", sections)
    for changed in (
        sections[::-1],
        [Section("a", 2), sections[1]],
        [Section("x", 1), sections[1]],
    ):
        assert original != review_digest("a.md", b"a\r\nb", changed)


async def test_review_file_is_private_and_exclusive(tmp_path, capsys):
    from rag.ingest.inspection import inspect_document

    source = tmp_path / "private.md"
    source.write_bytes(b"confidential\r\npolicy")
    output = tmp_path / "review.json"
    await inspect_document(source, output)
    data = json.loads(output.read_text())
    assert data["sections"] == [{"text": "confidential\npolicy", "page": None}]
    assert data["source"] == source.name and len(data["digest"]) == 64
    assert stat.S_IMODE(output.stat().st_mode) & 0o077 == 0
    assert "confidential" not in capsys.readouterr().out
    with pytest.raises(FileExistsError):
        await inspect_document(source, output)
    assert json.loads(output.read_text()) == data


async def test_reparse_detects_modified_report_and_changed_original(
    tmp_path, pdf_bytes
):
    from rag.ingest.inspection import inspect_document, verify_document

    source = tmp_path / "rules.pdf"
    source.write_bytes(pdf_bytes)
    output = tmp_path / "report.json"
    await inspect_document(source, output)
    report = json.loads(output.read_text())
    assert [part["page"] for part in report["sections"]] == [1, 2]
    assert "医院证明" in report["sections"][1]["text"]
    assert await verify_document(source, output) == report["digest"]
    original = output.read_bytes()
    report["sections"][1]["text"] = "已删改"
    output.write_text(json.dumps(report))
    with pytest.raises(ValueError):
        await verify_document(source, output)
    output.write_bytes(original)
    source.write_bytes(pdf_bytes + b"\n")
    with pytest.raises(ValueError):
        await verify_document(source, output)


async def test_scanned_page_leaves_no_report(tmp_path, scanned_pdf):
    from rag.ingest.formats import OCRRequired
    from rag.ingest.inspection import inspect_document

    source = tmp_path / "mixed.pdf"
    source.write_bytes(scanned_pdf)
    output = tmp_path / "report.json"
    with pytest.raises(OCRRequired):
        await inspect_document(source, output)
    assert not output.exists()


async def test_review_exposes_directional_controls(tmp_path):
    from rag.ingest.inspection import inspect_document

    source = tmp_path / "rules.md"
    source.write_text("text\u202eevil\u200b\u009b")
    output = tmp_path / "report.json"
    await inspect_document(source, output)
    encoded = output.read_text()
    assert (
        "\u202e" not in encoded and "\u200b" not in encoded and "\u009b" not in encoded
    )
    assert json.loads(encoded)["sections"][0]["text"] == source.read_text()


@pytest.mark.parametrize(
    ("name", "body"), [("a:secret.md", "data"), ("   .md", "data"), ("a.md", "  \n")]
)
async def test_unusable_upload_cannot_produce_review(tmp_path, name, body):
    from rag.ingest.formats import InvalidDocument
    from rag.ingest.inspection import inspect_document

    source = tmp_path / name
    source.write_text(body)
    with pytest.raises(InvalidDocument):
        await inspect_document(source, tmp_path / "report.json")


async def test_docx_review_keeps_table_and_text_order(tmp_path, docx_bytes):
    from rag.ingest.inspection import inspect_document

    source = tmp_path / "policy.docx"
    source.write_bytes(docx_bytes)
    output = tmp_path / "review.json"
    await inspect_document(source, output)
    content = "\n".join(
        item["text"] for item in json.loads(output.read_text())["sections"]
    )
    assert content.index("报销规则") < content.index("杭州") < content.index("附加说明")


def test_cli_does_not_disclose_file_path_or_contents(tmp_path):
    import subprocess
    import sys

    source = tmp_path / "secret-record.md"
    source.write_bytes(b"confidential\x00data")
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "rag.ingest.inspection",
            str(source),
            "--out",
            str(tmp_path / "output.json"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == "Inspection failed (InvalidDocument)\n"
