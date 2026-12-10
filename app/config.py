from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field
from typing import Any, Literal


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # AI Model
    ai_base_url: str = "https://api.openai.com/v1"
    ai_api_key: str = ""
    ai_model: str = "gpt-4o-mini"
    ai_temperature: float = 0.3
    ai_reasoning_format: Literal["auto", "openai", "deepseek", "none"] = "auto"
    ai_reasoning_effort: Literal["default", "none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"] = "high"
    ai_thinking: Literal["auto", "enabled", "disabled"] = "auto"
    ai_token_parameter: Literal["auto", "max_tokens", "max_completion_tokens"] = "auto"
    ai_temperature_mode: Literal["auto", "always", "never"] = "auto"
    ai_extra_body: dict[str, Any] = Field(default_factory=dict)
    ai_max_tokens: int = 500
    ai_max_tokens_deep: int = Field(4096, ge=256, le=32768)
    ai_timeout: int = Field(60, ge=1, le=240)
    ai_max_retries: int = Field(3, ge=1, le=5)
    query_timeout: int = Field(240, ge=1, le=600)

    # Web Search
    web_search: bool = True
    web_search_timeout: int = Field(15, ge=1, le=60)

    # Server
    server_host: str = "0.0.0.0"
    server_port: int = 5000

    # Database
    database_path: str = "./data/questions.db"

    # Authentication (empty = no auth required)
    auth_token: str = ""

    # Debug
    debug: bool = False


settings = Settings()
