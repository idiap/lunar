# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Real source contract inspection cannot promote local preflight to a provider."""

import asyncio
import hashlib
import json
from pathlib import Path
from uuid import uuid4

import pytest

from mcp_connections.client import SessionManager
from mcp_connections.contracts import workflow_documents
from mcp_connections.execution import ExecutionRejected, execute
from mcp_connections.workflow_compiler import compile_workflow
from test_project_mcp_catalogs import project_connection

pytestmark = pytest.mark.e2e


@pytest.mark.parametrize(
    "skill", ["biomni-agent-workflow", "perturbgen-pretrained-workflow"]
)
def test_bioagents_local_skill_preserves_source_and_rejects_provider_execution(skill):
    definition = project_connection("bioagents")
    root = Path(definition.config.cwd)
    evidence = (
        root
        / "artifacts/runs/workflow-execution-migration"
        / ("lunar-local-skill-" + uuid4().hex)
    )
    evidence.mkdir(parents=True)

    async def scenario():
        manager = SessionManager()
        async with manager.open(
            "bioagents-local-skill", definition.config, definition.credentials
        ) as remote:
            tools = [
                tool.model_dump(mode="json", by_alias=True, exclude_none=True)
                for tool in await remote.tools()
            ]
            response = await remote.call(
                "get_workflow_contract",
                {"workflow": skill, "namespace": "bioagents_skills"},
            )
            document = response["contract"]
            assert response["execution_performed"] is False
            assert document["lifecycle"] == "draft"
            assert (
                document["extensions"]["bioagents.skill"]["provider_execution_allowed"]
                is False
            )
            descriptor = f"catalog/workflows/contracts/skills/{skill}/workflow.yaml"
            assets = [
                await remote.call("read_agent_asset", {"path": path})
                for path in [
                    descriptor,
                    *[source["path"] for source in document["provenance"]["sources"]],
                ]
            ]
            received = workflow_documents([descriptor], assets)[0]
            assert received["contract"] == document
            selected = compile_workflow(
                "mcp:bioagents-local-skill-acceptance", received, tools
            )
            assert selected["conversion_status"] == "converted", selected["diagnostics"]
            assert selected["runnable"] is False
            assert selected["runtime_status"] == "inspection_only"
            assert selected["diagnostics"]
            authorized = False

            async def authorize():
                nonlocal authorized
                authorized = True
                raise AssertionError(
                    "A draft local preflight may not request provider execution"
                )

            with pytest.raises(
                ExecutionRejected, match="no qualified executable MCP binding"
            ):
                await execute(selected, assets, {"request": {}}, remote, authorize)
            assert authorized is False
            sources = {}
            for source in document["provenance"]["sources"]:
                digest = (
                    "sha256:"
                    + hashlib.sha256((root / source["path"]).read_bytes()).hexdigest()
                )
                assert digest == source["digest"]
                sources[source["path"]] = digest
            (evidence / "boundary.json").write_text(
                json.dumps(
                    {
                        "schema_version": "bioagents.lunar-local-skill-boundary/v1",
                        "skill": skill,
                        "selected_contract": document,
                        "source_digests": sources,
                        "conversion_status": selected["conversion_status"],
                        "runnable": selected["runnable"],
                        "diagnostics": selected["diagnostics"],
                        "execution_rejected": True,
                        "authorization_requested": False,
                        "provider_execution_performed": False,
                        "scientific_conclusion_verified": False,
                    },
                    indent=2,
                    sort_keys=True,
                )
                + "\n"
            )
        assert not manager.active

    asyncio.run(scenario())
