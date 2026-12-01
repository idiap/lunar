# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""The unified catalog validates declarations and pins remote execution."""

import asyncio
import hashlib
import json

import pytest
from mcp.types import Tool

from mcp_connections.contracts import CatalogError
from mcp_connections.discovery import discover
from mcp_connections.skill_catalog import execute_skill_workflow, compile_skill_workflow
from mcp_connections.execution import ExecutionRejected

BASE = "skills/example-workflow"


class Remote:
    def __init__(self):
        self.calls = []
        self.document = {
            "schema": "prism-workflow/v1",
            "id": "example",
            "inputs": {},
            "agents": {},
            "stages": [],
            "outputs": {},
        }
        empty = {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        }
        self.runtime = {
            "schema": "agent-skills.prism-runtime/v1",
            "workflow_id": "example",
            "revision": "revision-one",
            "tool": "run_workflow",
            "workflows": [BASE + "/workflow.yaml"],
            "input_schema": empty,
            "output_schema": empty,
        }
        self.result = {
            "schema": "agent-skills.prism-result/v1",
            "workflow_id": "example",
            "revision": "revision-one",
            "status": "complete",
            "outputs": {},
            "execution_performed": True,
        }
        self.refresh()

    def refresh(self):
        contents = {
            "SKILL.md": "---\nname: example-workflow\ndescription: Example workflow.\n---\nRun it.\n",
            "workflow.yaml": json.dumps(self.document),
            "runtime.json": json.dumps(self.runtime),
        }
        self.assets = {
            BASE
            + "/"
            + name: {
                "path": BASE + "/" + name,
                "content": content,
                "sha256": hashlib.sha256(content.encode()).hexdigest(),
            }
            for name, content in contents.items()
        }
        self.manifest = {
            "schema_version": "agent-skills.mcp/v1",
            "skills": [
                {
                    "name": "example-workflow",
                    "description": "Example workflow.",
                    "skill_md_path": BASE + "/SKILL.md",
                    "files": [
                        {"path": p, "sha256": a["sha256"]}
                        for p, a in self.assets.items()
                    ],
                }
            ],
        }

    async def tools(self):
        return [
            Tool(name=n, inputSchema={"type": "object"})
            for n in ["list_skills", "read_agent_asset", "run_workflow"]
        ]

    async def call(self, name, arguments=None):
        self.calls.append(name)
        if name == "list_skills":
            return self.manifest
        if name == "read_agent_asset":
            return self.assets[arguments["path"]]
        if name == "run_workflow":
            assert arguments["revision"] == "revision-one"
            return self.result
        raise AssertionError("Project-specific registry should never be called")


def test_unified_discovery_and_execution():
    async def check():
        remote = Remote()
        inventory = await discover(remote, "mathformer")
        assert len(inventory["skills"]) == len(inventory["workflows"]) == 1
        workflow = compile_skill_workflow("mcp:one", inventory["workflows"][0])
        assert workflow["id"].endswith(BASE)
        authorizations = []

        async def authorize():
            authorizations.append(True)

        result = await execute_skill_workflow(workflow, {}, remote, authorize)
        assert result["status"] == "accepted"
        assert len(authorizations) == 2
        remote.result["status"] = "exhausted"
        result = await execute_skill_workflow(workflow, {}, remote, authorize)
        assert result["status"] == "failed" and result["outputs"] is None
        assert result["runtime"]["status"] == "exhausted"
        remote.result["revision"] = "changed"
        with pytest.raises(ExecutionRejected, match="receipt"):
            await execute_skill_workflow(workflow, {}, remote, authorize)

    asyncio.run(check())


@pytest.mark.parametrize(
    "damage",
    [
        "unknown_field",
        "missing_workflow",
        "digest",
        "duplicate_skill",
        "missing_child",
        "schema_ports",
    ],
)
def test_invalid_catalog_rejected(damage):
    remote = Remote()
    if damage == "unknown_field":
        remote.document["code"] = "print('not a declaration')"
        remote.refresh()
    elif damage == "missing_workflow":
        remote.manifest["skills"][0]["files"] = [
            f
            for f in remote.manifest["skills"][0]["files"]
            if not f["path"].endswith("workflow.yaml")
        ]
    elif damage == "digest":
        remote.assets[BASE + "/SKILL.md"]["content"] += "changed"
    elif damage == "duplicate_skill":
        remote.manifest["skills"] *= 2
    elif damage == "missing_child":
        remote.document["stages"] = [
            {
                "id": "child",
                "invoke": {"workflow": "missing", "inputs": {}},
                "inputs": {},
                "outputs": {},
                "goal": {"id": "done"},
                "laws": [],
            }
        ]
        remote.refresh()
    else:
        remote.runtime["input_schema"]["properties"] = {
            "undeclared": {"type": "string"}
        }
        remote.refresh()
    with pytest.raises(CatalogError):
        asyncio.run(discover(remote, "mathformer"))
