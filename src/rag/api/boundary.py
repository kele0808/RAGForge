"""Authenticate direct gateway peers before parsing any request body."""

import asyncio
import logging
import math
import re
from collections import OrderedDict, deque
from ipaddress import ip_address
from time import monotonic
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.requests import ClientDisconnect, Request
from starlette.routing import get_route_path
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from rag.api.errors import problem
from rag.config import settings

logger = logging.getLogger(__name__)


def _diagnostics(request: Request) -> str:
    # Explicit allowlist only. Never serialize request.state or graph inputs.
    trace = getattr(request.state, "retrieval", None)
    if trace is None:
        return ""
    chat = getattr(request.state, "chat_trace", None)
    context = ""
    if chat is not None:
        context = (
            f" packing={chat.packing} snapshot={chat.snapshot}"
            f" context_groups={chat.groups} context_chunks={chat.chunks}"
            f" context_bytes={chat.input_bytes}"
        )
    paths = ",".join(request.state.scan_paths) or "none"
    return (
        f" outcome={getattr(request.state, 'outcome', 'unfinished')}"
        f" retrieval_ms={trace.elapsed_ms:.1f} scan={paths}"
        f" lexical_routes={trace.lexical_routes} vector_routes={trace.vector_routes}"
        f" short_routes={trace.short_routes} lexical_hits={trace.lexical_hits}"
        f" vector_hits={trace.vector_hits} fused_hits={trace.fused_hits}"
        f" distinct_passages={trace.distinct_passages}"
        f" rerank={trace.rerank}{context}"
    )


class RequestBudget:
    """Per-worker sliding window. A full registry never evicts a live quota."""

    def __init__(self) -> None:
        self.windows: OrderedDict[str, deque[float]] = OrderedDict()

    def retry_after(self, user: str) -> int:
        now = monotonic()
        while self.windows and next(iter(self.windows.values()))[-1] <= now - 60:
            self.windows.popitem(last=False)
        if user not in self.windows and len(self.windows) >= 10000:
            return 60
        times = self.windows.setdefault(user, deque())
        while times and times[0] <= now - 60:
            times.popleft()
        if len(times) >= settings.api_requests_per_minute:
            return max(1, math.ceil(times[0] + 60 - now))
        times.append(now)
        self.windows.move_to_end(user)
        return 0


class GatewayBoundary:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.budget = RequestBudget()

    def _authorize(self, request: Request):
        headers = request.headers
        client = request.client
        try:
            peer = ip_address(client.host) if client else None
        except ValueError:
            peer = None
        if (
            peer is None
            or not any(peer in net for net in settings.trusted_gateways)
            or "forwarded" in headers
            or "x-forwarded-for" in headers
        ):
            return problem(403, "untrusted_gateway", request.state.request_id)
        values = headers.getlist("x-authenticated-user")
        if len(values) != 1 or not re.fullmatch(r"[A-Za-z0-9._:@-]{1,128}", values[0]):
            return problem(401, "missing_identity", request.state.request_id)
        request.state.user_id = values[0]
        wait = self.budget.retry_after(values[0])
        if wait:
            return problem(
                429,
                "rate_limited",
                request.state.request_id,
                **{"Retry-After": str(wait)},
            )
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope, receive)
        request_id = request.state.request_id = uuid4().hex
        start = monotonic()
        status = 0

        async def respond(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers["Cache-Control"] = "no-store"
            await send(message)

        try:
            async with asyncio.timeout(settings.api_timeout_seconds):
                if scope["method"] == "GET" and scope["path"] in ("/health", "/ready"):
                    await self.app(scope, receive, respond)
                    return
                denied = self._authorize(request)
                if denied:
                    await denied(scope, receive, respond)
                    return
                # Match Starlette's mounted path before buffering even a single byte.
                path = get_route_path(scope)
                if (
                    settings.reviewed_only
                    and scope["method"] == "POST"
                    and path.rstrip("/") == "/documents"
                ):
                    await problem(403, "review_required", request_id)(
                        scope, receive, respond
                    )
                    return
                limit = (
                    max(settings.max_upload_bytes, settings.max_binary_upload_bytes)
                    + 16384
                    if path == "/documents"
                    and request.headers.get("content-type", "")
                    .lower()
                    .startswith("multipart/form-data")
                    else 131072
                )
                # Bounded buffering covers chunked bodies and prevents multipart
                # parsing or temporary file allocation before admission.
                body = bytearray()
                async for part in request.stream():
                    if len(body) + len(part) > limit:
                        await problem(413, "payload_too_large", request_id)(
                            scope, receive, respond
                        )
                        return
                    body.extend(part)

                async def replay() -> Message:
                    nonlocal body
                    if body is None:
                        return await receive()
                    data = bytes(body)
                    body = None
                    return {"type": "http.request", "body": data, "more_body": False}

                await self.app(scope, replay, respond)
        except ClientDisconnect:
            return
        except Exception as exc:
            if status:
                raise
            # No traceback or exception text: SQL parameters can contain documents.
            failure = (
                (504, "timeout")
                if isinstance(exc, TimeoutError)
                else (500, "internal_error")
            )
            logger.error("request_id=%s error=%s", request_id, type(exc).__name__)
            await problem(*failure, request_id)(scope, receive, respond)
        finally:
            route = getattr(scope.get("route"), "path", "unmatched")
            logger.info(
                "request_id=%s route=%s status=%s duration_ms=%.1f%s",
                request_id,
                route,
                status,
                (monotonic() - start) * 1000,
                _diagnostics(request),
            )
