"""Issue a policy through the same SQL contract as a publisher."""

import json
from uuid import uuid4

from sqlalchemy import text

ISSUE = text(
    "SELECT public.issue_policy(:scope,:baseline,:key,CAST(:entries AS jsonb),:reason)"
)


def term(doc, start="2026-01-01", end=None):
    return dict(doc, start=start, end=end)


async def issue(session, scope, baseline, entries, key=None):
    async with session.begin():
        return await session.scalar(
            ISSUE,
            {
                "scope": scope,
                "baseline": baseline,
                "entries": json.dumps(entries),
                "key": key or uuid4(),
                "reason": "Approved schedule",
            },
        )


def query(scope, day="2026-07-18"):
    return {"scope_id": str(scope), "business_date": day}
