# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Synthetic adapter regressions; these do not qualify scientific workflows."""

import asyncio

from mcp.types import Tool
import pytest

from mcp_catalog_fixture import contract, snapshot
from mcp_connections.bioagents import source_digest
from mcp_connections.workflow_compiler import compile_workflow
from mcp_connections.execution import execute


def fixture():
    doc = contract()
    doc["lifecycle"] = "active"
    doc["types"] = {
        "Argv": {"schema": {"type": "array", "items": {"type": "string"}}},
        "Accepted": {"schema": {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"}},
        "Exit": {"schema": {"type": "integer"}},
    }
    inputs = {"request": {"type": "Argv"}, "accepted_plan_digest": {"type": "Accepted"}}
    doc["inputs"] = inputs
    doc["outputs"] = {
        "result": {"type": "Exit", "value": {"ref": "steps.analyze.outputs.result"}}
    }
    effects = {
        "filesystem": {
            "read": ["catalog", "runtime_support", "approved_inputs"],
            "write": ["run_artifacts"],
        },
        "network": [],
        "external_write": [],
    }
    op = doc["operations"]["analyze"]
    op.update(
        inputs=inputs,
        outputs={"result": {"type": "Exit"}},
        environment="uv.lock",
        effects=effects,
        execution={
            "mode": "mixed",
            "binding": {
                "adapter": "bioagents.controlled_cli",
                "kind": "workflow",
                "target": "fixture",
                "operation": "run",
                "profile": "fixture/v1",
            },
        },
    )
    doc["flow"]["steps"][0]["arguments"] = {
        name: {"ref": "inputs." + name} for name in inputs
    }
    doc["policy"]["effects"] = effects
    doc["policy"]["authority"]["allowed"] = ["invoke_accepted_native_operation"]
    doc["policy"]["failure"]["default"] = "blocked"
    sources = [
        "uv.lock",
        "pyproject.toml",
        "catalog/runtime/workflow_environment.py",
        "catalog/runtime_bindings/workflow-environment-profiles.json",
    ]
    doc["provenance"]["sources"] = [
        {"path": path, "selector": "/", "digest": "sha256:" + "a" * 64}
        for path in sources
    ]
    doc["extensions"] = {
        "bioagents.native": {"environment_profile": {"profile_id": "fixture/v1"}},
        "bioagents.local_mcp": {"workflow_argument": "fixture"},
    }
    profile = {
        "schema_version": "bioagents.workflow-environment-observation/v1",
        "workflow": "fixture",
        "profile_id": "fixture/v1",
        "scope": "framework_and_native_dependency_closure",
        "verified": True,
        "errors": [],
        "python": "3.12.13",
        "executable": "/fixture/python",
        "packages": {
            "fixture": {
                "expected_version": "1",
                "observed_version": "1",
                "matches": True,
            }
        },
    }
    profile.update(
        {
            key: "sha256:" + "a" * 64
            for key in [
                "profile_file_digest",
                "lock_digest",
                "project_digest",
                "observer_digest",
            ]
        }
    )
    profile["digest"] = source_digest(profile)
    observed = {
        "schema_version": "bioagents.native-runtime-profile/v1",
        "workflow": "fixture",
        "identity": {k: doc[k] for k in ("namespace", "id", "version")},
        "definition_digest": source_digest(doc),
        "lifecycle": "active",
        "execution_enabled": True,
        "sandbox_available": True,
        "host_scope": {
            "sandbox": "macos-seatbelt-file-network/v1",
            "network": "denied",
            "wall_time_seconds": 30,
            "max_output_bytes": 1024,
            "write_roots": ["/fixture/run"],
            "input_roots": ["/fixture/input"],
        },
        "profile": profile,
    }
    tools = [
        {
            "name": "get_native_runtime_profile",
            "inputSchema": {"type": "object"},
            "outputSchema": {"type": "object"},
            "annotations": {"readOnlyHint": True, "destructiveHint": False},
        },
        {
            "name": "execute_native_workflow",
            "inputSchema": {
                "type": "object",
                "required": ["request"],
                "additionalProperties": False,
                "properties": {
                    "request": {
                        "type": "object",
                        "required": [
                            "workflow",
                            "operation",
                            "argv",
                            "accepted_plan_digest",
                        ],
                        "additionalProperties": False,
                        "properties": {
                            "workflow": {"const": "fixture"},
                            "operation": {"const": "run"},
                            "argv": {"type": "array", "items": {"type": "string"}},
                            "accepted_plan_digest": {"type": "string"},
                        },
                    }
                },
            },
            "outputSchema": {
                "type": "object",
                "required": ["result", "receipt"],
                "properties": {
                    "result": {"type": "integer"},
                    "receipt": {"type": "object"},
                },
            },
            "annotations": {"readOnlyHint": False, "destructiveHint": True},
        },
    ]
    workflow = compile_workflow(
        "mcp:fixture",
        {
            "source_path": "skills/analyze/workflow.yaml",
            "contract": doc,
            "native_environment": observed,
        },
        tools,
    )
    return doc, observed, tools, workflow


def test_exact_source_profile_qualifies_accepted_cli_and_preserves_policy():
    doc, observed, tools, workflow = fixture()
    assert workflow["runnable"], workflow["diagnostics"]
    assert workflow["contract"] == doc
    assert workflow["bindings"]["analyze"]["native_environment"] == observed
    assert doc["policy"]["failure"]["default"] == "blocked"
    assert not observed["profile"].get(
        "all_optional_scientific_dependencies_verified", False
    )


@pytest.mark.parametrize(
    "defect",
    [
        "definition",
        "identity",
        "disabled",
        "sandbox",
        "profile",
        "lock",
        "package",
        "profile_digest",
        "budget",
        "network",
        "acceptance_port",
        "authority",
        "draft",
        "retry",
        "resume",
    ],
)
def test_unqualified_environment_or_policy_never_produces_runtime(defect):
    doc, observed, tools, _ = fixture()
    if defect == "definition":
        observed["definition_digest"] = "stale"
    elif defect == "identity":
        observed["identity"]["version"] = "0.0.0"
    elif defect == "disabled":
        observed["execution_enabled"] = False
    elif defect == "sandbox":
        observed["sandbox_available"] = False
    elif defect == "profile":
        observed["profile"]["verified"] = False
    elif defect == "lock":
        observed["profile"]["lock_digest"] = "stale"
    elif defect == "package":
        observed["profile"]["packages"]["fixture"]["observed_version"] = "2"
    elif defect == "profile_digest":
        observed["profile"]["digest"] = "stale"
    elif defect == "budget":
        observed["host_scope"]["wall_time_seconds"] = 999999
    elif defect == "network":
        doc["operations"]["analyze"]["effects"]["network"] = ["internet"]
    elif defect == "acceptance_port":
        del doc["operations"]["analyze"]["inputs"]["accepted_plan_digest"]
    elif defect == "authority":
        doc["policy"]["authority"]["allowed"].append("publish")
    elif defect == "draft":
        doc["lifecycle"] = "draft"
    elif defect == "retry":
        doc["policy"]["failure"]["retry"]["max_attempts"] = 2
    elif defect == "resume":
        doc["policy"]["resume"]["mode"] = "checkpoint"
    # Let the intended defect, rather than unrelated definition drift, decide.
    if defect != "definition":
        observed["definition_digest"] = source_digest(doc)
    if defect not in {"profile_digest", "profile", "lock", "package"}:
        observed["profile"]["digest"] = source_digest(
            {k: v for k, v in observed["profile"].items() if k != "digest"}
        )
    compiled = compile_workflow(
        "mcp:fixture",
        {
            "source_path": "skills/analyze/workflow.yaml",
            "contract": doc,
            "native_environment": observed,
        },
        tools,
    )
    assert not compiled["runnable"]
    assert compiled["runtime_source"] is None


class Remote:
    def __init__(self, doc, observation, tools, mode):
        self.doc, self.observation, self.advertised, self.mode = (
            doc,
            observation,
            tools,
            mode,
        )
        self.calls = []

    async def tools(self):
        return [Tool.model_validate(tool) for tool in self.advertised]

    async def call(self, name, arguments):
        self.calls.append((name, arguments))
        if name == "get_native_runtime_profile":
            return (
                {**self.observation, "definition_digest": "stale"}
                if self.mode == "stale"
                else self.observation
            )
        accepted = arguments["request"]
        result = 1 if self.mode == "failure" else 0
        receipt = {
            "schema_version": "bioagents.controlled-cli-receipt/v3",
            "scope": "registered_native_operation",
            "workflow": self.observation["identity"],
            "operation": "run",
            "accepted_plan_digest": accepted["accepted_plan_digest"],
            "definition_digest": self.observation["definition_digest"],
            "input_digest": source_digest(accepted["argv"]),
            "output_digest": source_digest(result),
            "source_digests": {
                entry["path"]: entry["digest"]
                for entry in self.doc["provenance"]["sources"]
            },
            "host_scope": self.observation["host_scope"],
            "environment": {
                "profile": self.observation["profile"],
                "python": self.observation["profile"]["python"],
                "executable": self.observation["profile"]["executable"],
            },
            "process_started": True,
            "network_access_authorized": False,
            "status": (
                "native_failure"
                if result
                else "cancelled" if self.mode == "cancelled" else "completed"
            ),
        }
        if self.mode == "tampered_receipt":
            receipt["input_digest"] = "stale"
        return {"result": result, "receipt": receipt}


@pytest.mark.parametrize(
    "mode", ["success", "stale", "failure", "cancelled", "tampered_receipt"]
)
def test_prism_adapter_checks_snapshot_before_call_and_native_receipt_afterwards(mode):
    doc, observation, tools, workflow = fixture()
    remote = Remote(doc, observation, tools, mode)

    async def allow():
        pass

    result = asyncio.run(
        execute(
            workflow,
            snapshot(doc),
            {
                "request": ["fixture-input"],
                "accepted_plan_digest": "sha256:" + "b" * 64,
            },
            remote,
            allow,
        )
    )
    assert (
        result["status"]
        == {
            "success": "accepted",
            "stale": "blocked",
            "failure": "blocked",
            "cancelled": "cancelled",
            "tampered_receipt": "blocked",
        }[mode]
    )
    native_calls = [
        args for name, args in remote.calls if name == "execute_native_workflow"
    ]
    assert len(native_calls) == (0 if mode == "stale" else 1)
    assert not any(name == "prepare_native_workflow" for name, _ in remote.calls)
    assert result["execution_performed"] == (
        mode in {"success", "failure", "cancelled"}
    )
    if native_calls:
        assert (
            native_calls[0]["request"]["accepted_plan_digest"] == "sha256:" + "b" * 64
        )
    if mode == "success":
        assert result["outputs"] == {"result": 0}
    if mode in {"failure", "cancelled"}:
        assert result["calls"][0]["native_receipt"]["status"] in {
            "native_failure",
            "cancelled",
        }
