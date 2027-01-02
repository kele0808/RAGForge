import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from rag.domain import ChunkHit, RetrieveRequest
from rag.generate.answer import AnswerGenerator
from rag.qa import ask

pytestmark = pytest.mark.usefixtures("mock_model_permissions")

HIT = ChunkHit("1", "d", "病假无需医院证明。", "a.md", None, 0.9)
SELECTION = '{"selections":[{"n":1,"unit":1}]}'


def fake_client(content=SELECTION, *, finish="stop", refusal=None):
    message = SimpleNamespace(content=content, refusal=refusal)
    choice = SimpleNamespace(message=message, finish_reason=finish)
    create = AsyncMock(return_value=SimpleNamespace(choices=[choice]))
    return SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )


async def test_ask_returns_exact_evidence_using_strict_schema():
    retriever = AsyncMock()
    retriever.retrieve.return_value = [HIT]
    client = fake_client()
    answer = await ask(
        "病假要什么",
        user_id="kele",
        retriever=retriever,
        generator=AnswerGenerator(client=client),
    )
    retriever.retrieve.assert_awaited_once_with(
        RetrieveRequest("kele", "病假要什么", 8)
    )
    assert answer.text == "病假无需医院证明。[1]"
    assert answer.citations[0].chunk_id == HIT.chunk_id
    call = client.chat.completions.create.call_args.kwargs
    assert call["model"] == "gpt-4o-mini" and call["temperature"] == 0
    assert call["max_completion_tokens"] == 1024
    schema = call["response_format"]["json_schema"]
    assert schema["strict"] and not schema["schema"]["additionalProperties"]
    assert (
        json.loads(call["messages"][1]["content"])["passages"][0]["text"] == HIT.content
    )


@pytest.mark.parametrize("hits", [[], [ChunkHit("a", "d", "  ", "a", None, 0)]])
async def test_no_evidence_avoids_model(hits):
    client = fake_client()
    answer = await AnswerGenerator(client).generate("q", hits)
    assert answer.status == "no_evidence"
    assert answer.text == "未在资料中找到相关内容。" and not answer.citations
    client.chat.completions.create.assert_not_called()


@pytest.mark.parametrize(
    ("content", "finish", "refusal"),
    [
        (SELECTION, "length", None),
        (SELECTION, "content_filter", None),
        (SELECTION, "stop", "private"),
        (None, "stop", None),
        ("private 需要医院证明[1]", "stop", None),
        ('{"selections":[{"n":1,"unit":1,"text":"需医院证明"}]}', "stop", None),
    ],
)
async def test_no_silent_downgrade(content, finish, refusal, caplog):
    client = fake_client(content, finish=finish, refusal=refusal)
    answer = await AnswerGenerator(client).generate("private", [HIT])
    assert answer.status == "invalid_evidence" and not answer.citations
    assert "private" not in answer.text + caplog.text
    assert "医院证明" not in caplog.text
    assert client.chat.completions.create.await_count == 1


async def test_empty_choices_and_provider_error_are_distinct():
    client = fake_client()
    gen = AnswerGenerator(client)
    create = client.chat.completions.create
    create.return_value.choices = []
    assert (await gen.generate("q", [HIT])).status == "invalid_evidence"
    create.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        await gen.generate("q", [HIT])


@pytest.mark.parametrize("text", ["根据[1]无需证明", "无需证明"])
async def test_explicit_compatibility_mode(text):
    client = fake_client(text)
    answer = await AnswerGenerator(client, mode="compatible").generate("q", [HIT])
    assert answer.text == text and answer.status == "unverified"
    assert [c.n for c in answer.citations] == ([1] if "[1]" in text else [])
    call = client.chat.completions.create.call_args.kwargs
    assert "response_format" not in call
    assert "[1]" in call["messages"][0]["content"]


def test_misconfigured_mode_cannot_allow_free_text():
    with pytest.raises(ValueError):
        AnswerGenerator(fake_client(), mode="compat")


@pytest.mark.parametrize("mode", ["strict", "compatible"])
@pytest.mark.parametrize("content", [["bad"], {"n": 1}, "\ud800", "文" * 5500])
async def test_invalid_content_is_rejected_without_leaking(mode, content):
    answer = await AnswerGenerator(fake_client(content), mode=mode).generate("q", [HIT])
    assert answer.status == "invalid_evidence"
    assert not answer.citations


@pytest.mark.parametrize(
    "choices", [None, [None], [SimpleNamespace(finish_reason="stop")]]
)
async def test_malformed_completion_envelope(choices):
    client = fake_client()
    client.chat.completions.create.return_value.choices = choices
    answer = await AnswerGenerator(client).generate("q", [HIT])
    assert answer.status == "invalid_evidence"


@pytest.mark.parametrize("mixed", [False, True])
async def test_unverified_sql_origin_requires_explicit_reader(mixed):
    from rag.retrieve.lexical import LexicalSearcher
    from rag.retrieve.service import RetrieveService
    from rag.retrieve.vector import VectorSearcher

    vector = AsyncMock() if mixed else VectorSearcher(AsyncMock(), AsyncMock())
    service = RetrieveService(LexicalSearcher(AsyncMock()), vector, None)
    service.retrieve = AsyncMock(return_value=[])
    with pytest.raises(ValueError, match="explicit context_reader"):
        await ask(
            "policy",
            user_id="alice",
            retriever=service,
            generator=AnswerGenerator(fake_client()),
        )
    service.retrieve.assert_not_awaited()
