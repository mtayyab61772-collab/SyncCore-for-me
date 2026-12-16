[Reading 61 lines from start (total: 61 lines, 0 remaining)]

import pytest
from pydantic import ValidationError

from app.api.workspaces import ConnectionCreate, WorkspaceCreate


def test_workspace_name_is_trimmed():
    workspace = WorkspaceCreate(name="  Acme Operations  ", slug="acme-operations")
    assert workspace.name == "Acme Operations"


@pytest.mark.parametrize("name", ["  ", " A "])
def test_workspace_name_rejects_blank_or_single_character(name):
    with pytest.raises(ValidationError):
        WorkspaceCreate(name=name, slug="acme-operations")


def test_connection_metadata_is_normalized():
    connection = ConnectionCreate(
        provider=" Shopify ",
        external_account_id=" store-001 ",
        display_name=" Main Store ",
        configuration={"region": "eu-west"},
    )
    assert connection.provider == "shopify"
    assert connection.external_account_id == "store-001"
    assert connection.display_name == "Main Store"


def test_connection_rejects_blank_external_account_id():
    with pytest.raises(ValidationError):
        ConnectionCreate(provider="shopify", external_account_id="   ")


@pytest.mark.parametrize(
    "configuration",
    [
        {"api_key": "sensitive"},
        {"apiKey": "sensitive"},
        {"privateKey": "sensitive"},
        {"Authorization": "Bearer sensitive"},
        {"nested": {"refresh-token": "sensitive"}},
        {"items": [{"clientSecret": "sensitive"}]},
    ],
)
def test_connection_rejects_secret_like_keys_recursively(configuration):
    with pytest.raises(ValidationError):
        ConnectionCreate(
            provider="shopify",
            external_account_id="store-001",
            configuration=configuration,
        )


def test_connection_allows_non_secret_configuration():
    connection = ConnectionCreate(
        provider="shopify",
        external_account_id="store-001",
        configuration={"region": "eu-west", "api_version": "2026-10"},
    )
    assert connection.configuration == {"region": "eu-west", "api_version": "2026-10"}
