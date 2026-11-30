import json

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "SentinelAI"
    allowed_origins_value: str = Field(
        default="http://localhost:3000,http://127.0.0.1:3000",
        validation_alias="ALLOWED_ORIGINS",
    )

    @property
    def allowed_origins(self) -> list[str]:
        stripped = self.allowed_origins_value.strip()
        if not stripped:
            return []
        if stripped.startswith("["):
            parsed = json.loads(stripped)
            if not isinstance(parsed, list):
                raise ValueError("ALLOWED_ORIGINS JSON value must be a list")
            return [str(origin).strip() for origin in parsed if str(origin).strip()]
        return [origin.strip() for origin in stripped.split(",") if origin.strip()]

    database_url: str = "sqlite:///./sentinel.db"
    gnews_api_key: str | None = None
    news_api_key: str | None = None
    # ReliefWeb only serves pre-approved app names; request one at
    # https://apidoc.reliefweb.int/parameters#appname. Unset means the feed is
    # skipped and shown as disabled, rather than failing with 403 on every sync.
    reliefweb_appname: str | None = None

    # Shared secret guarding ingestion and reindex endpoints. Unset means those
    # endpoints are disabled rather than public.
    sentinel_admin_key: str | None = None
    admin_key_env: str = "SENTINEL_ADMIN_KEY"

    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dimensions: int = 384
    # Model files are downloaded here at build time (scripts/prefetch_model.py) so
    # they are baked into the deploy image. Render's free tier discards files written
    # at runtime on every spin-down, which would mean re-downloading on each cold start.
    embedding_cache_dir: str = "./.model_cache"
    # Peak memory grows with the batch: embedding the 201 live chunks added 1,028 MB
    # in batches of 64 (a re-index that killed the 512 MB free server) and 3,875 MB
    # in one batch, as a large feed sync would, against 32 MB in batches of 2. ONNX
    # Runtime's memory arena also kept its peak after every call, leaving the server
    # at 300-400 MB between syncs; without it, memory falls back once a batch is done.
    # Neither changes the vectors.
    embedding_batch_size: int = 2
    embedding_memory_arena: bool = False
    use_openai_embeddings: bool = False
    openai_api_key: str | None = None
    openai_embedding_model: str = "text-embedding-3-small"
    openai_chat_model: str = "gpt-4o-mini"

    # The language model behind the agents and chat answers: any OpenAI-compatible
    # endpoint. The defaults are Groq's free plan, which needs no credit card;
    # its openai/gpt-oss-120b allows 1,000 requests and 200,000 tokens a day.
    llm_api_key: str | None = None
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_model: str = "openai/gpt-oss-120b"
    # Kept under the free plan's 200,000 tokens a day, with room to spare, so the
    # app never needs a paid plan: past it, agents fall back to template text.
    llm_daily_token_budget: int = 150_000
    llm_max_output_tokens: int = 700
    # gpt-oss models reason before answering, and reasoning tokens count against
    # the budget; "low" keeps that short. Empty to leave it to the provider.
    llm_reasoning_effort: str | None = "low"

    rag_top_k: int = 4
    # Vector search always returns its k nearest neighbours, however unrelated.
    # Chunks below this cosine similarity are discarded so an off-topic question
    # gets "nothing found" rather than four irrelevant citations.
    # Calibrated on live data (Oct 2026, bge-small-en-v1.5, 160 chunks): 8 on-topic
    # queries scored 0.638-0.775 top-1; 8 off-topic scored 0.455-0.666. 0.60 kept
    # all on-topic and rejected 7/8 off-topic; the one leak ("stock market prices")
    # matched a genuine business story in the feed. Revisit with a labelled eval set.
    rag_min_similarity: float = 0.60
    rag_chunk_chars: int = 900
    rag_chunk_overlap_chars: int = 150
    vector_rag_enabled: bool = True
    index_ingested_sources: bool = True

    # After a sync, incidents at or above this severity that have never been
    # investigated are investigated without being asked. A monitoring tool that
    # waits for someone to click Investigate on each incident does not scale, and
    # the ones worth reading are exactly the ones nobody has opened. Capped per
    # sync because each investigation costs model calls: at roughly 4,000 tokens
    # the daily budget is about 37 of them.
    # How often POST /api/monitor/tick actually syncs. The scheduler calls it more
    # often than this (every 10 minutes keeps the free server from sleeping, so
    # it answers inside a scheduler's timeout); calls in between return at once.
    sync_interval_minutes: int = 30

    auto_investigate: bool = True
    auto_investigate_min_severity: str = "medium"
    auto_investigate_max_per_sync: int = 3

    # Alerting. Medium is the floor because the severity bands come from death
    # tolls: medium means a report of 1-99 deaths, which warrants a person
    # looking. An alert is raised once per incident per band, so escalation
    # alerts again and re-reporting does not.
    alerts_enabled: bool = True
    alert_min_severity: str = "medium"
    alert_max_per_sync: int = 10
    # Where a raised alert is sent. Any endpoint that accepts a JSON POST: a chat
    # webhook, an automation, another service. Unset means alerts are still
    # raised and shown, just not delivered anywhere.
    alert_webhook_url: str | None = None
    alert_webhook_timeout_seconds: float = 10.0

    # extra="ignore": older .env files still carry QDRANT_* keys from before the
    # pgvector migration; with the default "forbid" those would crash startup.
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


settings = Settings()
