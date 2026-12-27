from pathlib import Path
from typing import Annotated

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = "development"
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    cors_origins: Annotated[list[str], Field(default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"])]
    database_url: str | None = None
    rabbitmq_url: str | None = None
    auto_create_db_tables: bool = False

    # Workspace API authentication; tokens are issued by a trusted external IdP.
    auth_jwt_secret: str | None = None
    auth_jwt_issuer: str | None = None
    auth_jwt_audience: str | None = None

    # Connector credential storage is disabled until explicitly configured.
    secret_store_backend: str = "disabled"
    secret_store_directory: str = str(Path.home() / ".nexafab-synccore" / "secrets")
    secret_encryption_key: str | None = None

    request_timeout_seconds: float = 30.0

    # Generic REST is disabled unless operators explicitly allow exact public API hostnames.
    generic_rest_allowed_hosts_csv: str = Field(
        default="",
        validation_alias=AliasChoices("SYNCCORE_GENERIC_REST_ALLOWED_HOSTS", "generic_rest_allowed_hosts_csv"),
    )

    # Exact installed distribution pins; format: provider=distribution@version;...
    # This is deployment-admin configuration, never workspace/user input.
    trusted_connector_plugins_csv: str = Field(
        default="",
        validation_alias=AliasChoices("SYNCCORE_TRUSTED_CONNECTOR_PLUGINS", "trusted_connector_plugins_csv"),
    )

    model_config = SettingsConfigDict(
        env_file=str(Path.home() / ".nexafab-synccore" / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )


from functools import lru_cache


@lru_cache
def get_settings() -> Settings:
    return Settings()
