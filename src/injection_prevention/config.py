from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "LLM Injection Prevention"
    air_api_key: str = ""
    air_base_url: str = "https://llmservice.air.id/v1"
    air_model: str = "Qwen3.5-35B-A3B"
    llm_fallback_enabled: bool = True
    llm_fallback_model: str = "qwen/qwen3.5-35b-a3b"
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    embedding_model: str = "nvidia/llama-nemotron-embed-vl-1b-v2:free"
    rerank_model: str = "nvidia/llama-nemotron-rerank-vl-1b-v2:free"
    database_url: str = "sqlite:///./injection_prevention.db"
    qdrant_url: str = "http://localhost:6333"
    qdrant_collection: str = "annual_report_pages"
    data_dir: Path = Path("data")
    mock_providers: bool = True
    request_timeout_seconds: float = 30.0
    llm_fallback_timeout_seconds: float = 90.0
    retrieval_top_k: int = 20
    retrieval_candidates: int = 60
    rerank_top_n: int = 8
    max_context_pages: int = 8
    watcher_interval_seconds: float = 5.0
    embedding_batch_size: int = 32
    max_embedding_chars: int = 16_000
    air_multimodal_enabled: bool = True
    max_context_images: int = 4
    max_output_tokens: int = 500
    api_key: str = ""
    llm_check_enabled: bool = True
    llm_check_provider: str = "air"
    llm_check_model: str = ""
    llm_check_max_tokens: int = 150
    llm_check_timeout_seconds: float = 15.0
    max_upload_bytes: int = 300_000_000


@lru_cache
def get_settings() -> Settings:
    return Settings()
