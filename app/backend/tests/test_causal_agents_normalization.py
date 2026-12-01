# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Native JSON preservation, separate YAML installation and durable batch resume."""

from copy import deepcopy
import json
import subprocess
import sys

import pytest
import yaml

from mcp_catalog_fixture import contract
from scripts import normalize_causal_agents_workflows as batch
from scripts import normalize_project_workflow as harness
from scripts.causal_agents_workflow_inventory import NORMALIZED, inventory


def make_project(tmp_path):
    project = tmp_path / "project"
    (project / "workflows").mkdir(parents=True)
    for name in ("first", "second"):
        (project / "workflows" / f"{name}.json").write_text(
            json.dumps(
                {
                    "workflow_id": name,
                    "version": "1.0.0",
                    "aliases": [name + ".v1"],
                }
            )
        )
    return project


def test_inventory_selects_native_definitions_only_and_rejects_alias_collisions(
    tmp_path,
):
    project = make_project(tmp_path)
    (project / "catalog").mkdir()
    (project / "catalog/mirror.json").write_text("{}")
    assert [row["native_id"] for row in inventory(project)] == ["first", "second"]
    native = project / "workflows/second.json"
    data = json.loads(native.read_text())
    data["aliases"] = ["first"]
    native.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="ambiguous"):
        inventory(project)


def test_batch_checkpoints_failures_resumes_and_requires_verified_matching_result(
    tmp_path, monkeypatch
):
    project = make_project(tmp_path)
    run = tmp_path / "batch"
    calls = []

    def child(command, **kwargs):
        name = (
            command[command.index("--workflow") + 1]
            .split("/")[-1]
            .removesuffix(".json")
        )
        assert "--causal-agents" in command
        ledger = json.loads((run / "results.json").read_text())
        row = next(row for row in ledger["workflows"] if row["native_id"] == name)
        assert row["status"] == "running"
        calls.append(name)
        directory = command[command.index("--run-dir") + 1]
        from pathlib import Path

        Path(directory).mkdir()
        result = {
            "workflow": name + "_workflow",
            "status": "replaced",
            "fixture_verification": {"passed": name == "second" or len(calls) > 2},
        }
        (Path(directory) / "result.json").write_text(json.dumps(result))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(batch.subprocess, "run", child)
    args = ["--project", str(project), "--run-dir", str(run)]
    assert batch.main(args) == 1
    first = json.loads((run / "results.json").read_text())
    assert first["counts"] == {"failed": 1, "succeeded": 1}
    assert batch.main([*args, "--resume"]) == 0
    final = json.loads((run / "results.json").read_text())
    assert calls == ["first", "second", "first"]
    assert len(final["workflows"][0]["attempts"]) == 2
    assert (
        final["workflows"][0]["attempts"][0]["result"]["fixture_verification"]["passed"]
        is False
    )
    assert final["counts"] == {"succeeded": 2}
    assert batch.main([*args, "--resume", "--dry-run"]) == 1


@pytest.mark.parametrize("fail", [False, True])
def test_native_normalization_installs_separate_catalog_and_rolls_back_new_files(
    tmp_path, monkeypatch, fail
):
    project = make_project(tmp_path)
    native = project / "workflows/first.json"
    before = native.read_bytes()
    (project / "runtime.py").write_text("def analyze(request):\n    return request\n")

    def codex(args, name, prompt, schema, **kwargs):
        if name == "01-source":
            assert str(native) in prompt
            return {
                "source_file": "runtime.py",
                "symbol": "analyze",
                "summary": "Return request",
            }
        document = deepcopy(contract())
        document.update(
            namespace="causal-agents",
            id="first_workflow",
            aliases=["first", "first.v1"],
        )
        document["provenance"]["sources"] = [{"path": "runtime.py"}]
        if name == "03-tools":
            document["lifecycle"] = "active"
            document["operations"]["analyze"]["execution"] = {
                "mode": "deterministic",
                "binding": {
                    "adapter": "mcp.tool",
                    "kind": "tool",
                    "target": "analyze",
                    "operation": "analyze",
                },
            }
            verifier = project / "verify.py"
            verifier.write_text(
                'import os,json,pathlib\np=pathlib.Path(os.environ["WORKFLOW_CONTRACT_PATH"])\nassert p.is_file()\nassert json.loads((p.parent / "catalog.json").read_text())["workflows"][0]["id"] == "first_workflow"\n'
                + ('raise ValueError("fixture failure")\n' if fail else "")
            )
            return {
                "contract_json": json.dumps(document),
                "summary": "Fixture only",
                "test_command": [sys.executable, str(verifier)],
            }
        return {"contract_json": json.dumps(document)}

    monkeypatch.setattr(harness, "codex", codex)
    run = tmp_path / "attempt"
    status = harness.main(
        [
            "--project",
            str(project),
            "--workflow",
            "first.v1",
            "--causal-agents",
            "--run-dir",
            str(run),
        ]
    )
    assert status == int(fail)
    assert native.read_bytes() == before
    registry = project / NORMALIZED
    target = registry.parent / "first.yaml"
    assert registry.exists() is not fail
    assert target.exists() is not fail
    if not fail:
        assert yaml.safe_load(target.read_text())["id"] == "first_workflow"
        assert json.loads(registry.read_text())["workflows"][0][
            "descriptor_digest"
        ] == harness.sha(target.read_bytes())
