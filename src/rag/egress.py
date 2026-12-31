"""Authorize model data transfers independently of document read access."""

from rag.config import ModelPurpose, settings


class EgressDenied(PermissionError):
    """The deployment does not authorize this operation."""


def require_egress(purpose: ModelPurpose) -> None:
    """Check immediately before dispatch, including each embedding batch."""
    if purpose not in settings.model_egress_allowed:
        raise EgressDenied("Model egress denied")
