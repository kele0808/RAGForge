"""Record one local, payload-free event per authorized provider attempt."""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from time import monotonic
from typing import get_args

from openai import APITimeoutError

from rag.config import EmbeddingPurpose, ModelPurpose, settings
from rag.providers.egress import require_egress

logger = logging.getLogger(__name__)


def _count(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= 2**31 - 1 else None


def _fields(purpose: ModelPurpose, model: str, response: object) -> str:
    usage = getattr(response, "usage", None)
    embedding = purpose in get_args(EmbeddingPurpose)
    inputs = _count(getattr(usage, "prompt_tokens", None))
    outputs = (
        0
        if embedding and inputs is not None
        else _count(getattr(usage, "completion_tokens", None))
    )
    details = getattr(usage, "prompt_tokens_details", None)
    cached = (
        0
        if embedding and inputs is not None
        else _count(getattr(details, "cached_tokens", None))
    )
    if inputs is None or (cached is not None and cached > inputs):
        cached = None
    total_tokens = getattr(usage, "total_tokens", None)
    if total_tokens is not None and (
        inputs is None or outputs is None or _count(total_tokens) != inputs + outputs
    ):
        inputs = outputs = cached = None
    # Audio has a separate rate, outside this text-only deployment contract.
    text_only = all(
        getattr(part, "audio_tokens", None) in (None, 0)
        for part in (details, getattr(usage, "completion_tokens_details", None))
    )
    price = settings.model_prices.get(model)
    cost = "unknown"
    if text_only and price and inputs is not None and outputs is not None:
        # Missing discounts must not be silently replaced by the full input rate.
        if embedding:
            total = price.input_usd * inputs
        elif (
            cached is not None
            and price.output_usd is not None
            and (cached == 0 or price.cached_usd is not None)
        ):
            total = (
                (inputs - cached) * price.input_usd
                + cached * (price.cached_usd or 0)
                + outputs * price.output_usd
            )
        else:
            total = None
        if total is not None:
            cost = f"{total / 1_000_000:.12f}"
    return (
        f"input_tokens={inputs if inputs is not None else 'unknown'} "
        f"cached_tokens={cached if cached is not None else 'unknown'} "
        f"output_tokens={outputs if outputs is not None else 'unknown'} "
        f"price_version={price.version if price else 'unknown'} estimated_usd={cost}"
    )


async def invoke_model[T](
    purpose: ModelPurpose,
    call: Callable[..., Awaitable[T]],
    *,
    model: str,
    request_id: str | None = None,
    **kwargs: object,
) -> T:
    """The SDK client must disable automatic retries to count individual attempts."""
    require_egress(purpose)
    started = monotonic()
    result = "error"
    response = None
    try:
        response = await call(model=model, **kwargs)
        result = "returned"
        return response
    except asyncio.CancelledError:
        result = "cancelled"
        raise
    except (TimeoutError, APITimeoutError):
        result = "timeout"
        raise
    finally:
        correlation = (
            request_id
            if isinstance(request_id, str) and re.fullmatch(r"[0-9a-f]{32}", request_id)
            else "none"
        )
        logger.info(
            "request_id=%s purpose=%s result=%s duration_ms=%.1f %s",
            correlation,
            purpose,
            result,
            (monotonic() - started) * 1000,
            _fields(purpose, model, response),
        )
