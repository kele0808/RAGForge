"""Preserve the deployed ASGI target rag.main:app."""

from rag.api.app import app, create_app

__all__ = ["app", "create_app"]
