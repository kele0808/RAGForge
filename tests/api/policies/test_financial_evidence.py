"""Preserve original disclosure strings and their exact coordinates."""

import pytest
from sqlalchemy import text
from support.policies import issue, query, term

from rag.config import settings

PATH = "/policies/financial-evidence"
FIRST = "产品 AX-01 2024 财年收入 100.00 万元，营业成本 80 万元。"
SECOND = "产品 AX-01 2025 财年收入 120 万元，营业成本 -0.50 万元。"


@pytest.fixture
async def disclosure(governance, db_session, publish_parts, monkeypatch):
    monkeypatch.setattr(
        settings, "financial_disclosure_scopes", frozenset({governance})
    )

    async def sign(second=SECOND, *, omit=False):
        header = f"财务披露/v1 {governance} 合并口径"
        parts = [header + "\r\n" + FIRST, second]
        if omit:
            parts.append("附注：以前年度数据尚待更正。")
        doc = await publish_parts(parts)
        if omit:
            doc["evidence"].pop()
        await issue(db_session, governance, 0, [term(doc)])
        return query(governance) | {
            "product_id": "AX-01",
            "fiscal_years": [2024, 2025],
        }, parts

    return sign


async def test_only_verbatim_disclosures_and_input_positions(
    disclosure, documents, monkeypatch, db_session
):
    http, model = documents
    body, parts = await disclosure()
    response = await http.post(PATH, json=body)
    assert response.status_code == 200
    data = response.json()
    assert set(data) == {
        "scope_id",
        "business_date",
        "batch",
        "document_id",
        "header",
        "evidence",
    }
    assert data["batch"] == 1
    header = data["header"]
    assert header["quote"] == parts[0][: header["end"]]
    for row, quote, values in zip(
        data["evidence"],
        [FIRST, SECOND],
        [("100.00", "80"), ("120", "-0.50")],
        strict=True,
    ):
        assert set(row) == {
            "chunk_id",
            "chunk_index",
            "page",
            "start",
            "end",
            "quote",
            "revenue",
            "operating_cost",
        }
        assert (
            parts[row["chunk_index"]][row["start"] : row["end"]]
            == row["quote"]
            == quote
        )
        assert row["revenue"]["unit"]["start"] == quote.index("万元")
        assert row["operating_cost"]["unit"]["start"] == quote.rindex("万元")
        for field, value in zip(("revenue", "operating_cost"), values, strict=True):
            for key, token in (("amount", value), ("unit", "万元")):
                span = row[field][key]
                assert quote[span["start"] : span["end"]] == token
    for change, status in [
        ({"formula": "margin"}, 422),
        ({"fiscal_years": [2025, 2024]}, 422),
        ({"fiscal_years": [2024, 2024]}, 422),
        ({"fiscal_years": ["2024", 2025]}, 422),
        ({"product_id": "AX-1"}, 404),
        ({"fiscal_years": [2023, 2024]}, 404),
    ]:
        assert (await http.post(PATH, json=body | change)).status_code == status
    assert (
        await http.post(PATH, json=body, headers={"X-Authenticated-User": "bob"})
    ).status_code == 404
    with monkeypatch.context() as scoped:
        scoped.setattr(settings, "financial_disclosure_scopes", frozenset())
        assert (await http.post(PATH, json=body)).status_code == 404
    await db_session.execute(
        text("UPDATE chunks SET content='lost' WHERE chunk_index=1")
    )
    await db_session.commit()
    assert (await http.post(PATH, json=body)).status_code == 404
    model.embeddings.create.assert_not_called()
    model.chat.completions.create.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"second": FIRST},
        {"second": SECOND.replace("AX-01", "AX-02")},
        {"second": SECOND.replace("120", "约120")},
        {"second": SECOND.replace("120 万元", "120 元")},
        {"second": SECOND + "\n口径变化"},
        {"omit": True},
    ],
)
async def test_no_partial_or_ambiguous_disclosure(disclosure, documents, change):
    http, _ = documents
    body, _ = await disclosure(**change)
    assert (await http.post(PATH, json=body)).status_code == 404


def test_finance_and_shipping_authorities_cannot_share_one_scope(governance):
    from pydantic import ValidationError

    from rag.config.runtime import Settings

    with pytest.raises(ValidationError, match="distinct scopes"):
        Settings(
            financial_disclosure_scopes={governance},
            shipping_catalog_scopes={governance: "JP"},
        )
