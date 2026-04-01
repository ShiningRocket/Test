"""Application settings — loaded from Backend/.env. No database required."""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _env_file() -> Path:
    return Path(__file__).resolve().parent.parent / ".env"


class Settings(BaseSettings):
    # OpenAI — leave blank to run in deterministic-only mode
    openai_api_key: str = Field(default="")
    openai_model: str = Field(default="gpt-4o-mini")

    # Max characters sent to the LLM per call.
    # Documents longer than this are chunked; each chunk is processed independently.
    openai_chunk_chars: int = Field(default=30_000)

    # File storage
    upload_dir: str = "./data/uploads"
    registry_dir: str = "./data/registry"

    # Server
    backend_host: str = "localhost"
    backend_port: int = 8000

    model_config = SettingsConfigDict(
        env_file=_env_file(),
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
