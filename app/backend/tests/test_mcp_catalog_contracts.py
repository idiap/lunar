# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Validate source snapshots with the supplied workflow and Agent Skills rules."""

import json

import pytest

from mcp_connections.contracts import (
    CatalogError,
    asset_path,
    asset_bytes,
    skill_document,
    strict_yaml,
    workflow_documents,
)
from mcp_catalog_fixture import (
    SKILL,
    SKILL_PATH,
    WORKFLOW_PATH,
    asset,
    contract,
    snapshot,
)


def test_valid_source_snapshot_preserves_instructions_aliases_and_posture():
    skill = skill_document(SKILL_PATH, SKILL.encode())
    assert skill["name"] == "analyze"
    assert "Preserve its validation status" in skill["instructions"]
    result = workflow_documents([WORKFLOW_PATH], snapshot())[0]
    assert result["contract"]["aliases"] == ["native-analyze"]
    assert result["validation"] == {
        "valid": True,
        "runtime_bindings_verified": False,
        "source_semantics_verified": False,
    }
    assert result["contract"]["policy"]["authority"]["forbidden"] == ["approve"]


@pytest.mark.parametrize(
    "path",
    [
        "/etc/passwd",
        "../secret",
        "a/../secret",
        "a//file",
        "./file",
        "C:\\secret",
        "file:///secret",
        "%2e%2e/secret",
        "a\0b",
        "",
    ],
)
def test_asset_paths_cannot_escape_snapshot(path):
    with pytest.raises(CatalogError):
        asset_path(path)


@pytest.mark.parametrize(
    "source", ["a: 1\na: 2", "a: &alias value\nb: *alias", "a: !!str value", "a: .nan"]
)
def test_unsafe_or_non_json_yaml_is_rejected(source):
    with pytest.raises(CatalogError):
        strict_yaml(source)


def test_asset_digest_and_duplicate_paths_are_checked():
    bad = asset(SKILL_PATH, SKILL)
    bad["content"] += "drift"
    with pytest.raises(CatalogError, match="digest mismatch"):
        asset_bytes(bad)
    with pytest.raises(CatalogError, match="Duplicate asset"):
        workflow_documents([WORKFLOW_PATH], snapshot() + [asset(SKILL_PATH, SKILL)])


def test_skill_frontmatter_must_match_protocol():
    for text in (
        "No frontmatter",
        SKILL.replace("name: analyze", "name: wrong-name"),
        SKILL.replace("name: analyze", "name: Analyze"),
        SKILL.replace("domain: fixture", "domain: 4"),
    ):
        with pytest.raises(CatalogError):
            skill_document(SKILL_PATH, text.encode())


def test_unknown_input_reference_and_authority_escalation_are_rejected():
    document = contract()
    document["flow"]["steps"][0]["arguments"]["request"] = {"ref": "inputs.absent"}
    with pytest.raises(CatalogError, match="reference|scope"):
        workflow_documents([WORKFLOW_PATH], snapshot(document))
    document = contract()
    document["operations"]["analyze"]["authority"] = {
        "allowed": ["approve"],
        "forbidden": [],
    }
    with pytest.raises(CatalogError, match="authority"):
        workflow_documents([WORKFLOW_PATH], snapshot(document))


def test_provenance_digests_are_not_treated_as_runtime_verification():
    document = contract()
    document["provenance"]["sources"][0]["digest"] = "sha256:" + "0" * 64
    with pytest.raises(CatalogError, match="source digest mismatch"):
        workflow_documents([WORKFLOW_PATH], snapshot(document))
    with pytest.raises(CatalogError, match="source file not found"):
        workflow_documents([WORKFLOW_PATH], snapshot()[1:])


def test_schema_closure_must_arrive_through_mcp_and_remain_local():
    document = contract()
    schema = document["types"]["Packet"]["schema"]
    document["types"]["Packet"]["schema"] = "schemas/packet.json"
    with pytest.raises(CatalogError):
        workflow_documents([WORKFLOW_PATH], snapshot(document))
    assets = snapshot(document) + [
        asset("skills/analyze/schemas/packet.json", json.dumps(schema))
    ]
    assert workflow_documents([WORKFLOW_PATH], assets)[0]["validation"]["valid"]
    document["types"]["Packet"]["schema"] = "https://invalid.example/schema.json"
    with pytest.raises(CatalogError, match="local relative"):
        workflow_documents([WORKFLOW_PATH], snapshot(document))


def test_duplicate_canonical_id_and_ambiguous_aliases_are_rejected():
    other_path = "skills/other/workflow.yaml"
    with pytest.raises(CatalogError, match="Duplicate workflow identity"):
        workflow_documents(
            [WORKFLOW_PATH, other_path],
            snapshot() + [asset(other_path, json.dumps(contract()))],
        )
    document = contract()
    document["id"] = "other_workflow"
    with pytest.raises(CatalogError, match="Ambiguous workflow alias"):
        workflow_documents(
            [WORKFLOW_PATH, other_path],
            snapshot() + [asset(other_path, json.dumps(document))],
        )


def test_gate_requires_boolean_and_source_failure_cannot_be_weakened():
    document = contract()
    document["flow"]["steps"].append(
        {
            "id": "approval",
            "kind": "gate",
            "condition": {"literal": "approved"},
            "on_false": "blocked",
        }
    )
    with pytest.raises(CatalogError, match="boolean"):
        workflow_documents([WORKFLOW_PATH], snapshot(document))
    document["flow"]["steps"][-1]["condition"] = {"literal": True}
    document["flow"]["steps"][-1]["on_false"] = "succeed"
    with pytest.raises(CatalogError, match="on_false"):
        workflow_documents([WORKFLOW_PATH], snapshot(document))
