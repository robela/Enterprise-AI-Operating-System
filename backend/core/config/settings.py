from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, field_validator
from typing import List
import json


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Application
    app_name: str = Field("Enterprise AI OS", alias="APP_NAME")
    app_env: str = Field("development", alias="APP_ENV")
    app_debug: bool = Field(False, alias="APP_DEBUG")
    app_secret_key: str = Field(..., alias="APP_SECRET_KEY")
    app_host: str = Field("0.0.0.0", alias="APP_HOST")
    app_port: int = Field(8060, alias="APP_PORT")

    # Database
    database_url: str = Field(..., alias="DATABASE_URL")
    database_pool_size: int = Field(20, alias="DATABASE_POOL_SIZE")
    database_max_overflow: int = Field(0, alias="DATABASE_MAX_OVERFLOW")
    # Local development only: create missing tables at startup. Deployed environments set
    # this to false and run `alembic -c backend/alembic.ini upgrade head` instead.
    database_auto_create: bool = Field(True, alias="DATABASE_AUTO_CREATE")

    # Redis
    redis_url: str = Field("redis://localhost:6379/0", alias="REDIS_URL")

    # JWT
    jwt_secret_key: str = Field(..., alias="JWT_SECRET_KEY")
    jwt_algorithm: str = Field("HS256", alias="JWT_ALGORITHM")
    jwt_access_token_expire_minutes: int = Field(30, alias="JWT_ACCESS_TOKEN_EXPIRE_MINUTES")
    jwt_refresh_token_expire_days: int = Field(7, alias="JWT_REFRESH_TOKEN_EXPIRE_DAYS")

    # AI Providers
    openai_api_key: str = Field("", alias="OPENAI_API_KEY")
    openai_model: str = Field("gpt-4o", alias="OPENAI_MODEL")

    azure_openai_api_key: str = Field("", alias="AZURE_OPENAI_API_KEY")
    azure_openai_endpoint: str = Field("", alias="AZURE_OPENAI_ENDPOINT")
    azure_openai_deployment: str = Field("", alias="AZURE_OPENAI_DEPLOYMENT")

    gemini_api_key: str = Field("", alias="GEMINI_API_KEY")
    gemini_model: str = Field("gemini-2.5-flash", alias="GEMINI_MODEL")
    gemini_embedding_model: str = Field("models/gemini-embedding-001", alias="GEMINI_EMBEDDING_MODEL")
    anthropic_api_key: str = Field("", alias="ANTHROPIC_API_KEY")
    anthropic_model: str = Field("claude-3-5-sonnet-20241022", alias="ANTHROPIC_MODEL")

    ollama_base_url: str = Field("http://localhost:11434", alias="OLLAMA_BASE_URL")
    ollama_model: str = Field("llama3", alias="OLLAMA_MODEL")
    # Empty means reuse OLLAMA_MODEL for embeddings.
    ollama_embedding_model: str = Field("", alias="OLLAMA_EMBEDDING_MODEL")
    ollama_timeout_seconds: float = Field(120, alias="OLLAMA_TIMEOUT_SECONDS")
    ollama_stream_timeout_seconds: float = Field(300, alias="OLLAMA_STREAM_TIMEOUT_SECONDS")
    ollama_embed_timeout_seconds: float = Field(60, alias="OLLAMA_EMBED_TIMEOUT_SECONDS")

    ai_provider: str = Field("openai", alias="AI_PROVIDER")

    # Embeddings
    # Empty means use the same provider as AI_PROVIDER.
    embedding_provider: str = Field("", alias="EMBEDDING_PROVIDER")
    embedding_model: str = Field("text-embedding-3-small", alias="EMBEDDING_MODEL")
    embedding_dimension: int = Field(1536, alias="EMBEDDING_DIMENSION")

    # RAG
    rag_chunk_size: int = Field(512, alias="RAG_CHUNK_SIZE")
    rag_chunk_overlap: int = Field(64, alias="RAG_CHUNK_OVERLAP")
    # Upper bound per chunk, for scripts written without spaces between words.
    rag_chunk_max_chars: int = Field(5000, alias="RAG_CHUNK_MAX_CHARS")
    rag_top_k: int = Field(5, alias="RAG_TOP_K")
    rag_temperature: float = Field(0.3, alias="RAG_TEMPERATURE")
    # 0 ranks by vector similarity only; 1 ranks by keyword overlap only.
    rag_rerank_lexical_weight: float = Field(0.3, alias="RAG_RERANK_LEXICAL_WEIGHT")
    # Default reranker for tenants without their own choice: "vector" or "llm" (the chat
    # model ranks passages by meaning, in any language it supports; one extra call).
    rag_reranker: str = Field("vector", alias="RAG_RERANKER")
    # Characters of each passage sent to the LLM reranker.
    rag_rerank_max_passage_chars: int = Field(1500, alias="RAG_RERANK_MAX_PASSAGE_CHARS")
    # Rewrite follow-up questions ("how long does it take?") into standalone questions
    # using the user's earlier messages (one extra LLM call when there is history).
    rag_query_rewrite: bool = Field(True, alias="RAG_QUERY_REWRITE")
    rag_rewrite_history_turns: int = Field(6, alias="RAG_REWRITE_HISTORY_TURNS")

    # Workflow follow-up questions. How the approved workflow for a question is chosen:
    # "llm" (shortlist by similarity, then the chat model picks one or none; one extra
    # LLM call) or "fields" (the workflow whose required fields best match the details
    # given; no LLM call, but some workflow is always chosen).
    workflow_selection_mode: str = Field("llm", alias="WORKFLOW_SELECTION_MODE")
    workflow_shortlist_size: int = Field(8, alias="WORKFLOW_SHORTLIST_SIZE")

    # LLM call resilience (all providers): per-call timeout and retries for temporary
    # failures only (timeouts, rate limits, 5xx).
    llm_timeout_seconds: float = Field(120, alias="LLM_TIMEOUT_SECONDS")
    llm_max_retries: int = Field(2, alias="LLM_MAX_RETRIES")
    llm_retry_base_delay_seconds: float = Field(1.0, alias="LLM_RETRY_BASE_DELAY_SECONDS")

    # Multilingual
    # Detect the question's language and translate it to English for retrieval
    # (one extra LLM call per question).
    multilingual_query_analysis: bool = Field(True, alias="MULTILINGUAL_QUERY_ANALYSIS")
    # Languages offered to the frontend (ISO codes, comma-separated or JSON list).
    supported_languages: List[str] = Field(
        default=["en", "am", "om"], alias="SUPPORTED_LANGUAGES"
    )

    # Vector Store
    vector_store: str = Field("pgvector", alias="VECTOR_STORE")
    qdrant_url: str = Field("http://localhost:6333", alias="QDRANT_URL")
    qdrant_api_key: str = Field("", alias="QDRANT_API_KEY")

    # Elasticsearch
    elasticsearch_url: str = Field("http://localhost:9200", alias="ELASTICSEARCH_URL")
    elasticsearch_index_prefix: str = Field("enterprise_ai", alias="ELASTICSEARCH_INDEX_PREFIX")

    # Messaging
    messaging_backend: str = Field("kafka", alias="MESSAGING_BACKEND")
    kafka_bootstrap_servers: str = Field("localhost:9092", alias="KAFKA_BOOTSTRAP_SERVERS")
    rabbitmq_url: str = Field("amqp://guest:guest@localhost:5672/", alias="RABBITMQ_URL")

    # Storage
    storage_backend: str = Field("s3", alias="STORAGE_BACKEND")
    local_storage_path: str = Field("./.data/storage", alias="LOCAL_STORAGE_PATH")
    aws_access_key_id: str = Field("", alias="AWS_ACCESS_KEY_ID")
    aws_secret_access_key: str = Field("", alias="AWS_SECRET_ACCESS_KEY")
    aws_region: str = Field("us-east-1", alias="AWS_REGION")
    aws_s3_bucket: str = Field("enterprise-ai-documents", alias="AWS_S3_BUCKET")
    # GCS (used when STORAGE_BACKEND=gcs)
    gcs_project_id: str = Field("", alias="GCS_PROJECT_ID")
    gcs_bucket: str = Field("enterprise-ai-documents", alias="GCS_BUCKET")
    # Leave empty on Cloud Run — ADC is injected automatically.
    # Set to a JSON service-account key string only for local dev.
    gcs_credentials_json: str = Field("", alias="GCS_CREDENTIALS_JSON")

    # Observability
    otel_exporter_otlp_endpoint: str = Field("", alias="OTEL_EXPORTER_OTLP_ENDPOINT")
    otel_service_name: str = Field("enterprise-ai-os", alias="OTEL_SERVICE_NAME")
    log_level: str = Field("INFO", alias="LOG_LEVEL")
    log_format: str = Field("json", alias="LOG_FORMAT")

    # Multi-tenancy
    default_tenant_id: str = Field("default", alias="DEFAULT_TENANT_ID")
    tenant_isolation_strategy: str = Field("shared_schema", alias="TENANT_ISOLATION_STRATEGY")

    # CORS
    cors_origins: List[str] = Field(
        default=["http://localhost:3000"], alias="CORS_ORIGINS"
    )

    @field_validator("cors_origins", "supported_languages", mode="before")
    @classmethod
    def parse_cors_origins(cls, value):
        if isinstance(value, list):
            return value
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in raw.split(",") if item.strip()]
        return value

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value):
        if not isinstance(value, str):
            return value

        raw = value.strip()
        if raw.startswith("postgres://"):
            return "postgresql+asyncpg://" + raw[len("postgres://"):]
        if raw.startswith("postgresql://") and "+" not in raw.split("://", 1)[0]:
            return "postgresql+asyncpg://" + raw[len("postgresql://"):]
        return raw

    # Email
    smtp_host: str = Field("smtp.gmail.com", alias="SMTP_HOST")
    smtp_port: int = Field(587, alias="SMTP_PORT")
    smtp_user: str = Field("", alias="SMTP_USER")
    smtp_password: str = Field("", alias="SMTP_PASSWORD")
    email_from: str = Field("noreply@enterprise-ai.com", alias="EMAIL_FROM")


settings = Settings()
