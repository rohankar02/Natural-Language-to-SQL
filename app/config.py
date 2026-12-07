from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "sqlite:///./food_delivery.db"
    readonly_database_url: str = "sqlite:///./food_delivery.db"
    audit_database_url: str = "sqlite:///./audit_eval.db"

    llm_provider: str = "mock"  # "openai" | "mock"
    llm_model: str = "gpt-4o-mini"
    openai_api_key: str | None = None

    sql_dialect: str = "postgres"
    max_rows: int = 500
    statement_timeout_ms: int = 5000
    max_retries: int = 2


@lru_cache
def get_settings() -> Settings:
    return Settings()
