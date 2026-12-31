"""Generate extractive answers by default, with explicit free-text opt-in."""

from typing import Literal

from openai import AsyncOpenAI

from rag.domain import Answer, ChunkHit
from rag.domain.identifiers import targets
from rag.generate.citations import (
    SelectionResponse,
    compatible_answer,
    invalid_evidence,
    no_evidence,
)
from rag.generate.completion import completion_text
from rag.generate.context import PackedContext, pack_context
from rag.providers.usage import invoke_model


class AnswerGenerator:
    def __init__(
        self,
        client: AsyncOpenAI,
        chat_model: str = "gpt-4o-mini",
        *,
        request_id: str | None = None,
        mode: Literal["strict", "compatible"] = "strict",
    ) -> None:
        if mode not in ("strict", "compatible"):
            raise ValueError("Unsupported citation mode")
        self.request_id = request_id
        self.client = client
        self.chat_model = chat_model
        self._strict = mode == "strict"

    @property
    def strict(self) -> bool:
        return self._strict

    async def generate(
        self, question: str, chunks: list[ChunkHit], *, reference: str = ""
    ) -> Answer:
        return await self.generate_groups(
            question, [[hit] for hit in chunks], reference=reference
        )

    async def generate_groups(
        self, question: str, groups: list[list[ChunkHit]], *, reference: str = ""
    ) -> Answer:
        """Pack whole groups in retrieval order, accounting for escaping and unit IDs."""
        packed = pack_context(
            question, groups, strict=self._strict, reference=reference
        )
        return await self.generate_packed(question, packed, reference=reference)

    async def generate_packed(
        self, question: str, packed: PackedContext | None, *, reference: str = ""
    ) -> Answer:
        """Use the exact context retained by the caller for disclosure checks."""
        if packed is None:
            return no_evidence()
        snapshot, index, messages = packed.chunks, packed.index, packed.messages
        required = targets(question, reference) if self._strict else ()
        if not index.covers(required):
            return no_evidence()
        options = {}
        if self._strict:
            options["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "evidence_selection",
                    "strict": True,
                    "schema": SelectionResponse.model_json_schema(),
                },
            }
        response = await invoke_model(
            "answer_generation",
            self.client.chat.completions.create,
            request_id=self.request_id,
            model=self.chat_model,
            messages=messages,
            temperature=0,
            max_completion_tokens=1024,
            **options,
        )
        content = completion_text(response)
        if content is None:
            return invalid_evidence()
        if self._strict:
            return index.resolve(content, required=required)
        return compatible_answer(content, snapshot)
