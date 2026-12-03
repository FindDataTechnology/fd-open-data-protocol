"""Provider-plane declarations: placement, credential, and data/process kind.

Covers the protocol half of change ``unify-data-provider-plane`` (tasks 1.1-1.3):
old manifests keep loading with defaults, the new fields are readable by a
dispatcher, and a process manifest carries addressable capability nodes.
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from fd_open_data_protocol.loader import load_catalog
from fd_open_data_protocol.schema import CapabilitySpec, DatasourceManifest


def _data_manifest(**extra):
    return {"name": "s", "label": "S", "functions": [{"command": "f", "columns": []}], **extra}


def _process_manifest(**extra):
    return {
        "name": "erp",
        "label": "ERP",
        "provider_kind": "process",
        "capabilities": [{"external_key": "crm.contact.create", "required_scopes": ["crm.write"]}],
        **extra,
    }


# --- 1.1 placement + credential ------------------------------------------------


def test_old_manifest_keeps_loading_with_defaults():
    m = load_catalog(_data_manifest())
    assert m.placement == "cloud"
    assert m.credential == "hub"
    assert m.provider_kind == "data"


def test_manifest_declares_edge_and_user_credential():
    m = load_catalog(_data_manifest(placement="edge", credential="user"))
    assert (m.placement, m.credential) == ("edge", "user")
    assert not m.routes_to_capability_projection()


@pytest.mark.parametrize("field,bad", [("placement", "on-prem"), ("credential", "tenant")])
def test_unknown_declarations_are_rejected(field, bad):
    with pytest.raises(ValidationError):
        load_catalog(_data_manifest(**{field: bad}))


# --- 1.2 data / process / both -------------------------------------------------#


def test_process_manifest_is_recognized_and_routed():
    m = load_catalog(_process_manifest())
    assert m.provider_kind == "process"
    assert m.routes_to_capability_projection()
    assert m.capabilities[0].external_key == "crm.contact.create"


def test_both_manifest_keeps_both_faces():
    m = load_catalog(_process_manifest(
        provider_kind="both",
        functions=[{"command": "f", "columns": []}],
    ))
    assert m.routes_to_capability_projection()
    assert m.functions and m.capabilities


def test_kind_must_carry_its_face():
    with pytest.raises(ValidationError):
        load_catalog({"name": "p", "label": "P", "provider_kind": "process"})
    # A data manifest with zero functions still loads (old catalogs).
    assert load_catalog({"name": "d", "label": "D", "provider_kind": "data"}).functions == []


# --- 1.3 capability node declaration shape -------------------------------------


def test_capability_declaration_shape():
    cap = CapabilitySpec(
        external_key="crm.contact.create",
        description="Create a contact",
        parameters=[{"name": "email", "type": "str", "required": True}],
        returns="contact id",
        required_scopes=["crm.write"],
    )
    assert cap.parameters[0].required is True
    assert cap.required_scopes == ["crm.write"]


def test_capability_key_and_scopes_are_clean():
    with pytest.raises(ValidationError):
        CapabilitySpec(external_key="  ")
    cap = CapabilitySpec(external_key="x", required_scopes=[" crm.read ", "", "  "])
    assert cap.required_scopes == ["crm.read"]


def test_manifest_is_a_dict_roundtrip():
    m = DatasourceManifest(**_process_manifest())
    assert DatasourceManifest(**m.model_dump()) == m
