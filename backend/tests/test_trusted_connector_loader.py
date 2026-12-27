from types import SimpleNamespace

import pytest

from app.core.connector_contracts import ConnectionCheck, ConnectorPage
from app.core.connector_sdk import (
    ConnectorManifest,
    ConnectorPlugin,
    ConnectorPluginRegistry,
    ConnectorSDKError,
    load_trusted_entrypoint_plugins,
)


class FakeConnector:
    provider = "example_crm"

    async def verify_connection(self, context):
        return ConnectionCheck(connected=True, message="ok")

    async def fetch(self, entity_type, context, *, cursor=None, limit=100):
        return ConnectorPage(records=(), has_more=False)


def _plugin():
    manifest = ConnectorManifest(
        provider="example_crm",
        display_name="Example CRM",
        category="crm",
        version="1.2.3",
        entities=("contacts",),
        auth_methods=("oauth2",),
        capabilities=("read",),
    )
    return ConnectorPlugin(manifest=manifest, factory=lambda context, credentials: FakeConnector())


def _entry_point(*, name="example_crm", distribution="example-crm", version="1.2.3", load=None):
    dist = SimpleNamespace(name=distribution, version=version)
    # EntryPoint.load() returns the package's zero-argument plugin factory.
    return SimpleNamespace(name=name, dist=dist, load=load or (lambda: _plugin))


def test_trusted_entrypoint_loader_loads_exact_admin_allowlisted_distribution_and_version():
    registry = ConnectorPluginRegistry()
    loaded = load_trusted_entrypoint_plugins(
        registry,
        "example_crm=example-crm@1.2.3",
        discovered_entry_points=(_entry_point(),),
    )
    assert loaded == ("example_crm",)
    assert registry.get_manifest("example_crm").version == "1.2.3"


@pytest.mark.parametrize(
    "allowlist,entry_point",
    [
        ("", _entry_point()),
        ("example_crm=other-package@1.2.3", _entry_point()),
        ("example_crm=example-crm@9.9.9", _entry_point()),
        ("example_crm=example-crm@1.2.3", _entry_point(name="another_plugin")),
    ],
)
def test_loader_does_not_load_unapproved_or_mismatched_entrypoints(allowlist, entry_point):
    registry = ConnectorPluginRegistry()
    load_calls = []
    candidate = _entry_point(
        name=entry_point.name,
        distribution=entry_point.dist.name,
        version=entry_point.dist.version,
        load=lambda: (lambda: load_calls.append(True) or _plugin()),
    )
    if not allowlist:
        assert load_trusted_entrypoint_plugins(registry, allowlist, discovered_entry_points=(candidate,)) == ()
    else:
        with pytest.raises(ConnectorSDKError):
            load_trusted_entrypoint_plugins(registry, allowlist, discovered_entry_points=(candidate,))
    assert load_calls == []
    assert registry.list_manifests() == ()


def test_loader_rejects_malformed_and_duplicate_allowlist_entries():
    registry = ConnectorPluginRegistry()
    with pytest.raises(ConnectorSDKError, match="provider=distribution"):
        load_trusted_entrypoint_plugins(registry, "example_crm:example-crm@1.2.3")
    with pytest.raises(ConnectorSDKError, match="Duplicate"):
        load_trusted_entrypoint_plugins(
            registry,
            "example_crm=example-crm@1.2.3;example_crm=example-crm@1.2.3",
        )


def test_loader_rejects_ambiguous_entrypoints_without_importing_them():
    registry = ConnectorPluginRegistry()
    calls = []
    candidates = (
        _entry_point(load=lambda: (lambda: calls.append("first") or _plugin())),
        _entry_point(load=lambda: (lambda: calls.append("second") or _plugin())),
    )
    with pytest.raises(ConnectorSDKError, match="exactly one"):
        load_trusted_entrypoint_plugins(
            registry,
            "example_crm=example-crm@1.2.3",
            discovered_entry_points=candidates,
        )
    assert calls == []


def test_loader_rejects_wrong_plugin_object_and_provider_identity():
    registry = ConnectorPluginRegistry()
    bad_object = _entry_point(load=lambda: (lambda: object()))
    with pytest.raises(ConnectorSDKError, match="ConnectorPlugin instance"):
        load_trusted_entrypoint_plugins(
            registry,
            "example_crm=example-crm@1.2.3",
            discovered_entry_points=(bad_object,),
        )

    other = ConnectorManifest(
        provider="another_crm",
        display_name="Another CRM",
        category="crm",
        version="1.0.0",
        entities=("contacts",),
        auth_methods=("oauth2",),
        capabilities=("read",),
    )
    mismatch = _entry_point(load=lambda: (lambda: ConnectorPlugin(other, lambda context, credentials: FakeConnector())))
    with pytest.raises(ConnectorSDKError, match="does not match"):
        load_trusted_entrypoint_plugins(
            registry,
            "example_crm=example-crm@1.2.3",
            discovered_entry_points=(mismatch,),
        )


def test_loader_requires_manifest_version_to_match_distribution_pin():
    registry = ConnectorPluginRegistry()
    manifest = ConnectorManifest(
        provider="example_crm",
        display_name="Example CRM",
        category="crm",
        version="9.9.9",
        entities=("contacts",),
        auth_methods=("oauth2",),
        capabilities=("read",),
    )
    candidate = _entry_point(
        load=lambda: (lambda: ConnectorPlugin(manifest, lambda context, credentials: FakeConnector()))
    )
    with pytest.raises(ConnectorSDKError, match="manifest version"):
        load_trusted_entrypoint_plugins(
            registry,
            "example_crm=example-crm@1.2.3",
            discovered_entry_points=(candidate,),
        )
