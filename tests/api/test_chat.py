from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from sqlalchemy.exc import SQLAlchemyError

from rag.api.dependencies import get_graph_runner, get_retrieve_service, get_session
from rag.config import settings
from rag.domain import Answer, AnswerStatus, ChunkHit, RetrieveRequest
from rag.generate.rewrite import InvalidRewriteError
from rag.main import create_app


async def test_gateway_identity_is_mandatory_and_not_spoofable(client, app):
    runner = app.dependency_overrides[get_graph_runner]()
    client.headers.clear()
    assert (await client.post("/chat", json={})).status_code == 401
    headers = [("X-Authenticated-User", "bob"), ("X-Authenticated-User", "alice")]
    assert (await client.post("/chat", headers=headers, json={})).status_code == 401
    for name in ("Forwarded", "X-Forwarded-For"):
        r = await client.post(
            "/chat",
            headers={name: "127.0.0.1", "X-Authenticated-User": "alice"},
            json={},
        )
        assert r.status_code == 403
    runner.assert_not_called()


async def test_default_deny_and_untrusted_peer(monkeypatch, app):
    monkeypatch.setattr(settings, "trusted_gateways", [])
    for instance, addr in [(create_app(), "127.0.0.1"), (app, "192.0.2.1")]:
        transport = httpx.ASGITransport(app=instance, client=(addr, 1234))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as http:
            assert (await http.get("/health")).json() == {"status": "ok"}
            for url in ("/documents", "/retrieve", "/chat"):
                r = await http.post(url, headers={"X-Authenticated-User": "alice"})
                assert r.status_code == 403


async def test_chat_preserves_clarification_and_history(client, app):
    runner = app.dependency_overrides[get_graph_runner]()
    runner.return_value = Answer("请明确对象", [], AnswerStatus.NEEDS_CLARIFICATION)
    history = [{"role": "user", "content": "a or b"}]
    r = await client.post("/chat", json={"question": "它呢", "history": history})
    assert r.status_code == 200
    assert r.json() == {
        "text": "请明确对象",
        "citations": [],
        "status": "needs_clarification",
    }
    runner.assert_awaited_once_with(user_id="alice", question="它呢", history=history)
    assert r.headers["x-request-id"] and r.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    ("url", "data"),
    [
        ("/chat", {"question": "secret", "user_id": "bob"}),
        (
            "/chat",
            {"question": "secret", "history": [{"role": "system", "content": "x"}]},
        ),
        (
            "/chat",
            {"question": "secret", "history": [{"role": "user", "content": "x"}] * 21},
        ),
        ("/retrieve", {"query": "secret", "user_id": "bob"}),
        ("/retrieve", {"query": "secret", "top_k": True}),
        ("/retrieve", {"query": "secret", "top_k": 21}),
        ("/retrieve", {"query": " "}),
        ("/retrieve", {"query": "secret\x00"}),
    ],
)
async def test_reject_untrusted_inputs_without_echo(client, url, data):
    response = await client.post(url, json=data)
    assert response.status_code == 422
    assert "secret" not in response.text
    assert response.json()["request_id"] == response.headers["x-request-id"]


async def test_retrieve_does_not_generate(client, app):
    service = app.dependency_overrides[get_retrieve_service]()
    chunk, doc = str(uuid4()), str(uuid4())
    hit = ChunkHit(chunk, doc, "a", "a.md", 1, 0.3)
    service.retrieve.return_value = [hit]

    app.dependency_overrides[get_session]().execute.return_value = [
        SimpleNamespace(id=chunk, document_id=doc, content="a", source="a.md", page=1)
    ]
    result = await client.post("/retrieve", json={"query": "policy"})
    assert result.json()["hits"][0]["chunk_id"] == chunk
    service.retrieve.assert_awaited_once_with(RetrieveRequest("alice", "policy", 8))
    app.dependency_overrides[get_graph_runner]().assert_not_called()


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (InvalidRewriteError, 502),
        (TimeoutError, 504),
        (SQLAlchemyError, 503),
        (RuntimeError, 500),
    ],
)
async def test_errors_are_redacted(client, app, caplog, error, status):
    app.dependency_overrides[get_graph_runner]().side_effect = error("private")
    response = await client.post("/chat", json={"question": "private"})
    assert response.status_code == status
    assert "private" not in response.text + caplog.text


async def test_probes_are_public_and_readiness_is_independent(client, app):
    client.headers.clear()
    session = app.dependency_overrides[get_session]()
    assert (await client.get("/health")).status_code == 200
    session.execute.assert_not_called()
    assert (await client.get("/ready")).status_code == 200
    session.execute.side_effect = SQLAlchemyError("sensitive connection")
    r = await client.get("/ready")
    assert r.status_code == 503 and "sensitive" not in r.text


async def test_rate_limit_is_per_user_and_probes_are_exempt(client, monkeypatch):
    monkeypatch.setattr(settings, "api_requests_per_minute", 1)
    assert (await client.post("/chat", json={})).status_code == 422
    r = await client.post("/chat", json={})
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    assert (await client.get("/health")).status_code == 200
    assert (
        await client.post("/chat", headers={"X-Authenticated-User": "bob"}, json={})
    ).status_code == 422


async def test_connection_failures_do_not_leak_infrastructure(client, app):
    from asyncpg import InvalidPasswordError

    app.dependency_overrides[get_session]().execute.side_effect = InvalidPasswordError(
        "private"
    )
    assert (await client.get("/ready")).status_code == 503
    app.dependency_overrides[get_graph_runner]().side_effect = ConnectionRefusedError(
        "private"
    )
    error = await client.post("/chat", json={"question": "policy"})
    assert error.status_code == 503 and "private" not in error.text


async def test_request_deadline_cancels_slow_handler(client, app, monkeypatch):
    import asyncio

    stopped = asyncio.Event()

    async def wait(**kwargs):
        try:
            await asyncio.sleep(1)
        finally:
            stopped.set()

    monkeypatch.setattr(settings, "api_timeout_seconds", 0.05)
    app.dependency_overrides[get_graph_runner]().side_effect = wait
    assert (await client.post("/chat", json={"question": "x"})).status_code == 504
    assert stopped.is_set()


async def test_gateway_network_and_schema(app, monkeypatch):
    from pydantic import IPvAnyNetwork

    monkeypatch.setattr(settings, "trusted_gateways", [IPvAnyNetwork("192.0.2.0/28")])
    for peer, expected in [("192.0.2.5", 200), ("192.0.2.16", 403)]:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=(peer, 9999)),
            base_url="http://test",
        ) as http:
            r = await http.get(
                "/openapi.json", headers={"X-Authenticated-User": "trusted"}
            )
            assert r.status_code == expected
    spec = app.openapi()
    assert "security" not in spec["paths"]["/health"]["get"]
    assert (
        spec["components"]["securitySchemes"]["GatewayIdentity"]["name"]
        == "X-Authenticated-User"
    )
    for path in ("/documents", "/retrieve", "/chat"):
        route = spec["paths"][path]["post"]
        assert route["security"] == [{"GatewayIdentity": []}]
        error = route["responses"]["422"]["content"]["application/json"]["schema"]
        assert error["$ref"].endswith("/Problem")
