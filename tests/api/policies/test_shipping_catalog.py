"""A complete approved manifest is required even for products not returned."""

import pytest
from sqlalchemy import text
from support.policies import issue, query, term

from rag.config import settings

PATH = "/policies/shipping-prohibitions"


@pytest.fixture
async def catalog(governance, db_session, publish_parts, monkeypatch):
    monkeypatch.setattr(settings, "shipping_catalog_scopes", {governance: "JP"})

    async def sign(*, last="AX-03 JP 禁运", count=3, omit=False):
        parts = [
            f"配送目录/v1 {governance} JP {count}\nAX-01 JP 禁运",
            "AX-02 JP 可寄但不可当日达\n" + last,
        ]
        if omit:
            parts.append("AX-04 JP 禁运")
        doc = await publish_parts(parts)
        if omit:
            doc["evidence"].pop()
        await issue(db_session, governance, 0, [term(doc)])
        return query(governance) | {"destination": "JP", "exclude": ["AX-01"]}

    return sign


async def test_exclude_only_after_complete_verification(
    catalog, documents, db_session, monkeypatch, governance
):
    http, model = documents
    body = await catalog()
    result = await http.post(PATH, json=body)
    assert result.status_code == 200
    data = result.json()
    assert data["batch"] == 1 and data["checked_count"] == 2
    assert [row["quote"] for row in data["matches"]] == ["AX-03 JP 禁运"]
    row = data["matches"][0]
    assert row["chunk_index"] == 1 and row["product_id"] == "AX-03"
    assert (
        "AX-02 JP 可寄但不可当日达\nAX-03 JP 禁运"[row["start"] : row["end"]]
        == row["quote"]
    )
    assert "AX-01" not in result.text
    empty = await http.post(PATH, json=body | {"exclude": ["AX-01", "AX-03"]})
    assert empty.json()["matches"] == [] and empty.json()["checked_count"] == 1
    for changes, status in [
        ({"destination": "US"}, 404),
        ({"exclude": ["AX-1"]}, 404),
        ({"exclude": ["AX-01", "AX-02", "AX-03"]}, 404),
        ({"exclude": ["AX-01", "AX-01"]}, 422),
        ({"exclude": ["AX-01x"]}, 422),
        ({"batch": 1}, 422),
    ]:
        assert (await http.post(PATH, json=body | changes)).status_code == status
    assert (
        await http.post(PATH, json=body, headers={"X-Authenticated-User": "bob"})
    ).status_code == 404
    monkeypatch.setattr(settings, "shipping_catalog_scopes", {})
    assert (await http.post(PATH, json=body)).status_code == 404
    monkeypatch.setattr(settings, "shipping_catalog_scopes", {governance: "JP"})
    await db_session.execute(
        text("UPDATE chunks SET content='lost' WHERE chunk_index=0")
    )
    await db_session.commit()
    assert (await http.post(PATH, json=body)).status_code == 404
    model.embeddings.create.assert_not_called()
    model.chat.completions.create.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"last": "AX-02 JP 禁运"},
        {"last": "AX-03 JP 不确定"},
        {"last": "AX-03 US 禁运"},
        {"count": 4},
        {"omit": True},
    ],
)
async def test_invalid_catalog_never_returns_a_partial_list(catalog, documents, change):
    http, _ = documents
    body = await catalog(**change)
    assert (await http.post(PATH, json=body)).status_code == 404


async def test_catalog_across_real_structural_chunks(
    governance, db_session, documents, monkeypatch, publish_parts
):
    from unittest.mock import AsyncMock

    from rag.ingest.formats import Section
    from rag.ingest.hierarchy import plan_chunks

    monkeypatch.setattr(settings, "shipping_catalog_scopes", {governance: "US"})
    monkeypatch.setattr(settings, "semantic_chunking", False)
    lines = [f"配送目录/v1 {governance} JP 128"] + [
        f"AX-{i:03} JP 禁运" for i in range(128)
    ]
    pieces = await plan_chunks([Section("\n".join(lines))], AsyncMock())
    assert 1 < len(pieces) <= 16
    doc = await publish_parts([piece.content for piece in pieces])
    await issue(db_session, governance, 0, [term(doc)])
    http, _ = documents
    body = query(governance) | {"destination": "JP", "exclude": []}
    assert (await http.post(PATH, json=body)).status_code == 404
    monkeypatch.setattr(settings, "shipping_catalog_scopes", {governance: "JP"})
    result = (await http.post(PATH, json=body)).json()
    assert [row["quote"] for row in result["matches"]] == lines[1:]
