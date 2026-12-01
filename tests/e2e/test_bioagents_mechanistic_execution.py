# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Real source-owned mechanistic execution through Lunar, PRISM and MCP."""

import asyncio
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from uuid import uuid4

import pytest

from mcp_connections.client import SessionManager
from mcp_connections.models import StdioConfig
from mcp_connections.bioagents import source_digest
from mcp_connections.contracts import workflow_documents
from mcp_connections.execution import execute
from mcp_connections.workflow_compiler import compile_workflow
from test_project_mcp_catalogs import project_connection

pytestmark = pytest.mark.e2e

CASES = {
    "plan-full": "artifacts/runs/workflow-execution-migration/original-mechanistic-20261024T012748Z/capture.json",
    "run-full": "artifacts/runs/workflow-execution-migration/original-mechanistic-20261024T012748Z/capture.json",
    "resume-full": "artifacts/runs/workflow-execution-migration/original-mechanistic-20261024T012748Z/capture.json",
    "run-partial": "artifacts/runs/workflow-execution-migration/original-mechanistic-20261024T012748Z/capture.json",
    "run-failed": "artifacts/runs/workflow-execution-migration/original-mechanistic-20261024T012748Z/capture.json",
    "stale-plan": "artifacts/runs/workflow-execution-migration/original-mechanistic-20261024T012748Z/capture.json",
    "plan-missing": "artifacts/runs/workflow-execution-migration/original-mechanistic-20261024T012748Z/capture.json",
    "authored-external": "artifacts/runs/workflow-execution-migration/original-mechanistic-branches-20261024T015112Z/capture.json",
    "authored-inline": "artifacts/runs/workflow-execution-migration/original-mechanistic-branches-20261024T015112Z/capture.json",
    "invalid-functional": "artifacts/runs/workflow-execution-migration/original-mechanistic-branches-20261024T015112Z/capture.json",
    "invalid-literature": "artifacts/runs/workflow-execution-migration/original-mechanistic-branches-20261024T015112Z/capture.json",
    "optional-dataset": "artifacts/runs/workflow-execution-migration/original-mechanistic-branches-20261024T015112Z/capture.json",
    "mixture-evidence": "artifacts/runs/workflow-execution-migration/original-mechanistic-branches-20261024T015112Z/capture.json",
    "tissue-reuse": "artifacts/runs/workflow-execution-migration/original-mechanistic-branches-20261024T015112Z/capture.json",
    "invalid-tissue-reuse": "artifacts/runs/workflow-execution-migration/original-mechanistic-branches-20261024T015112Z/capture.json",
    "ligand-response": "artifacts/runs/workflow-execution-migration/original-mechanistic-ligand-20261024T020417Z/capture.json",
    "ligand-missing-pairing": "artifacts/runs/workflow-execution-migration/original-mechanistic-ligand-20261024T020417Z/capture.json",
    "singlecell-localization": "artifacts/runs/workflow-execution-migration/original-mechanistic-scanpy-20261024T015333Z/capture.json",
    "singlecell-reuse": "artifacts/runs/workflow-execution-migration/original-mechanistic-scanpy-20261024T015333Z/capture.json",
    "provider-aucell": "artifacts/runs/workflow-execution-migration/original-mechanistic-providers-20261024T020116Z/capture.json",
    "provider-receiver": "artifacts/runs/workflow-execution-migration/original-mechanistic-providers-20261024T020116Z/capture.json",
    "provider-receiver-preflight": "artifacts/runs/workflow-execution-migration/original-mechanistic-providers-20261024T020116Z/capture.json",
    "signaling-transport": "artifacts/runs/workflow-execution-migration/original-mechanistic-signaling-20261024T023017Z/capture.json",
    "signaling-no-eligible": "artifacts/runs/workflow-execution-migration/original-mechanistic-signaling-20261024T023017Z/capture.json",
    "signaling-invalid-prior": "artifacts/runs/workflow-execution-migration/original-mechanistic-signaling-20261024T023017Z/capture.json",
    "signaling-provider-unavailable": "artifacts/runs/workflow-execution-migration/original-mechanistic-signaling-20261024T023017Z/capture.json",
}


def file_digest(path):
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("case_name", CASES)
def test_bioagents_mechanistic_controller_real_prism_and_mcp(case_name, tmp_path):
    roots = json.loads(os.environ.get("LUNAR_MCP_PROJECT_ROOTS", "{}"))
    root = Path(
        roots.get("bioagents", "/Users/danilomgusicuma/Developer/idiap/bioagents")
    ).resolve()
    capture_path = root / CASES[case_name]
    capture = json.loads(capture_path.read_text())
    case = next(c for c in capture["cases"] if c["scenario"] == case_name)
    for name, expected in {**capture["sources"], **case["input_digests"]}.items():
        assert file_digest(root / name) == expected, name
    for name, expected in case["artifacts"].items():
        assert file_digest(root / case["expected_root"] / name) == expected, name
    definition = project_connection("bioagents")
    config = definition.config
    if (
        case_name.startswith("provider-")
        or case_name == "signaling-provider-unavailable"
    ):
        interpreter = os.getenv("BIOAGENTS_MECHANISTIC_PROVIDER_PYTHON")
        assert interpreter, "Set BIOAGENTS_MECHANISTIC_PROVIDER_PYTHON"
        assert isinstance(config, StdioConfig)
        config = config.model_copy(update={"command": interpreter})
    elif case_name.startswith("signaling-"):
        interpreter = os.getenv("BIOAGENTS_MECHANISTIC_SIGNALING_PYTHON")
        assert interpreter, "Set BIOAGENTS_MECHANISTIC_SIGNALING_PYTHON"
        assert isinstance(config, StdioConfig)
        config = config.model_copy(update={"command": interpreter})
    output = root / case["original_output_root"]
    assert output.is_relative_to(
        root / "artifacts/runs/melanoma-single-cell-mechanistic"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    backup = tmp_path / "original"
    evidence = output.parent / ("lunar-mechanistic-" + uuid4().hex)
    evidence.mkdir()
    cache = evidence / "runtime-cache"
    if output.exists():
        shutil.move(str(output), backup)
    credentials = {
        **definition.credentials,
        "BIOAGENTS_MCP_ENABLE_CONTROLLED_CLI": "true",
        "BIOAGENTS_MCP_PYTHON": config.command,
        "BIOAGENTS_MCP_INPUT_ROOTS": json.dumps([str(root / case["input_root"])]),
        "BIOAGENTS_MCP_WRITE_ROOTS": json.dumps([str(output), str(cache)]),
        "BIOAGENTS_MCP_CACHE_ROOT": str(cache),
    }

    async def scenario():
        manager = SessionManager()
        async with manager.open(
            "bioagents-mechanistic-runtime", config, credentials
        ) as remote:
            tools = [
                t.model_dump(mode="json", by_alias=True, exclude_none=True)
                for t in await remote.tools()
            ]
            document = (
                await remote.call(
                    "get_workflow_contract",
                    {
                        "workflow": "melanoma-single-cell-mechanistic",
                        "namespace": "bioagents",
                    },
                )
            )["contract"]
            descriptor = "catalog/workflows/contracts/native/melanoma-single-cell-mechanistic/workflow.yaml"
            assets = [
                await remote.call("read_agent_asset", {"path": p})
                for p in [
                    descriptor,
                    *[s["path"] for s in document["provenance"]["sources"]],
                ]
            ]
            received = workflow_documents([descriptor], assets)[0]
            received["native_environment"] = await remote.call(
                "get_native_runtime_profile",
                {"workflow": "melanoma-single-cell-mechanistic"},
            )
            assert (
                received["native_environment"]["profile"]["executable"]
                == config.command
            )
            selected = compile_workflow(
                "mcp:bioagents-mechanistic-acceptance", received, tools
            )
            assert selected["runnable"], selected["diagnostics"]
            plan = await remote.call(
                "prepare_native_workflow",
                {
                    "request": {
                        "workflow": "melanoma-single-cell-mechanistic",
                        "operation": case["operation"],
                        "argv": case["argv"],
                    }
                },
            )
            assert plan["status"] == "ready_for_explicit_acceptance", plan[
                "blocking_reasons"
            ]
            assert plan["execution_performed"] is False

            async def authorize():
                return None

            start = time.monotonic()
            result = await execute(
                selected,
                assets,
                {
                    "request": case["argv"],
                    "operation": case["operation"],
                    "accepted_plan_digest": plan["digest"],
                },
                remote,
                authorize,
            )
            elapsed = time.monotonic() - start
        (evidence / "attempt.json").write_text(
            json.dumps(
                {
                    "selected_contract": document,
                    "runtime_profile": received["native_environment"],
                    "invocation_plan": plan,
                    "execution": result,
                    "native_wall_seconds": elapsed,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n"
        )
        if output.exists():
            shutil.copytree(output, evidence / "native-output")
        assert not manager.active
        assert len(result["calls"]) == 1
        receipt = result["calls"][0]["native_receipt"]
        assert receipt["process_started"] is True
        assert receipt["scientific_conclusion_verified"] is False
        assert receipt["network_access_authorized"] is False
        assert receipt["source_disposition"] == case["result"]["status"]
        assert receipt["output_digest"] == source_digest(case["exit_code"])
        if case["operation"] == "plan":
            assert receipt["operation_scope"]["write_roots"] == []
            assert receipt["operation_scope"]["runtime_cache_root"] is None
            assert receipt["operation_scope"]["joblib_semaphores"] is False
        for name, expected in receipt["output_artifact_digests"].items():
            assert file_digest(root / name) == expected, name
        if case["exit_code"]:
            assert result["status"] != "accepted"
            assert result["outputs"] is None
            assert receipt["status"] == "failed"
        else:
            assert result["status"] == "accepted", result
            assert result["outputs"] == {"result": 0}
            assert receipt["status"] == "completed"
        # Comparison runs in the source's test runtime. Lunar does not import or
        # provision scientific providers; the actual operation ran over MCP.
        compare_program = """from pathlib import Path
import json,sys
root=Path(sys.argv[1]);sys.path.insert(0,str(root));sys.path.insert(0,str(root/'tests/workflow_execution'))
from mechanistic_comparison import compare_mechanistic_outputs
case=json.loads(Path(sys.argv[2]).read_text())
result=compare_mechanistic_outputs(root/case['expected_root'],Path(sys.argv[3]),case['wall_seconds'],float(sys.argv[4]),resumed=case['scenario']=='resume-full',signaling_inputs=root/case['input_root'] if case['scenario']=='signaling-transport' else None)
print(json.dumps(result,sort_keys=True))
"""
        case_path = evidence / "case.json"
        case_path.write_text(json.dumps(case, sort_keys=True))
        compared = subprocess.run(
            [
                str(root / ".venv/bin/python"),
                "-c",
                compare_program,
                str(root),
                str(case_path),
                str(evidence / "native-output"),
                str(elapsed),
            ],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert compared.returncode == 0, compared.stdout + compared.stderr
        comparison = json.loads(compared.stdout)
        (evidence / "lunar-execution.json").write_text(
            json.dumps(
                {
                    "schema_version": "bioagents.lunar-mechanistic-execution-case/v1",
                    "scenario": case_name,
                    "original_capture": {
                        "path": str(capture_path.relative_to(root)),
                        "digest": file_digest(capture_path),
                    },
                    "selected_contract": document,
                    "selected_runtime_profile": received["native_environment"],
                    "invocation_plan": plan,
                    "execution": result,
                    "comparison": comparison,
                    "native_wall_seconds": elapsed,
                    "scientific_conclusion_verified": False,
                    "full_inventory_accepted": False,
                    "application_api_execution_performed": False,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n"
        )

    try:
        if case.get("runtime_seed"):
            shutil.copytree(root / case["runtime_seed"], output)
        asyncio.run(scenario())
    finally:
        if output.exists():
            shutil.rmtree(output)
        if backup.exists():
            shutil.move(str(backup), output)
