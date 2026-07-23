from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "LLM Injection Prevention"
    air_api_key: str = ""
    air_base_url: str = "https://llmservice.air.id/v1"
    air_model: str = "Qwen3.5-35B-A3B"
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    embedding_model: str = "nvidia/llama-nemotron-embed-vl-1b-v2:free"
    rerank_model: str = "nvidia/llama-nemotron-rerank-vl-1b-v2:free"
    database_url: str = "sqlite:///./injection_prevention.db"
    qdrant_url: str = "http://localhost:6333"
    data_dir: Path = Path("data")
    mock_providers: bool = True
    request_timeout_seconds: float = 30.0
    retrieval_top_k: int = 12
    rerank_top_n: int = 4
    max_context_pages: int = 4
    max_output_tokens: int = 500


@lru_cache
def get_settings() -> Settings:
    return Settings()

