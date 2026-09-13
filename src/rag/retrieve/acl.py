from __future__ import annotations
from rag.models.document import Document

def visible_clause(user_id: str):
    return Document.owner_id == user_id

