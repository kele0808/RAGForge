from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    IPvAnyNetwork,
    PositiveInt,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

EmbeddingPurpose = Literal["document_embedding", "query_embedding", "evaluation"]
ModelPurpose = Literal[EmbeddingPurpose, "history_rewrite", "answer_generation"]


Rate = Annotated[
    Decimal, Field(ge=0, max_digits=12, decimal_places=6, allow_inf_nan=False)
]


class ModelPrice(BaseModel):
    """Deployment-approved USD rates per million tokens for one model."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    version: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,48}$")
    input_usd: Rate
    cached_usd: Rate | None = None
    output_usd: Rate | None = None


class Settings(BaseSettings):
    model_prices: dict[str, ModelPrice] = Field(default_factory=dict)
    model_egress_allowed: frozenset[ModelPurpose] = frozenset()
    openai_api_key: str = ""
    embedding_model: str = "text-embedding-3-small"
    embedding_dim: int = 1536
    database_url: str = "postgresql+asyncpg://rag:rag@localhost:5432/ragforge"

    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", hide_input_in_errors=True
    )
    chat_model: str = "gpt-4o-mini"

    department_sharing_enabled: bool = False
    ingestion_bucket: str = Field(
        default="", pattern=r"^(?:[a-z0-9][a-z0-9.-]{1,61}[a-z0-9])?$"
    )
    ingestion_mode: Literal["auto", "reviewed", "mixed"] = "auto"
    policy_lookup_enabled: bool = False
    financial_disclosure_scopes: frozenset[UUID] = frozenset()
    shipping_catalog_scopes: dict[
        UUID, Annotated[str, Field(pattern=r"^[A-Z]{2}$")]
    ] = Field(default_factory=dict)
    han_bigram_enabled: bool = False
    han_definition_terms_enabled: bool = False
    vector_scan_timeout_ms: int = Field(default=0, ge=0, le=30000)
    vector_exact_limit: int = Field(default=0, ge=0, le=4096)
    hnsw_max_scan_tuples: int = Field(default=5000, ge=1, le=100000)

    rerank_model: str = "BAAI/bge-reranker-base"
    rerank_candidates: PositiveInt = 50
    rerank_reuse_exact_scores: bool = True
    rerank_timeout_seconds: float = Field(default=2.0, gt=0, allow_inf_nan=False)
    rerank_max_concurrency: PositiveInt = 2

    rewrite_timeout_seconds: float = Field(default=5.0, gt=0, allow_inf_nan=False)
    rag_timeout_seconds: float = Field(default=30.0, gt=0, allow_inf_nan=False)
    context_max_bytes: PositiveInt = 32768
    context_repack_targets: bool = True
    semantic_chunking: bool = False
    semantic_max_units: int = Field(default=128, ge=2, le=512)
    semantic_max_chars: int = Field(default=16384, ge=1, le=65536)
    semantic_min_chars: int = Field(default=200, ge=1, le=1200)
    semantic_distance: float = Field(default=0.35, gt=0, le=2)

    max_upload_bytes: PositiveInt = 256 * 1024
    max_binary_upload_bytes: PositiveInt = 5 * 1024 * 1024
    max_pdf_pages: PositiveInt = 100
    parser_timeout_seconds: float = Field(default=10, gt=0, allow_inf_nan=False)
    trusted_gateways: list[IPvAnyNetwork] = Field(default_factory=list)
    api_requests_per_minute: PositiveInt = 60
    api_timeout_seconds: float = Field(default=45.0, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_ingestion(self) -> Self:
        if self.ingestion_mode != "auto" and not self.ingestion_bucket:
            raise ValueError("Explicit ingestion modes require INGESTION_BUCKET")
        return self

    @model_validator(mode="after")
    def validate_manifest_scopes(self) -> Self:
        if not self.financial_disclosure_scopes.isdisjoint(
            self.shipping_catalog_scopes
        ):
            raise ValueError("Finance and shipping require distinct scopes")
        return self

    @property
    def reviewed_only(self) -> bool:
        """Pin reviewed in deployments where losing the bucket must stop startup."""
        return self.ingestion_mode == "reviewed" or (
            bool(self.ingestion_bucket) and self.ingestion_mode != "mixed"
        )


settings = Settings()
