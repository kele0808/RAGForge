"""Small documents generated locally without network or proprietary content."""

from io import BytesIO

import pytest


@pytest.fixture
def pdf_bytes():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen.canvas import Canvas

    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    stream = BytesIO()
    canvas = Canvas(stream)
    canvas.drawString(50, 600, "Leave policy")
    canvas.showPage()
    canvas.setFont("STSong-Light", 14)
    canvas.drawString(50, 600, "病假需要医院证明。")
    canvas.save()
    return stream.getvalue()


@pytest.fixture
def scanned_pdf():
    from PIL import Image
    from reportlab.pdfgen.canvas import Canvas

    stream = BytesIO()
    canvas = Canvas(stream)
    canvas.drawString(50, 600, "Visible first page")
    canvas.showPage()
    canvas.drawInlineImage(Image.new("RGB", (32, 32), "black"), 50, 50)
    canvas.save()
    return stream.getvalue()


@pytest.fixture
def docx_bytes():
    from docx import Document

    doc = Document()
    doc.add_paragraph("报销规则")
    table = doc.add_table(rows=2, cols=2)
    for row, values in zip(
        table.rows, [("城市", "限额"), ("杭州", "300元")], strict=True
    ):
        for cell, text in zip(row.cells, values, strict=True):
            cell.text = text
    doc.add_paragraph("附加说明")
    stream = BytesIO()
    doc.save(stream)
    return stream.getvalue()
