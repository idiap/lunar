# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""A genuine non-scientific Mathformer controller call through Lunar PRISM."""

import asyncio
import json

import anyio
import pytest

from mcp_connections.client import SessionManager
from mcp_connections.discovery import discover
from mcp_connections.execution import execute
from mcp_connections.workflow_compiler import compile_workflow
from test_project_mcp_catalogs import PROJECTS, ReadOnlyProbe, project_connection

pytestmark = pytest.mark.e2e


def test_mathformer_repository_status_runs_through_real_prism_and_mcp(tmp_path):
    """Only the declared read-only git-status action may cross this boundary."""
    definition = project_connection("mathformer")
    native_id = "hub_repo_status_workflow"

    async def scenario():
        manager = SessionManager()
        async with manager.open(
            "native-status", definition.config, definition.credentials
        ) as remote:
            inventory = await discover(
                ReadOnlyProbe(remote, PROJECTS["mathformer"][2]), "mathformer"
            )
            source = next(
                row
                for row in inventory["workflows"]
                if row["contract"]["id"] == native_id
            )
            native = source["contract"]["extensions"]["mathformer.source"]["contract"]
            assert native["safety"] == "read_only" and native["command"] == [
                "git",
                "status",
                "--short",
            ]
            workflow = await anyio.to_thread.run_sync(
                compile_workflow, "mcp:native-status", source, inventory["tools"]
            )
            assert workflow["runnable"], workflow["diagnostics"]
            calls, checks = [], []

            class NativeProbe:
                async def tools(self):
                    return await remote.tools()

                async def call(self, name, arguments):
                    assert name == "mathformer_run_workflow"
                    assert arguments == {
                        "workflow_id": native_id,
                        "dry_run": False,
                        "allow_mutating": False,
                        "keep_going": False,
                    }
                    calls.append(arguments)
                    return await remote.call(name, arguments)

            async def authorize():
                checks.append(True)

            result = await execute(
                workflow,
                inventory["assets"],
                {
                    "context": {
                        "dry_run": False,
                        "allow_mutating": False,
                        "keep_going": False,
                        "json_output": False,
                        "write_report": False,
                    }
                },
                NativeProbe(),
                authorize,
            )
        (tmp_path / "mathformer-call-diagnostics.json").write_text(
            json.dumps(result["calls"], indent=2)
        )
        assert result["status"] == "accepted", [
            call.get("error") for call in result["calls"]
        ]
        output = result["outputs"]["result"]
        assert output["ok"] is True and output["returncode"] == 0
        assert output["dry_run"] is False and output["argv"] == [
            "git",
            "status",
            "--short",
        ]
        assert len(calls) == 1 and len(checks) == 3
        assert result["calls"][0]["native_workflow_id"] == native_id
        assert result["calls"][0]["status"] == "accepted"
        assert result["execution_performed"] and result["runtime"]["effect_records"]
        assert result["runtime"]["provenance"] and result["replay_artifacts"]
        (tmp_path / "mathformer-native-status-receipt.json").write_text(
            json.dumps(
                {
                    "source_id": workflow["source_id"],
                    "workflow_id": workflow["id"],
                    "native_id": native_id,
                    "calls": result["calls"],
                    "status": result["status"],
                    "input_digest": result["input_digest"],
                    "output_digest": result["output_digest"],
                    "scientific_execution_performed": False,
                },
                indent=2,
            )
        )
        assert not manager.active

    asyncio.run(scenario())
