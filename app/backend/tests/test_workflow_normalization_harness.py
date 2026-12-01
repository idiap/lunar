# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Practical normalization: bounded retries and safe YAML/catalog replacement."""

from copy import deepcopy
import json
import sys
import subprocess
from types import SimpleNamespace

import pytest
import yaml

from mcp_catalog_fixture import contract
from scripts import normalize_project_workflow as harness


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    source = root / "runtime.py"
    source.write_text("def analyze(request):\n    return request\n")
    target = root / "normalized" / "analyze" / "workflow.yaml"
    target.parent.mkdir(parents=True)
    document = contract()
    document["provenance"]["sources"] = [{"path": "runtime.py"}]
    # REUSE-IgnoreStart
    target.write_text("# SPDX-License-Identifier: MIT\n" + yaml.safe_dump(document))
    # REUSE-IgnoreEnd
    catalog = target.parent.parent / "catalog.json"
    harness.save_json(
        catalog,
        {
            "workflows": [
                {
                    "id": document["id"],
                    "aliases": [],
                    "path": "analyze/workflow.yaml",
                    "descriptor_digest": harness.sha(target.read_bytes()),
                }
            ],
            "untouched": True,
        },
    )
    state = SimpleNamespace(
        root=root,
        source=source,
        target=target,
        catalog=catalog,
        before=target.read_bytes(),
        catalog_before=catalog.read_bytes(),
        run=tmp_path / "run",
        calls=[],
        invalid_attempts=set(),
        mutation=None,
        implementation_mutation=None,
        tools_invalid=False,
        tests_fail=False,
        verifier_source=None,
    )

    def fake_codex(args, name, prompt, schema, *, writable=False):
        state.calls.append((name, prompt))
        if name == "01-source":
            return {
                "source_file": "runtime.py",
                "symbol": "analyze",
                "summary": "Return request.",
            }
        candidate = deepcopy(document)
        candidate["description"] = "Source-backed request analysis."
        if name == "03-tools":
            assert writable
            if state.implementation_mutation:
                state.source.write_text(
                    "def analyze(request):\n    return dict(request)\n"
                )
            candidate["lifecycle"] = "active"
            candidate["operations"]["analyze"]["execution"] = {
                "mode": "deterministic",
                "binding": {
                    "adapter": "mcp.tool",
                    "kind": "tool",
                    "target": "analyze_tool",
                    "operation": "analyze_tool",
                },
            }
            candidate["provenance"]["sources"][0]["digest"] = harness.sha(
                state.source.read_bytes()
            )
            if state.tools_invalid:
                candidate["lifecycle"] = "draft"
            (state.root / "tool.py").write_text(
                "from mcp.server.fastmcp import FastMCP\nfrom runtime import analyze\n"
                'server = FastMCP("fixture")\n@server.tool()\n'
                'def analyze_tool(request: dict) -> dict:\n    return {"candidate": analyze(request)}\n'
                'if __name__ == "__main__":\n    server.run(transport="stdio")\n'
            )
            verifier = state.root / "verify.py"
            verifier.write_text(
                state.verifier_source
                or (
                    "import os,json,pathlib,yaml\n"
                    "path=pathlib.Path(os.environ['WORKFLOW_CONTRACT_PATH'])\n"
                    "assert yaml.safe_load(path.read_text())['lifecycle']=='active'\n"
                    "pathlib.Path('fixtures-ran').write_text('yes')\n"
                    + (
                        "raise AssertionError('fixture failed')\n"
                        if state.tests_fail
                        else ""
                    )
                )
            )
            response = {
                "contract_json": json.dumps(candidate),
                "summary": "Implemented real analyze tool and deterministic fixtures.",
                "test_command": [sys.executable, str(verifier)],
            }
            harness.Draft202012Validator(schema).validate(response)
            return response
        assert not writable
        if int(name.rsplit("-", 1)[-1]) in state.invalid_attempts:
            candidate["flow"]["steps"][0]["arguments"]["request"] = {
                "ref": "steps.missing.outputs.result"
            }
        if state.mutation:
            getattr(state, state.mutation).write_text("concurrent edit\n")
        return {"contract_json": json.dumps(candidate)}

    monkeypatch.setattr(harness, "codex", fake_codex)
    return state


def invoke(project, *extra):
    return harness.main(
        [
            "--project",
            str(project.root),
            "--workflow",
            "analyze_workflow",
            "--run-dir",
            str(project.run),
            *extra,
        ]
    )


def test_three_passes_implement_tools_verify_and_replace_with_backups(project):
    assert invoke(project) == 0
    assert [name for name, _ in project.calls] == [
        "01-source",
        "02-contract-1",
        "03-tools",
    ]
    # REUSE-IgnoreStart
    assert project.target.read_text().startswith("# SPDX-License-Identifier: MIT\n")
    # REUSE-IgnoreEnd
    assert (project.run / "backup-0-workflow.yaml").read_bytes() == project.before
    catalog = json.loads(project.catalog.read_text())
    assert catalog["untouched"] is True
    assert catalog["workflows"][0]["descriptor_digest"] == harness.sha(
        project.target.read_bytes()
    )
    result = json.loads((project.run / "result.json").read_text())
    assert result["status"] == "replaced"
    assert result["fixture_verification"]["passed"] is True
    assert result["runtime_bindings_verified"] is False
    assert (project.root / "fixtures-ran").read_text() == "yes"
    assert (
        yaml.safe_load(project.target.read_text())["operations"]["analyze"][
            "execution"
        ]["binding"]["target"]
        == "analyze_tool"
    )


def test_validation_error_is_passed_to_generation_retry(project):
    project.invalid_attempts = {1}
    assert invoke(project) == 0
    assert [name for name, _ in project.calls] == [
        "01-source",
        "02-contract-1",
        "02-contract-2",
        "03-tools",
    ]
    assert "unavailable or forward reference" in project.calls[-2][1]


def test_retry_limit_leaves_originals_unchanged(project):
    project.invalid_attempts = {1, 2, 3}
    assert invoke(project, "--retries", "1") == 1
    assert len(project.calls) == 3  # Discovery plus two generation attempts.
    assert project.target.read_bytes() == project.before
    assert project.catalog.read_bytes() == project.catalog_before


@pytest.mark.parametrize("changed", ["source", "target"])
def test_concurrent_edit_aborts_installation(project, changed):
    project.mutation = changed
    assert invoke(project) == 1
    assert getattr(project, changed).read_text() == "concurrent edit\n"
    assert project.catalog.read_bytes() == project.catalog_before
    if changed == "source":
        assert project.target.read_bytes() == project.before


def test_catalog_write_failure_rolls_back_yaml(project, monkeypatch):
    original_write = harness.atomic_write

    def write(path, content):
        if path == project.catalog:
            raise OSError("catalog write failed")
        original_write(path, content)

    monkeypatch.setattr(harness, "atomic_write", write)
    assert invoke(project) == 1
    assert project.target.read_bytes() == project.before
    assert project.catalog.read_bytes() == project.catalog_before


def test_dry_run_validates_without_replacing(project):
    assert invoke(project, "--dry-run") == 0
    assert project.target.read_bytes() == project.before
    assert project.catalog.read_bytes() == project.catalog_before
    assert [name for name, _ in project.calls] == ["01-source", "02-contract-1"]
    assert not (project.root / "tool.py").exists()


def test_native_source_refactor_with_updated_provenance_is_allowed(project):
    project.implementation_mutation = True
    assert invoke(project) == 0
    document = yaml.safe_load(project.target.read_text())
    assert document["provenance"]["sources"][0]["digest"] == harness.sha(
        project.source.read_bytes()
    )
    assert (
        project.run / "source-original.py"
    ).read_bytes() != project.source.read_bytes()


def test_invalid_tool_contract_does_not_replace_yaml_or_catalog(project):
    project.tools_invalid = True
    assert invoke(project) == 1
    assert project.target.read_bytes() == project.before
    assert project.catalog.read_bytes() == project.catalog_before
    assert not (project.root / "fixtures-ran").exists()


def test_failed_fixtures_restore_yaml_catalog_and_keep_implementation_for_review(
    project,
):
    project.tests_fail = True
    assert invoke(project) == 1
    assert project.target.read_bytes() == project.before
    assert project.catalog.read_bytes() == project.catalog_before
    assert (project.root / "tool.py").exists()
    verification = json.loads((project.run / "fixture-verification.json").read_text())
    assert verification["passed"] is False
    assert "fixture failed" in (project.run / "03-tools-tests.log").read_text()


def test_fixture_timeout_records_failure_and_restores_yaml_and_catalog(
    project, monkeypatch
):
    original_run = harness.subprocess.run

    def execute(command, **kwargs):
        if command[0] == sys.executable:
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        return original_run(command, **kwargs)

    monkeypatch.setattr(harness.subprocess, "run", execute)
    assert invoke(project) == 1
    assert project.target.read_bytes() == project.before
    assert project.catalog.read_bytes() == project.catalog_before
    verification = json.loads((project.run / "fixture-verification.json").read_text())
    assert verification["passed"] is False
    assert verification["returncode"] is None
    assert "timed out" in verification["error"]


@pytest.mark.parametrize(
    "outcome",
    ["success", "failure", "timeout", "write_failure", "concurrent_edit", "dry_run"],
)
def test_bioagents_registry_is_consistent_during_fixtures_and_rolls_back(
    project, monkeypatch, outcome
):
    document = yaml.safe_load(project.before)
    project.catalog.unlink()  # BioAgents uses registry.json rather than catalog.json.
    registry = project.catalog.with_name("registry.json")
    entry = {
        **{key: document[key] for key in ("namespace", "id", "version")},
        "descriptor": "analyze/workflow.yaml",
        "sha256": harness.sha(project.before).removeprefix("sha256:"),
        "owner": "runtime.py",
    }
    other = {
        **entry,
        "namespace": "other_namespace",
        "descriptor": "other/workflow.yaml",
    }
    harness.save_json(
        registry,
        {
            "schema_version": "bioagents.workflow-skill-projection/v1",
            "authoring_only": True,
            "workflows": [other, entry],
        },
    )
    before = registry.read_bytes()
    # Run a real fixture subprocess against the provisionally installed files.
    project.verifier_source = """import hashlib, json, os
from pathlib import Path
target = Path(os.environ['WORKFLOW_CONTRACT_PATH'])
registry = target.parent.parent / 'registry.json'
data = json.loads(registry.read_text())
assert data['workflows'][1]['sha256'] == hashlib.sha256(target.read_bytes()).hexdigest()
Path('fixtures-ran').write_text('yes')
"""
    if outcome == "failure":
        project.verifier_source += "raise AssertionError('fixture failed')\n"
    if outcome == "concurrent_edit":
        project.verifier_source += "registry.write_text('concurrent edit\\n')\n"
    original_run, original_write = harness.subprocess.run, harness.atomic_write

    def execute(command, **kwargs):
        if outcome == "timeout" and command[0] == sys.executable:
            installed = json.loads(registry.read_text())
            assert installed["workflows"][1]["sha256"] == harness.sha(
                project.target.read_bytes()
            ).removeprefix("sha256:")
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        return original_run(command, **kwargs)

    def write(path, content):
        if outcome == "write_failure" and path == registry:
            raise OSError("registry write failed")
        original_write(path, content)

    monkeypatch.setattr(harness.subprocess, "run", execute)
    monkeypatch.setattr(harness, "atomic_write", write)
    args = ["--registry", str(registry), "--workflow", str(project.target)]
    if outcome == "dry_run":
        args.append("--dry-run")
    assert invoke(project, *args) == (0 if outcome in {"success", "dry_run"} else 1)
    if outcome == "success":
        data = json.loads(registry.read_text())
        assert data["authoring_only"] is True
        assert data["workflows"][0] == other
        assert data["workflows"][1]["owner"] == "runtime.py"
        assert data["workflows"][1]["lifecycle"] == "active"
        assert (project.root / "fixtures-ran").is_file()
        assert (project.run / "backup-1-registry.json").read_bytes() == before
        result = json.loads((project.run / "result.json").read_text())
        assert str(registry) in result["replaced"]
    else:
        assert project.target.read_bytes() == project.before
        assert registry.read_bytes() == (
            b"concurrent edit\n" if outcome == "concurrent_edit" else before
        )


def test_fixture_verification_runs_real_mcp_binding_and_lunar_executor(project):
    project.verifier_source = """import asyncio, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(os.environ["LUNAR_PLATFORM_ROOT"]) / "app/backend"))
from mcp_connections.client import SessionManager
from mcp_connections.models import StdioConfig
from mcp_connections.contracts import workflow_documents, strict_yaml
from mcp_connections.workflow_compiler import compile_workflow
from mcp_connections.execution import execute
from mcp_connections.repository import canonical_json
import hashlib
def asset(path):
    text=Path(path).read_text()
    return {"path":str(path),"content":text,"encoding":"text","sha256":hashlib.sha256(text.encode()).hexdigest()}
async def main():
    descriptor=Path(os.environ["WORKFLOW_CONTRACT_PATH"]).relative_to(Path.cwd())
    assets=[asset(descriptor),asset(Path("runtime.py"))]
    workflow=workflow_documents([str(descriptor)],assets)[0]
    manager=SessionManager()
    async with manager.open("fixture",StdioConfig(command=sys.executable,args=["tool.py"],cwd=str(Path.cwd())),{}) as remote:
        tools=[tool.model_dump(by_alias=True,exclude_none=True) for tool in await remote.tools()]
        compiled=compile_workflow("mcp:fixture",workflow,tools)
        assert compiled["runnable"],compiled["diagnostics"]
        async def authorize(): pass
        result=await execute(compiled,assets,{"request":{"text":"deterministic fixture"}},remote,authorize)
        assert result["status"]=="accepted",result
        assert result["outputs"]=={"candidate":{"text":"deterministic fixture"}}
        assert len(result["calls"])==1
    assert not manager.active
asyncio.run(main())
"""
    assert invoke(project) == 0
    result = json.loads((project.run / "result.json").read_text())
    assert result["fixture_verification"]["passed"] is True


@pytest.mark.parametrize("writable", [False, True])
def test_cli_scopes_write_access_to_implementation_pass(
    tmp_path, monkeypatch, writable
):
    captured = {}

    def execute(command, **kwargs):
        captured.update(command=command, options=kwargs)
        output = command[command.index("--output-last-message") + 1]
        harness.save_json(harness.Path(output), {"answer": "done"})
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(harness.subprocess, "run", execute)
    args = SimpleNamespace(
        run_dir=tmp_path,
        project=tmp_path,
        codex="codex",
        model=None,
        ignore_user_config=True,
        timeout=600,
    )
    assert harness.codex(
        args,
        "test",
        "Read source",
        harness.response_schema("answer"),
        writable=writable,
    ) == {"answer": "done"}
    command = captured["command"]
    assert command[command.index("--sandbox") + 1] == (
        "workspace-write" if writable else "read-only"
    )
    assert ("--add-dir" in command) is writable
    assert "--ignore-user-config" in command
    assert captured["options"]["input"] == "Read source"
