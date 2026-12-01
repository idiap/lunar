# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Project-specific envelopes reconcile with source-owned asset snapshots."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from mcp_connections.contracts import CatalogError
from mcp_connections.discovery import discover
from mcp_catalog_fixture import SKILL_PATH, WORKFLOW_PATH, contract, snapshot


class ProjectResponses:
    """Real project envelope shapes, small deterministic source content."""

    def __init__(self, adapter):
        self.adapter = adapter
        self.assets = snapshot()
        self.document = contract()
        self.calls = []
        self.asset_reads = []
        self.omit_manifest = False
        self.duplicate_page = False
        self.omit_workflow = False
        self.native_count = 1

    async def tools(self):
        return (
            []
            if self.omit_manifest
            else [
                SimpleNamespace(name=name, model_dump=lambda **_: {"name": "fixture"})
                for name in ("list_agent_assets", "read_agent_asset")
            ]
        )

    async def call(self, name, arguments=None):
        arguments = arguments or {}
        self.calls.append((name, arguments))
        summary = {key: self.document[key] for key in ("namespace", "id", "version")}
        if name in {
            "mathformer_list_workflows",
            "causal_agents_list_workflows",
            "mechformer_list_workflows",
        }:
            return {
                "ok": True,
                "workflows": [summary] if not arguments["offset"] else [],
                "total_count": self.native_count,
                "next_offset": 1 if not arguments["offset"] else None,
            }
        if name in {
            "mathformer_show_workflow",
            "causal_agents_show_workflow",
            "mechformer_show_workflow",
        }:
            return {
                "ok": True,
                "workflow": summary,
                "workflow_yaml": json.dumps(self.document),
                "schema_resource": "mathformer://workflow-schema",
            }
        if name in {"list_workflow_contracts", "ruler_workflow_list", "list_workflows"}:
            return {
                "workflows": [summary],
                "workflow_count": self.native_count,
                "count": self.native_count,
            }
        if name in {"get_workflow_contract", "get_workflow", "ruler_workflow_show"}:
            return {"contract": self.document, "runtime_bindings_verified": False}
        if name == "list_skills":
            return {
                "skill_count": 1,
                "skills": [{"name": "analyze", "skill_md_path": SKILL_PATH}],
            }
        if name == "list_agent_assets":
            cursor = arguments.get("cursor")
            selected = (
                self.assets[:1]
                if cursor is None or self.duplicate_page
                else self.assets[1:]
            )
            entries = [
                {
                    "path": item["path"],
                    "sha256": item["sha256"],
                    "kind": (
                        "skill"
                        if item["path"] == SKILL_PATH
                        else "asset" if self.omit_workflow else "workflow"
                    ),
                }
                for item in selected
            ]
            return {
                "schema_version": "agent-skills.mcp-assets/v1",
                "entries": entries,
                "next_cursor": (
                    "second" if cursor is None or self.duplicate_page else None
                ),
            }
        if name == "read_agent_asset":
            self.asset_reads.append(arguments["path"])
            return next(
                item for item in self.assets if item["path"] == arguments["path"]
            )
        raise AssertionError("Unexpected operation: " + name)


@pytest.mark.parametrize(
    "adapter",
    ["mathformer", "bioagents", "abducer", "ruler", "causal-agents", "mechformer"],
)
def test_four_native_envelopes_produce_reconciled_snapshot(adapter):
    remote = ProjectResponses(adapter)
    result = asyncio.run(discover(remote, adapter))
    assert result["skills"][0]["name"] == "analyze"
    assert result["workflows"][0]["contract"] == contract()
    assert remote.asset_reads == [SKILL_PATH, WORKFLOW_PATH]
    assert all("run_workflow" not in name for name, _ in remote.calls)
    if adapter == "mathformer":
        assert (
            len(
                [
                    name
                    for name, _ in remote.calls
                    if name
                    in {
                        "mathformer_list_workflows",
                        "causal_agents_list_workflows",
                        "mechformer_list_workflows",
                    }
                ]
            )
            == 2
        )
    if adapter == "abducer":
        assert {name for name, _ in remote.calls} <= {
            "list_workflows",
            "get_workflow",
            "list_agent_assets",
            "read_agent_asset",
        }


def test_missing_skill_asset_interface_is_an_error_not_an_empty_catalog():
    remote = ProjectResponses("mathformer")
    remote.omit_manifest = True
    with pytest.raises(CatalogError, match="complete Agent Skills asset interface"):
        asyncio.run(discover(remote, "mathformer"))


def test_duplicate_assets_and_missing_workflow_cannot_publish_partial_catalog():
    remote = ProjectResponses("ruler")
    remote.duplicate_page = True
    with pytest.raises(CatalogError, match="Duplicate MCP asset"):
        asyncio.run(discover(remote, "ruler"))
    remote = ProjectResponses("ruler")
    remote.omit_workflow = True
    with pytest.raises(CatalogError, match="complete native workflow registry"):
        asyncio.run(discover(remote, "ruler"))


@pytest.mark.parametrize(
    "adapter", ["mathformer", "bioagents", "ruler", "causal-agents", "mechformer"]
)
def test_declared_count_must_match_complete_native_inventory(adapter):
    remote = ProjectResponses(adapter)
    remote.native_count = 2
    with pytest.raises(CatalogError, match="count|pagination"):
        asyncio.run(discover(remote, adapter))
