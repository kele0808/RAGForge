"""Generate extractive answers by default, with explicit free-text opt-in."""

from typing import Literal

from openai import AsyncOpenAI

from rag.generate.citations import (
    MAX_RESPONSE_BYTES,
    EvidenceIndex,
    SelectionResponse,
    compatible_answer,
    invalid_evidence,
    no_evidence,
)
from rag.generate.prompt import build_prompt
from rag.types import Answer, ChunkHit


class AnswerGenerator:
    def __init__(
        self,
        client: AsyncOpenAI,
        chat_model: str = "gpt-4o-mini",
        *,
        mode: Literal["strict", "compatible"] = "strict",
    ) -> None:
        if mode not in ("strict", "compatible"):
            raise ValueError("Unsupported citation mode")
        self.client = client
        self.chat_model = chat_model
        self._strict = mode == "strict"

    async def generate(self, question: str, chunks: list[ChunkHit]) -> Answer:
        # The caller may reuse its list during the network await.
        snapshot = tuple(chunks)
        index = EvidenceIndex(snapshot)
        if not index:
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
        response = await self.client.chat.completions.create(
            model=self.chat_model,
            messages=build_prompt(question, index, strict=self._strict),
            temperature=0,
            max_completion_tokens=1024,
            **options,
        )
        # SDK deserialization may accept malformed provider responses.
        choices = getattr(response, "choices", None)
        if not isinstance(choices, list) or len(choices) != 1:
            return invalid_evidence()
        choice = choices[0]
        message = getattr(choice, "message", None)
        content = getattr(message, "content", None)
        if (
            getattr(choice, "finish_reason", None) != "stop"
            or getattr(message, "refusal", None) is not None
            or not isinstance(content, str)
            or not content
        ):
            return invalid_evidence()
        if self._strict:
            return index.resolve(content)
        try:
            if len(content.encode()) > MAX_RESPONSE_BYTES:
                return invalid_evidence()
        except UnicodeEncodeError:
            return invalid_evidence()
        return compatible_answer(content, snapshot)
