"""Shared checks for untrusted chat-completion envelopes and JSON payloads."""

import json

MAX_RESPONSE_BYTES = 16 * 1024


def completion_text(response: object) -> str | None:
    # SDK deserialization may accept malformed provider responses.
    choices = getattr(response, "choices", None)
    if not isinstance(choices, list) or len(choices) != 1:
        return None
    choice = choices[0]
    message = getattr(choice, "message", None)
    content = getattr(message, "content", None)
    if (
        getattr(choice, "finish_reason", None) != "stop"
        or getattr(message, "refusal", None) is not None
        or not isinstance(content, str)
        or not content
    ):
        return None
    try:
        if len(content.encode()) > MAX_RESPONSE_BYTES:
            return None
    except UnicodeEncodeError:
        return None
    return content


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return result


def parse_object(raw: str) -> dict[str, object]:
    """Reject repeated fields instead of letting the last value win."""
    if len(raw.encode()) > MAX_RESPONSE_BYTES:
        raise ValueError("Oversized JSON response")
    result = json.loads(raw, object_pairs_hook=_unique_keys)
    if isinstance(result, dict):
        return result
    raise ValueError("Expected a JSON object")
