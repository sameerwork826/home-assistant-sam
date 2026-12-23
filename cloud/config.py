"""
Configuration management for the Cloud Command Broker.
"""

from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, field_validator


_DEVELOPMENT_AGENT_TOKENS = {
    "development-secret-token",
    "change-this-to-a-very-strong-random-token-min-32-chars",
    "your-secure-token-here",
}
_DEVELOPMENT_DASHBOARD_PASSWORDS = {
    "admin",
    "change-this-secure-password",
}


class CloudConfig(BaseSettings):
    """Runtime configuration for Cloud Command Broker and Alexa Endpoint."""

    broker_host: str = Field(default="0.0.0.0", alias="BROKER_HOST")
    broker_port: int = Field(default=8000, alias="BROKER_PORT")
    agent_auth_token: str = Field(
        min_length=32, alias="AGENT_AUTH_TOKEN", repr=False
    )
    alexa_skill_id: str = Field(min_length=1, alias="ALEXA_SKILL_ID")
    alexa_verify_signature: bool = Field(default=True, alias="ALEXA_VERIFY_SIGNATURE")
    database_url: str = Field(default="sqlite:///./command_broker.db", alias="DATABASE_URL")
    command_ttl_seconds: int = Field(default=30, alias="COMMAND_TTL_SECONDS")
    max_queue_size: int = Field(default=50, alias="MAX_QUEUE_SIZE")
    rate_limit_per_minute: int = Field(default=120, alias="RATE_LIMIT_PER_MINUTE")
    dashboard_username: str = Field(min_length=1, alias="DASHBOARD_USERNAME")
    dashboard_password: str = Field(
        min_length=16, alias="DASHBOARD_PASSWORD", repr=False
    )

    @field_validator("agent_auth_token")
    @classmethod
    def validate_agent_auth_token(cls, value: str) -> str:
        try:
            value.encode("ascii")
        except UnicodeEncodeError:
            raise ValueError("AGENT_AUTH_TOKEN must contain only ASCII characters")
        if value.casefold() in _DEVELOPMENT_AGENT_TOKENS or len(set(value)) < 8:
            raise ValueError(
                "AGENT_AUTH_TOKEN must be a non-default secret with adequate character diversity"
            )
        return value

    @field_validator("alexa_skill_id")
    @classmethod
    def validate_alexa_skill_id(cls, value: str) -> str:
        value = value.strip()
        if not value or value.casefold() == "amzn1.ask.skill.your_skill_id_here":
            raise ValueError("ALEXA_SKILL_ID must be the configured Alexa Skill ID")
        return value

    @field_validator("alexa_verify_signature")
    @classmethod
    def require_alexa_signature_verification(cls, value: bool) -> bool:
        if not value:
            raise ValueError("ALEXA_VERIFY_SIGNATURE must be true")
        return value

    @field_validator("dashboard_username")
    @classmethod
    def validate_dashboard_username(cls, value: str) -> str:
        value = value.strip()
        if not value or value.casefold() == "admin":
            raise ValueError("DASHBOARD_USERNAME must be explicitly set and not use 'admin'")
        return value

    @field_validator("dashboard_password")
    @classmethod
    def validate_dashboard_password(cls, value: str) -> str:
        if (
            not value.strip()
            or len(set(value)) < 8
            or value.casefold() in _DEVELOPMENT_DASHBOARD_PASSWORDS
        ):
            raise ValueError(
                "DASHBOARD_PASSWORD must be non-default with adequate character diversity"
            )
        return value

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
        validate_default=True,
    )


_config_instance: Optional[CloudConfig] = None


def get_cloud_config() -> CloudConfig:
    global _config_instance
    if _config_instance is None:
        _config_instance = CloudConfig()
    return _config_instance
