# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Source-declared LMDLN runtime scope remains draft until full qualification."""

import asyncio
import json
from pathlib import Path
from uuid import uuid4

import pytest

from mcp_connections.client import MCPConnectionError, SessionManager
from mcp_connections.bioagents import qualify_cli
from mcp_connections.contracts import workflow_documents
from mcp_connections.execution import ExecutionRejected, execute
from mcp_connections.workflow_compiler import compile_workflow
from test_project_mcp_catalogs import project_connection

pytestmark = pytest.mark.e2e


def test_bioagents_lmdln_draft_preserves_declared_runtime_and_metadata_reads():
    definition = project_connection("bioagents")
    root = Path(definition.config.cwd)
    output = (
        root / "artifacts/runs/lmdln-prioritization" / ("lunar-draft-" + uuid4().hex)
    )
    output.mkdir(parents=True)
    credentials = {
        **definition.credentials,
        "BIOAGENTS_MCP_ENABLE_CONTROLLED_CLI": "true",
        "BIOAGENTS_MCP_WRITE_ROOTS": json.dumps([str(output)]),
    }

    async def scenario():
        manager = SessionManager()
        async with manager.open(
            "bioagents-lmdln-draft", definition.config, credentials
        ) as remote:
            try:
                tools = [
                    tool.model_dump(mode="json", by_alias=True, exclude_none=True)
                    for tool in await remote.tools()
                ]
                document = (
                    await remote.call(
                        "get_workflow_contract",
                        {"workflow": "lmdln-prioritization", "namespace": "bioagents"},
                    )
                )["contract"]
                assert document["lifecycle"] == "draft"
                descriptor = "catalog/workflows/contracts/native/lmdln-prioritization/workflow.yaml"
                assets = [
                    await remote.call("read_agent_asset", {"path": path})
                    for path in [
                        descriptor,
                        *[s["path"] for s in document["provenance"]["sources"]],
                    ]
                ]
                received = workflow_documents([descriptor], assets)[0]
                profile = await remote.call(
                    "get_native_runtime_profile", {"workflow": "lmdln-prioritization"}
                )
                assert profile["profile"]["verified"] is True
                received["native_environment"] = profile
                for operation in document["operations"].values():
                    try:
                        qualify_cli(
                            document,
                            operation,
                            {tool["name"]: tool for tool in tools},
                            profile,
                        )
                    except ValueError as error:
                        pytest.fail(
                            "LMDLN source qualification: " + str(error), pytrace=False
                        )
                selected = compile_workflow(
                    "mcp:lmdln-draft-acceptance", received, tools
                )
                assert selected["conversion_status"] == "converted"
                assert selected["runnable"] is False
                assert set(selected["bindings"]) == set(
                    document["operations"]
                ), selected["diagnostics"]
                for binding in selected["bindings"].values():
                    scope = binding["operation_scope"]
                    assert scope["numpy_seed"] == 13
                    assert scope["openmp_threads"] == 1
                    assert scope["metadata_read_paths"]
                    assert all(
                        p.startswith("prism_flows/")
                        and p.endswith("/component-annotations.json")
                        for p in scope["metadata_read_paths"]
                    )
                    assert scope["network"] == "denied"
                    assert scope["write_roots"] == [str(output)]

                async def forbidden():
                    raise AssertionError("Draft execution reached authorization")

                with pytest.raises(ExecutionRejected):
                    await execute(selected, assets, {}, remote, forbidden)
                with pytest.raises(MCPConnectionError):
                    await remote.call(
                        "execute_native_workflow",
                        {
                            "request": {
                                "workflow": "lmdln-prioritization",
                                "operation": "run",
                                "argv": [],
                                "accepted_plan_digest": "sha256:" + "0" * 64,
                            }
                        },
                    )
                assert not list(output.iterdir())
                value = {
                    "schema_version": "bioagents.lunar-lmdln-draft-scope/v1",
                    "selected_contract": document,
                    "runtime_profile": profile,
                    "operation_scopes": {
                        name: binding["operation_scope"]
                        for name, binding in selected["bindings"].items()
                    },
                    "runnable": False,
                    "provider_execution_performed": False,
                    "scientific_conclusion_verified": False,
                }
            except AssertionError as error:
                pytest.fail(str(error), pytrace=False)
        assert not manager.active
        (output / "draft-scope.json").write_text(
            json.dumps(value, indent=2, sort_keys=True) + "\n"
        )

    asyncio.run(scenario())
