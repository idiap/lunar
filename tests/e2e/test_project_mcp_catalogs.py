# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Opt-in real-project MCP ingestion; scientific invocation is never permitted.

The source server owns every byte. Local checkout paths select supported server
entrypoints only; Lunar discovery never reads neighboring source files itself.
No fixture or mock replaces MCP transport, validation, or PRISM compilation.
"""

import asyncio
import hashlib
import json
import os
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import anyio
import pytest

from mcp_connections.client import SessionManager
from mcp_connections.models import ConnectionCreate
from mcp_connections.discovery import discover
from mcp_connections.repository import canonical_json
from mcp_connections.service import compile_catalog

pytestmark = pytest.mark.e2e

PROJECTS = {
    "mathformer": (
        "/Users/danilomgusicuma/Developer/idiap/mathformer",
        "scripts/mcp/mcp_server.py",
        {"mathformer_list_workflows", "mathformer_show_workflow"},
    ),
    "bioagents": (
        "/Users/danilomgusicuma/Developer/idiap/bioagents",
        "scripts/integrations/mcp_server.py",
        {"list_workflow_contracts", "get_workflow_contract", "list_skills", "get_native_runtime_profile"},
    ),
    "abducer": (
        "/Users/danilomgusicuma/Developer/idiap/abducer",
        "plugins/abducer/scripts/workflow_mcp.py",
        {"list_workflows", "get_workflow"},
    ),
    "ruler": (
        "/Users/danilomgusicuma/Developer/lunar/ruler",
        "scripts/mcp_server.py",
        {"ruler_workflow_list", "ruler_workflow_show"},
    ),
}


def project_connection(project):
    """Only explicit test configuration supplies source credentials/environments."""
    roots = json.loads(os.environ.get("LUNAR_MCP_PROJECT_ROOTS", "{}"))
    definitions = json.loads(os.environ.get("LUNAR_MCP_PROJECT_CONNECTIONS", "{}"))
    if project in definitions:
        definition = definitions[project]
        if not isinstance(definition, dict) or set(definition) - {
            "config",
            "credentials",
        }:
            pytest.fail("Project connections accept only config and credentials")
    else:
        default, entrypoint, _reads = PROJECTS[project]
        root = Path(roots.get(project, default))
        interpreter = root / ".venv/bin/python"
        script = root / entrypoint
        if not interpreter.is_file() or not script.is_file():
            pytest.fail(
                "Prepare the "
                + project
                + " environment or configure LUNAR_MCP_PROJECT_CONNECTIONS"
            )
        definition = {
            "config": {
                "transport": "stdio",
                "command": str(interpreter),
                "args": (["-I"] if project == "abducer" else []) + [str(script)],
                "cwd": str(root),
                "timeout_seconds": 600,
            }
        }
    return ConnectionCreate.model_validate(
        {"name": project + " compatibility", "adapter": project, **definition}
    )


class ReadOnlyProbe:
    def __init__(self, remote, allowed):
        self.remote = remote
        self.allowed = allowed | {"list_agent_assets", "read_agent_asset"}
        self.calls = []

    async def tools(self):
        return await self.remote.tools()

    async def call(self, name, arguments=None):
        assert (
            name in self.allowed
        ), "Compatibility checks must not invoke native workflows"
        self.calls.append(name)
        return await self.remote.call(name, arguments)


@pytest.mark.parametrize("project", PROJECTS)
def test_complete_project_catalog_converts_through_real_mcp(project, tmp_path):
    definition = project_connection(project)

    async def scenario():
        manager = SessionManager()
        async with manager.open(
            project, definition.config, definition.credentials
        ) as remote:
            probe = ReadOnlyProbe(remote, PROJECTS[project][2])
            inventory = await discover(probe, project)
        assert not manager.active
        assert inventory["skills"], "No public skill payloads were exported"
        assert inventory["workflows"], "No workflow contracts were exported"
        source = "mcp:" + str(uuid5(NAMESPACE_URL, "lunar-compatibility:" + project))
        try:
            catalog = await anyio.to_thread.run_sync(compile_catalog, source, inventory)
        except Exception:
            # Retain only received, already validated source bytes for an exact
            # compiler regression. Connection configuration/secrets are excluded.
            (tmp_path / (project + "-received-catalog.json")).write_text(
                canonical_json(inventory)
            )
            raise
        assert len(catalog["skills"]) == len(inventory["skills"])
        assert len(catalog["workflows"]) == len(inventory["workflows"])
        assert len({row["id"] for row in catalog["skills"]}) == len(catalog["skills"])
        assert len({row["id"] for row in catalog["workflows"]}) == len(
            catalog["workflows"]
        )
        for original, converted in zip(
            inventory["skills"], catalog["skills"], strict=True
        ):
            assert converted["source_id"] == source
            assert converted["instructions"] == original["instructions"]
            assert converted["frontmatter"] == original["frontmatter"]
            assert converted["conversion_status"] == "converted"
            assert converted["prism_source"] and converted["prism_source_hash"]
        for original, converted in zip(
            inventory["workflows"], catalog["workflows"], strict=True
        ):
            assert converted["source_id"] == source
            assert converted["contract"] == original["contract"]
            if converted["conversion_status"] == "converted":
                assert (
                    converted["prism_source"]
                    and converted["graph"]
                    and converted["source_mapping"]
                )
            else:
                assert converted["conversion_status"] == "unsupported"
                assert converted["diagnostics"] and not converted["runnable"]
            if not converted["runnable"]:
                assert (
                    converted["runtime_status"] == "inspection_only"
                    and converted["diagnostics"]
                )
            else:
                assert converted["runtime_source"] and converted["bindings"]
        receipt = {
            "project": project,
            "source_id": source,
            "skills": len(catalog["skills"]),
            "workflows": len(catalog["workflows"]),
            "assets": len(catalog["assets"]),
            "inventory_digest": hashlib.sha256(
                canonical_json(inventory).encode()
            ).hexdigest(),
            "converted_workflows": sum(
                row["conversion_status"] == "converted" for row in catalog["workflows"]
            ),
            "runnable_workflows": sum(row["runnable"] for row in catalog["workflows"]),
            "inspection_gaps": {
                row["native_id"]: row["diagnostics"]
                for row in catalog["workflows"]
                if not row["runnable"]
            },
            "mcp_call_counts": {
                name: probe.calls.count(name) for name in sorted(set(probe.calls))
            },
            "native_execution_performed": False,
        }
        (tmp_path / (project + "-mcp-receipt.json")).write_text(
            json.dumps(receipt, indent=2) + "\n"
        )
        unconverted = {
            row["native_id"]: row["diagnostics"]
            for row in catalog["workflows"]
            if row["conversion_status"] != "converted"
        }
        assert not unconverted, (
            "The required project inventory still has unconverted workflow graphs: "
            + json.dumps(unconverted)
        )

    asyncio.run(scenario())
