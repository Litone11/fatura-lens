"""Application settings, read from environment variables (and ``.env`` in development)."""

from __future__ import annotations

import functools
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

Effort = Literal["low", "medium", "high", "xhigh", "max"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore")

    # Infrastructure
    database_url: str = "postgresql+psycopg://fatura:fatura@localhost:5432/fatura"
    redis_url: str = "redis://localhost:6379/0"
    storage_dir: Path = Path("storage")
    queue_name: str = "invoices"

    # LLM extraction
    llm_provider: Literal["anthropic", "local", "fake"] = "anthropic"
    llm_model: str = "claude-opus-5-5"
    llm_effort: Effort = "medium"
    llm_max_retries: int = 2
    llm_max_tokens: int = 16000
    llm_input: Literal["text", "text+image"] = "text+image"
    llm_max_pages: int = 3
    anthropic_api_key: SecretStr | None = None
    # Local provider: Ollama (native API) or any OpenAI-compatible server (mlx_lm.server,
    # llama.cpp, LM Studio, vLLM). LLM_MODEL names the local model.
    local_llm_url: str = "http://localhost:11434"
    local_llm_api: Literal["ollama", "openai"] = "ollama"
    local_llm_timeout: float = 300.0
    local_llm_num_ctx: int = 8192
    # constrained  = JSON schema enforced by the server (base models on Ollama)
    # schema_prompt = schema written in the prompt, free decoding
    # plain        = short prompt only (fine-tuned models, fastest)
    local_llm_mode: Literal["constrained", "schema_prompt", "plain"] = "constrained"
    # Fake provider (offline): reads synthetic ground truth, optionally perturbed
    fake_ground_truth_dir: Path = Path("data/synthetic")
    fake_error_rate: float = 0.0

    # Validation / reference data
    validation_config: Path = Path("config/validation.yaml")
    vat_rates_config: Path = Path("config/vat_rates.yaml")
    llm_pricing_config: Path = Path("config/llm_pricing.yaml")

    # API / website
    api_key: SecretStr | None = None
    max_upload_mb: int = 20
    # Signs the website session cookie. Unset: a random key per process (dev only:
    # everyone is logged out on restart).
    secret_key: SecretStr | None = None
    session_https_only: bool = False
    session_max_age_hours: int = 12

    # ERP webhook
    webhook_url: str | None = None
    webhook_secret: SecretStr | None = None


@functools.cache
def get_settings() -> Settings:
    return Settings()
