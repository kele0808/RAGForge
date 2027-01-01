"""A matching text layer cannot establish completeness of a rendered document."""

from datetime import date
from uuid import uuid4

import pytest

from rag.retrieve.policy import PolicyEvidence, PolicyQuote
from rag.retrieve.shipping import prohibitions


@pytest.mark.parametrize("source", ["catalog.pdf", "catalog.docx", "catalog.md.pdf"])
def test_reject_non_markdown_manifest(source):
    scope = uuid4()
    day = date(2026, 7, 1)
    quote = PolicyQuote(uuid4(), None, 0, f"配送目录/v1 {scope} JP 1\nAX-01 JP 禁运")
    policy = PolicyEvidence(scope, day, 1, day, None, uuid4(), source, [quote])
    assert prohibitions(policy, "JP", set()) is None
