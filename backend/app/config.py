from functools import lru_cache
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
    # SECRET_ENCRYPTION_KEY must be base64 encoding of 32 random bytes.
    secret_store_backend: str = "disabled"
    secret_store_directory: str = str(Path.home() / ".nexafab-synccore" / "secrets")
    secret_encryption_key: str | None = None

    # Shopify's shared connector credentials and write kill switch.
    shopify_shop_domain: str | None = None
    shopify_api_version: str = "2026-10"
    shopify_client_id: str | None = None
    shopify_client_secret: str | None = None
    shopify_write_enabled: bool = Field(
        default=False,
        validation_alias=AliasChoices("SHOPIFY_WRITE_ENABLED", "shopify_write_enabled"),
    )

    # SAP public Business Accelerator Hub sandbox is read-only by design.
    sap_sandbox_base_url: str = "https://sandbox.api.sap.com/s4hanacloud"
    sap_api_key: str | None = None

    zoho_accounts_base_url: str = "https://accounts.zoho.eu"
    zoho_api_base_url: str = "https://www.zohoapis.eu/inventory/v1"
    zoho_client_id: str | None = None
    zoho_client_secret: str | None = None
    zoho_refresh_token: str | None = None
    zoho_organization_id: str | None = None

    request_timeout_seconds: float = 30.0

    # Generic REST is disabled unless operators explicitly allow exact public API hostnames.
    # Comma-separated; never use '*' or URL paths here.
    generic_rest_allowed_hosts_csv: str = Field(
        default="",
        validation_alias=AliasChoices(
            "SYNCCORE_GENERIC_REST_ALLOWED_HOSTS",
            "generic_rest_allowed_hosts_csv",
        ),
    )

    model_config = SettingsConfigDict(
        env_file=str(Path.home() / ".nexafab-synccore" / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    @property
    def shopify_is_configured(self) -> bool:
        return all([self.shopify_shop_domain, self.shopify_client_id, self.shopify_client_secret])

    @property
    def sap_is_configured(self) -> bool:
        return bool(self.sap_api_key)

    @property
    def zoho_is_configured(self) -> bool:
        return all([self.zoho_client_id, self.zoho_client_secret, self.zoho_refresh_token, self.zoho_organization_id])


@lru_cache
def get_settings() -> Settings:
    return Settings()
