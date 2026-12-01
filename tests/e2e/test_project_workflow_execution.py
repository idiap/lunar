# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Real source-owned BioAgents execution; no fixture handlers replace native code.

The pharmaceutical cases cover one opaque controller's three source routes.
The complete-inventory gate explicitly fails until all other required identities
have genuine scenarios; these three cases cannot qualify the remaining catalog.
"""

import asyncio
import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

import pytest

from mcp_connections.client import SessionManager
from mcp_connections.bioagents import source_digest
from mcp_connections.contracts import workflow_documents
from mcp_connections.execution import execute
from mcp_connections.workflow_compiler import compile_workflow
from test_project_mcp_catalogs import project_connection
from test_bioagents_lmdln_scope import (
    test_bioagents_lmdln_draft_preserves_declared_runtime_and_metadata_reads as test_bioagents_lmdln_draft_preserves_declared_runtime_and_metadata_reads,
)
from test_bioagents_local_skill_boundaries import (
    test_bioagents_local_skill_preserves_source_and_rejects_provider_execution as test_bioagents_local_skill_preserves_source_and_rejects_provider_execution,
)
from test_bioagents_mechanistic_execution import (
    test_bioagents_mechanistic_controller_real_prism_and_mcp as test_bioagents_mechanistic_controller_real_prism_and_mcp,
)

pytestmark = pytest.mark.e2e

ROUTES = {
    "clone": "mab-clone-to-fed-batch-strategy",
    "capture": "protein-a-capture-development",
    "deviation": "pharmaceutical-batch-deviation-investigation",
}


def root_path():
    roots = json.loads(os.environ.get("LUNAR_MCP_PROJECT_ROOTS", "{}"))
    return Path(
        roots.get("bioagents", "/Users/danilomgusicuma/Developer/idiap/bioagents")
    ).resolve()


def file_digest(path):
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("route", ROUTES)
def test_bioagents_pharmaceutical_controller_real_prism_and_mcp(route, tmp_path):
    root = root_path()
    original = root / (
        "artifacts/runs/pharmaceutical-process/migration-"
        + route
        + "-20261023t165223z/source-comparison.json"
    )
    assert (
        original.is_file()
    ), "Original-source expectations must be frozen before replacement execution"
    expected = json.loads(original.read_text())
    assert expected["original_source_verified"] is True
    assert (
        expected["original_source_revision"]
        == "6e713dc9e02d4c3e7f948060e7f17ad42bb456be"
    )
    for dependency in expected["expected_native_dependencies"]:
        assert (
            file_digest(root / dependency["path"]) == "sha256:" + dependency["sha256"]
        ), dependency["path"]
    fixture = root / expected["fixture"]
    assert file_digest(fixture) == expected["fixture_digest"]
    run_name = "lunar-migration-" + route + "-" + uuid4().hex
    output = root / "artifacts/runs/pharmaceutical-process" / run_name
    output.mkdir(parents=True, exist_ok=False)
    definition = project_connection("bioagents")
    credentials = {
        **definition.credentials,
        "BIOAGENTS_MCP_ENABLE_CONTROLLED_CLI": "true",
        "BIOAGENTS_MCP_INPUT_ROOTS": json.dumps([str(fixture.parent)]),
        "BIOAGENTS_MCP_WRITE_ROOTS": json.dumps([str(output)]),
    }

    async def scenario():
        manager = SessionManager()
        async with manager.open(
            "bioagents-runtime", definition.config, credentials
        ) as remote:
            tools = [
                tool.model_dump(mode="json", by_alias=True, exclude_none=True)
                for tool in await remote.tools()
            ]
            document = (
                await remote.call(
                    "get_workflow_contract",
                    {"workflow": "pharmaceutical-process", "namespace": "bioagents"},
                )
            )["contract"]
            descriptor = "catalog/workflows/contracts/native/pharmaceutical-process/workflow.yaml"
            assets = [
                await remote.call("read_agent_asset", {"path": path})
                for path in [
                    descriptor,
                    *[source["path"] for source in document["provenance"]["sources"]],
                ]
            ]
            received = workflow_documents([descriptor], assets)[0]
            assert received["contract"] == document
            received["native_environment"] = await remote.call(
                "get_native_runtime_profile", {"workflow": "pharmaceutical-process"}
            )
            selected = compile_workflow("mcp:bioagents-acceptance", received, tools)
            assert selected["runnable"], selected["diagnostics"]
            arguments = [ROUTES[route], "--input", str(fixture), "--run-id", run_name]
            plan = await remote.call(
                "prepare_native_workflow",
                {
                    "request": {
                        "workflow": "pharmaceutical-process",
                        "operation": "run-reference-workflow",
                        "argv": arguments,
                    }
                },
            )
            assert plan["status"] == "ready_for_explicit_acceptance", plan[
                "blocking_reasons"
            ]
            assert plan["execution_performed"] is False

            async def authorize():
                return None  # This test owns its explicit, isolated source selection.

            result = await execute(
                selected,
                assets,
                {"request": arguments, "accepted_plan_digest": plan["digest"]},
                remote,
                authorize,
            )
        assert not manager.active
        assert result["status"] == "accepted", result["calls"]
        assert result["outputs"] == {"result": 0}
        assert result["execution_performed"] is True
        assert len(result["calls"]) == 1
        call = result["calls"][0]
        assert call["native_status"] == "completed"
        assert call["native_receipt"]["environment"]["profile"]["verified"] is True
        assert result["runtime"]["effect_records"] and result["runtime"]["provenance"]
        assert (
            source_digest(json.loads((output / "result.json").read_text()))
            == expected["expected_result_digest"]
        )
        assert (output / "result.json").read_bytes() == (
            original.parent / "result.json"
        ).read_bytes()
        assert file_digest(output / "report.md") == expected["expected_report_digest"]
        for path, digest in call["native_receipt"]["output_artifact_digests"].items():
            assert file_digest(root / path) == digest
        comparison = {
            **expected,
            "observed_result_digest": source_digest(
                json.loads((output / "result.json").read_text())
            ),
            "observed_report_digest": file_digest(output / "report.md"),
            "json_result_equal": True,
            "report_bytes_equal": True,
        }
        evidence = {
            "schema_version": "bioagents.lunar-native-execution-case/v1",
            "scope": "opaque_native_pharmaceutical_fixture_route",
            "source_workflow": ROUTES[route],
            "original_expectation": {
                "path": original.relative_to(root).as_posix(),
                "digest": file_digest(original),
            },
            "selected_contract": document,
            "selected_runtime_profile": received["native_environment"],
            "qualification_diagnostics": selected["diagnostics"],
            "prism_source_hash": selected["prism_source_hash"],
            "invocation_plan": plan,
            "execution": result,
            "source_comparison": comparison,
            "native_output_root": output.relative_to(root).as_posix(),
            "application_api_execution_performed": False,
            "ui_execution_performed": False,
            "provider_execution_required": False,
        }
        (output / "lunar-execution.json").write_text(
            json.dumps(evidence, indent=2, sort_keys=True) + "\n"
        )
        (tmp_path / "bioagents-runtime-receipt.json").write_text(
            json.dumps(
                {
                    "run": output.relative_to(root).as_posix(),
                    "receipt_digest": file_digest(output / "lunar-execution.json"),
                },
                indent=2,
            )
            + "\n"
        )

    asyncio.run(scenario())


def test_bioagents_complete_inventory_has_runtime_acceptance():
    async def scenario():
        definition = project_connection("bioagents")
        async with SessionManager().open(
            "bioagents-inventory-gate", definition.config, definition.credentials
        ) as remote:
            registry = await remote.call("list_workflow_contracts")
        # This checks registered scenario coverage, not successful execution.
        # The full command must also run every corresponding real case below.
        native_cases = {
            ("bioagents", "melanoma_single_cell_mechanistic_workflow"),
            ("bioagents", "biostatistical_experimental_design_workflow"),
            ("bioagents", "pharmaceutical_process_workflow"),
            ("bioagents", "workflow_methodology_description_workflow"),
            ("bioagents", "biomedical_research_ethics_workflow"),
        }
        local_cases = {
            ("bioagents_skills", "biomni_agent_workflow"),
            ("bioagents_skills", "perturbgen_pretrained_workflow"),
        }
        capture = json.loads(
            (
                root_path() / "artifacts/runs/workflow-execution-migration/"
                "original-planning-20261023T224011Z/capture.json"
            ).read_text()
        )
        planning_cases = {case["subworkflow"] for case in capture["cases"]}
        missing = []
        for row in registry["workflows"]:
            identity = row["namespace"], row["id"]
            covered = (
                identity in native_cases
                or identity in local_cases
                or (
                    row["namespace"] == "bioagents_compositions"
                    and Path(row["owner"]).stem in planning_cases
                )
            )
            if not covered:
                missing.append(
                    row["namespace"] + "/" + row["id"] + "@" + row["version"]
                )
        assert (
            not missing
        ), "Required acceptance scenarios remain unimplemented: " + ", ".join(missing)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "workflow", ["pharmaceutical-process", "melanoma-single-cell-mechanistic"]
)
def test_bioagents_application_browser_execution_and_chat_selection(
    e2e_database_url, tmp_path, monkeypatch, workflow
):
    """The actual browser/API/DB source selection reaches the owned native CLI."""
    import importlib
    import asyncpg
    import auth
    import modules.common as common
    from mcp_connections import service
    from playwright.sync_api import expect
    from test_package_browser import browser_session

    for module in (auth, common):
        monkeypatch.setattr(module, "DATABASE_URL", e2e_database_url)
    monkeypatch.setenv("LUNAR_PACKAGE_STORAGE_ROOT", str(tmp_path / "store"))
    owner, chat_id = uuid4(), uuid4()

    async def setup():
        connection = await asyncpg.connect(e2e_database_url)
        try:
            await connection.execute(
                "INSERT INTO users(id,email,password_hash,email_verified_at) VALUES($1,$2,'disabled',NOW())",
                owner,
                str(owner) + "@example.invalid",
            )
            await connection.execute(
                "INSERT INTO chats(id,user_id,title,messages,package_sources) VALUES($1,$2,'BioAgents source selection','[]'::jsonb,'[]'::jsonb)",
                chat_id,
                owner,
            )
            return await auth.create_session(owner)
        finally:
            await connection.close()

    token = asyncio.run(setup())
    sync_errors = []
    diagnostic = service.safe_diagnostic

    def observe_failure(error, credentials):
        # Record only exception taxonomy, never native data or credentials.
        sync_errors.append(type(error).__name__)
        return diagnostic(error, credentials)

    monkeypatch.setattr(service, "safe_diagnostic", observe_failure)
    root = root_path()
    if workflow == "pharmaceutical-process":
        fixture = root / "benchmarks/pharmaceutical_process/base-fixtures.json"
        operation = "run-reference-workflow"
        workflow_name = "pharmaceutical_process_workflow"
    else:
        fixture = (
            root
            / "artifacts/runs/workflow-execution-migration/original-mechanistic-20261024T012748Z/plan-full/inputs/request.json"
        )
        operation = "plan"
        workflow_name = "melanoma_single_cell_mechanistic_workflow"
    run_name = "lunar-ui-migration-" + uuid4().hex
    output = root / "artifacts/runs" / workflow / run_name
    output.mkdir(parents=True, exist_ok=False)
    definition = project_connection("bioagents")
    credentials = {
        **definition.credentials,
        "BIOAGENTS_MCP_ENABLE_CONTROLLED_CLI": "true",
        "BIOAGENTS_MCP_INPUT_ROOTS": json.dumps([str(fixture.parent)]),
        "BIOAGENTS_MCP_WRITE_ROOTS": json.dumps([str(output)]),
    }
    if workflow == "pharmaceutical-process":
        arguments = [ROUTES["clone"], "--input", str(fixture), "--run-id", run_name]
    else:
        cache = output / "cache"
        credentials["BIOAGENTS_MCP_WRITE_ROOTS"] = json.dumps([str(output), str(cache)])
        credentials["BIOAGENTS_MCP_CACHE_ROOT"] = str(cache)
        arguments = ["--request", str(fixture)]
    browser_evidence = output.parent / (run_name + "-browser")
    browser_evidence.mkdir()

    async def prepare():
        async with SessionManager().open(
            "bioagents-ui-plan", definition.config, credentials
        ) as remote:
            return await remote.call(
                "prepare_native_workflow",
                {
                    "request": {
                        "workflow": workflow,
                        "operation": operation,
                        "argv": arguments,
                    }
                },
            )

    plan = asyncio.run(prepare())
    assert plan["status"] == "ready_for_explicit_acceptance"
    import server

    application = importlib.reload(server).app
    name = "BioAgents source acceptance"
    with browser_session(application, tmp_path, token) as (page, errors, url):
        page.goto(url + "/repository")
        page.get_by_role("link", name="Add MCP connection", exact=True).click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_label("Name", exact=True).fill(name)
        dialog.get_by_label("Command", exact=True).fill(definition.config.command)
        dialog.get_by_label("Arguments (JSON array)", exact=True).fill(
            json.dumps(definition.config.args)
        )
        dialog.get_by_label("Working directory", exact=True).fill(
            definition.config.cwd or str(root)
        )
        dialog.get_by_label("Environment overrides (JSON object)", exact=True).fill(
            json.dumps(credentials)
        )
        with page.expect_response(
            lambda response: response.url.endswith("/api/mcp-connections")
            and response.request.method == "POST"
        ) as accepted:
            dialog.get_by_role("button", name="Add connection", exact=True).click()
        assert accepted.value.status == 202, accepted.value.text()
        connection_id = accepted.value.json()["id"]
        base = "/api/mcp-connections/" + connection_id
        card = page.get_by_role("article", name=name, exact=True)
        # Full source-owned asset discovery/compilation remains read-only and
        # includes the complete catalog, rather than a test-only subset server.
        import time

        deadline = time.monotonic() + 900
        while True:
            state = page.request.get(base).json()
            if state["sync_state"] not in {"pending", "syncing"}:
                assert state["sync_state"] == "ready", {
                    "state": state["sync_state"],
                    "error_types": sync_errors,
                }
                break
            assert (
                time.monotonic() < deadline
            ), "Complete BioAgents catalog synchronization exceeded its acceptance budget"
            page.wait_for_timeout(1000)
        expect(card.get_by_role("status")).to_have_text("Catalog ready", timeout=15000)
        assert not list(output.iterdir()), "Catalog discovery started native execution"
        snapshot = page.request.get(base + "/catalog").json()
        catalog = snapshot["inventory"]
        assert len(catalog["workflows"]) == 47
        source = catalog["source_id"]
        page.get_by_role("link", name="Workflows", exact=True).click()
        page.get_by_role("link").filter(has_text=workflow_name).click()
        expect(
            page.get_by_role("heading", name=workflow_name, exact=True)
        ).to_be_visible()
        expect(page.locator(".react-flow")).to_be_visible()
        page.get_by_role("tab", name="Runs", exact=True).click()
        for index, argument in enumerate(arguments):
            page.get_by_role("button", name="Add item", exact=True).click()
            page.locator('input[id$="_request_' + str(index) + '"]').fill(argument)
        if workflow == "melanoma-single-cell-mechanistic":
            selector = page.locator('select[id$="_operation"]')
            selector.select_option(label="run")
            selector.select_option(label="plan")
        digest_input = page.locator('input[id$="_accepted_plan_digest"]')
        digest_input.fill(plan["digest"])
        page.get_by_role("button", name="Run workflow", exact=True).click()
        expect(page.get_by_role("heading", name="Completed", exact=True)).to_be_visible(
            timeout=60000
        )
        history = page.request.get(base + "/runs").json()["runs"]
        assert len(history) == 1
        run = page.request.get(base + "/runs/" + history[0]["id"]).json()
        assert run["state"] == "completed" and run["revision_id"] == snapshot["id"]
        assert run["result"]["execution_performed"] is True
        assert run["result"]["outputs"] == {"result": 0}
        assert (
            run["result"]["calls"][0]["native_receipt"]["environment"]["profile"][
                "verified"
            ]
            is True
        )
        receipt = run["result"]["calls"][0]["native_receipt"]
        if workflow == "pharmaceutical-process":
            original = (
                root
                / "artifacts/runs/pharmaceutical-process/migration-clone-20261023t165223z"
            )
            assert (output / "result.json").read_bytes() == (
                original / "result.json"
            ).read_bytes()
            assert (output / "report.md").read_bytes() == (
                original / "report.md"
            ).read_bytes()
        else:
            assert receipt["operation"] == "plan"
            assert receipt["source_disposition"] == "ready"
            assert receipt["operation_scope"]["write_roots"] == []
            assert receipt["operation_scope"]["runtime_cache_root"] is None
            assert receipt["operation_scope"]["joblib_semaphores"] is False
            assert receipt["scientific_conclusion_verified"] is False
            assert not list(
                output.iterdir()
            ), "Read-only planning wrote workflow outputs"
        page.screenshot(
            path=str(browser_evidence / "bioagents-native-completed.png"),
            full_page=True,
        )
        # Invalid acceptance reaches no native process and must remain blocked in
        # the durable API and the actual browser, rather than becoming success.
        digest_input.fill("sha256:" + "0" * 64)
        page.get_by_role("button", name="Run workflow", exact=True).click()
        expect(page.get_by_role("heading", name="Blocked", exact=True)).to_be_visible(
            timeout=60000
        )
        history = page.request.get(base + "/runs").json()["runs"]
        assert len(history) == 2
        blocked = page.request.get(base + "/runs/" + history[0]["id"]).json()
        assert blocked["state"] == "blocked"
        assert blocked["result"]["execution_performed"] is False
        assert blocked["result"]["outputs"] is None
        page.screenshot(
            path=str(browser_evidence / "bioagents-native-blocked.png"), full_page=True
        )
        page.goto(url + "/chat/" + str(chat_id))
        page.get_by_role("button", name="Packages", exact=False).click()
        packages = page.get_by_role("dialog", name="Packages for this chat")
        packages.get_by_role("checkbox", name=name, exact=False).check()
        packages.get_by_role("button", name="Save packages", exact=True).click()
        expect(packages).not_to_be_visible()
        assert page.request.get("/api/chats/" + str(chat_id) + "/packages").json()[
            "sources"
        ] == [source]
        page.reload()
        page.get_by_role("button", name="Packages", exact=False).click()
        packages = page.get_by_role("dialog", name="Packages for this chat")
        expect(packages.get_by_role("checkbox", name=name, exact=False)).to_be_checked()
        packages.get_by_role("checkbox", name=name, exact=False).uncheck()
        packages.get_by_role("button", name="Save packages", exact=True).click()
        expect(packages).not_to_be_visible()
        assert (
            page.request.get("/api/chats/" + str(chat_id) + "/packages").json()[
                "sources"
            ]
            == []
        )
        assert len(page.request.get(base + "/runs").json()["runs"]) == 2
        assert not errors, errors
        evidence = {
            "schema_version": "bioagents.lunar-application-execution/v1",
            "scope": workflow + "_with_chat_source_selection",
            "browser_evidence": str(browser_evidence.relative_to(root)),
            "connection_id": connection_id,
            "source_id": source,
            "revision_id": snapshot["id"],
            "selected_workflow": next(
                w["native_id"]
                for w in catalog["workflows"]
                if w["contract"]["id"] == workflow_name
            ),
            "native_run": run,
            "blocked_run": blocked,
            "chat_selection_persisted_and_revoked": True,
            "provider_execution_performed": False,
        }
        (output / "lunar-application-execution.json").write_text(
            json.dumps(evidence, indent=2, sort_keys=True) + "\n"
        )


@pytest.mark.parametrize("projection", ["overview", "full_methods"])
def test_bioagents_methodology_controller_real_prism_and_mcp(projection, tmp_path):
    """All four native operations preserve original results and report bytes."""
    import shutil
    import subprocess

    root = root_path()
    original_capture = (
        root
        / "artifacts/runs/workflow-execution-migration/original-methodology-20261023/capture.json"
    )
    frozen = json.loads(original_capture.read_text())
    case = next(case for case in frozen["cases"] if case["projection"] == projection)
    for name, digest in case["input_digests"].items():
        assert file_digest(root / name) == digest, name
    output = (
        root
        / "artifacts/runs/workflow-methodology"
        / ("lunar-methodology-" + uuid4().hex)
    )
    output.mkdir(parents=True, exist_ok=False)
    inputs = output / "inputs"
    inputs.mkdir()
    bundle = output / "bundle"
    request = json.loads((root / case["input_root"] / "request.json").read_text())
    # This is a test-side source review, not an execution adapter. The immutable
    # old request stays pinned; a new caller fixture is permitted only after the
    # exhaustive registry/source comparison rejects every unrelated change.
    review_program = """
import json,sys
from pathlib import Path
root=Path(sys.argv[1])
sys.path.insert(0,str(root/'tests/workflow_execution'))
from baseline_sources import assert_original_source_digests, repin_unchanged_methodology_subject
capture=json.loads(Path(sys.argv[2]).read_text())
assert_original_source_digests(root,capture['sources'])
request=json.load(sys.stdin)
review=repin_unchanged_methodology_subject(root,request)
print(json.dumps({'request':request,'review':review}))
"""
    reviewed = subprocess.run(
        [
            str(root / ".venv/bin/python"),
            "-c",
            review_program,
            str(root),
            str(original_capture),
        ],
        input=json.dumps(request),
        text=True,
        capture_output=True,
        check=True,
    )
    reviewed = json.loads(reviewed.stdout)
    request, source_pin_review = reviewed["request"], reviewed["review"]
    source_pin_review["verifier_digest"] = file_digest(
        root / "tests/workflow_execution/baseline_sources.py"
    )
    request["output_root"] = bundle.relative_to(root).as_posix()
    (inputs / "request.json").write_text(json.dumps(request, sort_keys=True))
    shutil.copyfile(root / case["input_root"] / "context.json", inputs / "context.json")
    originals = []
    for operation in ["plan", "build", "verify", "inspect"]:
        arguments = (
            [
                "--request",
                str(inputs / "request.json"),
                "--pseudonymization-context",
                str(inputs / "context.json"),
            ]
            if operation in {"plan", "build"}
            else ["--bundle", str(bundle)]
        )
        if operation == "build":
            arguments.append("--authorize-write")
        command = [
            str(root / ".venv/bin/python"),
            "-m",
            "catalog.workflows.public.workflow_methodology_description.cli",
            operation,
            *arguments,
        ]
        response = subprocess.run(
            command, cwd=root, capture_output=True, text=True, timeout=120, check=True
        )
        originals.append(
            {
                "operation": operation,
                "argv": arguments,
                "command": command,
                "exit_code": response.returncode,
                "result": json.loads(response.stdout),
            }
        )
    expected = tmp_path / "original-methodology"
    shutil.copytree(bundle, expected)
    shutil.rmtree(bundle)
    definition = project_connection("bioagents")
    credentials = {
        **definition.credentials,
        "BIOAGENTS_MCP_ENABLE_CONTROLLED_CLI": "true",
        "BIOAGENTS_MCP_INPUT_ROOTS": json.dumps([str(inputs), str(output)]),
        "BIOAGENTS_MCP_WRITE_ROOTS": json.dumps([str(output)]),
    }

    async def scenario():
        manager = SessionManager()
        cases = []
        async with manager.open(
            "bioagents-methodology-runtime", definition.config, credentials
        ) as remote:
            tools = [
                tool.model_dump(mode="json", by_alias=True, exclude_none=True)
                for tool in await remote.tools()
            ]
            document = (
                await remote.call(
                    "get_workflow_contract",
                    {
                        "workflow": "workflow-methodology-description",
                        "namespace": "bioagents",
                    },
                )
            )["contract"]
            descriptor = "catalog/workflows/contracts/native/workflow-methodology-description/workflow.yaml"
            assets = [
                await remote.call("read_agent_asset", {"path": path})
                for path in [
                    descriptor,
                    *[source["path"] for source in document["provenance"]["sources"]],
                ]
            ]
            received = workflow_documents([descriptor], assets)[0]
            received["native_environment"] = await remote.call(
                "get_native_runtime_profile",
                {"workflow": "workflow-methodology-description"},
            )
            selected = compile_workflow(
                "mcp:bioagents-methodology-acceptance", received, tools
            )
            assert selected["runnable"], selected["diagnostics"]
            native_responses = []

            class RecordingRemote:
                def __getattr__(self, name):
                    return getattr(remote, name)

                async def call(self, name, arguments):
                    response = await remote.call(name, arguments)
                    if name == "execute_native_workflow":
                        native_responses.append(response)
                    return response

            for original in originals:
                plan = await remote.call(
                    "prepare_native_workflow",
                    {
                        "request": {
                            "workflow": "workflow-methodology-description",
                            "operation": original["operation"],
                            "argv": original["argv"],
                        }
                    },
                )
                assert plan["status"] == "ready_for_explicit_acceptance", plan[
                    "blocking_reasons"
                ]

                async def authorize():
                    return None  # This test owns this explicit, isolated source call.

                result = await execute(
                    selected,
                    assets,
                    {
                        "request": original["argv"],
                        "operation": original["operation"],
                        "accepted_plan_digest": plan["digest"],
                    },
                    RecordingRemote(),
                    authorize,
                )
                assert result["status"] == "accepted", result["calls"]
                assert result["outputs"] == {"result": 0}
                assert len(result["calls"]) == 1
                call = result["calls"][0]
                assert call["native_status"] == "completed"
                assert (
                    call["native_receipt"]["environment"]["profile"]["verified"] is True
                )
                if original["operation"] != "build":
                    assert (
                        call["native_receipt"]["operation_scope"]["write_roots"] == []
                    )
                native = native_responses[-1]
                assert native["receipt"] == call["native_receipt"]
                assert json.loads(native["stdout"]) == original["result"]
                cases.append(
                    {
                        "operation": original["operation"],
                        "original": original,
                        "invocation_plan": plan,
                        "execution": result,
                        "native_response": native,
                    }
                )
            assert len(native_responses) == 4
        assert not manager.active
        for path in expected.rglob("*"):
            if path.is_file():
                assert (
                    bundle / path.relative_to(expected)
                ).read_bytes() == path.read_bytes()
        shutil.copytree(expected, output / "original-artifacts")
        evidence = {
            "schema_version": "bioagents.lunar-methodology-execution-case/v1",
            "scope": "all_four_native_methodology_operations",
            "projection": projection,
            "source_pin_review": source_pin_review,
            "original_capture": {
                "path": original_capture.relative_to(root).as_posix(),
                "digest": file_digest(original_capture),
            },
            "selected_contract": document,
            "runtime_profile": received["native_environment"],
            "qualification_diagnostics": selected["diagnostics"],
            "cases": cases,
            "all_artifact_bytes_equal": True,
            "full_inventory_accepted": False,
            "application_api_execution_performed": False,
            "ui_execution_performed": False,
        }
        (output / "lunar-execution.json").write_text(
            json.dumps(evidence, indent=2, sort_keys=True) + "\n"
        )

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "case_name", ["partial-pre-review", "unreviewed-bundle", "stale-plan"]
)
def test_bioagents_ethics_controller_real_prism_and_mcp(case_name):
    root = root_path()
    capture_path = (
        root
        / "artifacts/runs/workflow-execution-migration/original-ethics-20261023t223200z/capture.json"
    )
    capture = json.loads(capture_path.read_text())
    for name, digest in capture["sources"].items():
        assert file_digest(root / name) == digest, name
    case = next(case for case in capture["cases"] if case["scenario"] == case_name)
    for name, digest in case["input_digests"].items():
        assert file_digest(root / name) == digest, name
    output = (
        root
        / "artifacts/runs/biomedical-research-ethics"
        / ("lunar-acceptance-" + uuid4().hex)
    )
    definition = project_connection("bioagents")
    credentials = {
        **definition.credentials,
        "BIOAGENTS_MCP_ENABLE_CONTROLLED_CLI": "true",
        "BIOAGENTS_MCP_INPUT_ROOTS": json.dumps([str(capture_path.parent)]),
        "BIOAGENTS_MCP_WRITE_ROOTS": json.dumps([str(output)]),
    }

    async def scenario():
        manager = SessionManager()
        async with manager.open(
            "bioagents-ethics-runtime", definition.config, credentials
        ) as remote:
            tools = [
                tool.model_dump(mode="json", by_alias=True, exclude_none=True)
                for tool in await remote.tools()
            ]
            document = (
                await remote.call(
                    "get_workflow_contract",
                    {
                        "workflow": "biomedical-research-ethics",
                        "namespace": "bioagents",
                    },
                )
            )["contract"]
            descriptor = "catalog/workflows/contracts/native/biomedical-research-ethics/workflow.yaml"
            assets = [
                await remote.call("read_agent_asset", {"path": path})
                for path in [
                    descriptor,
                    *[source["path"] for source in document["provenance"]["sources"]],
                ]
            ]
            received = workflow_documents([descriptor], assets)[0]
            received["native_environment"] = await remote.call(
                "get_native_runtime_profile", {"workflow": "biomedical-research-ethics"}
            )
            selected = compile_workflow(
                "mcp:bioagents-ethics-acceptance", received, tools
            )
            assert selected["runnable"], selected["diagnostics"]
            argv = [
                "--request",
                str(root / case["input"]),
                "--accepted-plan-digest",
                case["accepted_native_plan_digest"],
                "--run-id",
                output.name,
            ]
            plan = await remote.call(
                "prepare_native_workflow",
                {
                    "request": {
                        "workflow": "biomedical-research-ethics",
                        "operation": "run",
                        "argv": argv,
                    }
                },
            )
            assert plan["status"] == "ready_for_explicit_acceptance", plan[
                "blocking_reasons"
            ]

            async def authorize():
                return None

            result = await execute(
                selected,
                assets,
                {"request": argv, "accepted_plan_digest": plan["digest"]},
                remote,
                authorize,
            )
        assert not manager.active
        assert len(result["calls"]) == 1
        receipt = result["calls"][0]["native_receipt"]
        assert receipt["process_started"] is True
        assert receipt["scientific_conclusion_verified"] is False
        actual = {
            str(path.relative_to(output)): file_digest(path)
            for path in output.rglob("*")
            if path.is_file()
        }
        assert actual == case["artifacts"]
        if case_name == "stale-plan":
            assert result["status"] != "accepted"
            assert result["outputs"] is None
            assert receipt["status"] == "failed"
            assert receipt["output_digest"] == source_digest(2)
        else:
            assert result["status"] == "accepted", result
            assert result["outputs"] == {"result": 0}
            assert receipt["status"] == "completed"
            expected_path = root / case["expected_root"] / "run-manifest.json"
            assert (
                output / "run-manifest.json"
            ).read_bytes() == expected_path.read_bytes()
            manifest = json.loads(expected_path.read_text())
            assert receipt["source_disposition"] == manifest["terminal_state"]
            assert manifest["approval_or_authorization_issued"] is False
        output.mkdir(exist_ok=True)
        (output / "lunar-execution.json").write_text(
            json.dumps(
                {
                    "schema_version": "bioagents.lunar-ethics-execution-case/v1",
                    "scope": "source_ethics_intake_and_native_rejection_only",
                    "scenario": case_name,
                    "original_capture": {
                        "path": str(capture_path.relative_to(root)),
                        "digest": file_digest(capture_path),
                    },
                    "selected_contract": document,
                    "selected_runtime_profile": received["native_environment"],
                    "qualification_diagnostics": selected["diagnostics"],
                    "invocation_plan": plan,
                    "execution": result,
                    "artifact_bytes_equal": True,
                    "scientific_assessment_performed": False,
                    "full_inventory_accepted": False,
                    "application_api_execution_performed": False,
                    "ui_execution_performed": False,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n"
        )

    asyncio.run(scenario())


def test_bioagents_planning_compositions_preserve_original_mcp_boundary():
    """All source planning identities retain plans and reject scientific execution."""
    import posixpath
    from mcp_connections.contracts import asset_bytes
    from mcp_connections.execution import ExecutionRejected

    root = root_path()
    capture_path = (
        root
        / "artifacts/runs/workflow-execution-migration/original-planning-20261023T224011Z/capture.json"
    )
    capture = json.loads(capture_path.read_text())
    for name, expected in capture["sources"].items():
        assert file_digest(root / name) == expected, name
    definition = project_connection("bioagents")

    async def scenario():
        evidence = []
        manager = SessionManager()
        async with manager.open(
            "bioagents-planning-acceptance", definition.config, definition.credentials
        ) as remote:
            registry = await remote.call("list_workflow_contracts")
            rows = [
                row
                for row in registry["workflows"]
                if row["namespace"] == "bioagents_compositions"
            ]
            assert {Path(row["owner"]).stem for row in rows} == {
                case["subworkflow"] for case in capture["cases"]
            }
            tools = [
                tool.model_dump(mode="json", by_alias=True, exclude_none=True)
                for tool in await remote.tools()
            ]
            assets = {}

            async def read(path):
                if path not in assets:
                    assets[path] = await remote.call("read_agent_asset", {"path": path})
                    asset_bytes(assets[path])
                return assets[path]

            def references(value):
                if isinstance(value, dict):
                    if isinstance(value.get("$ref"), str):
                        yield value["$ref"]
                    for child in value.values():
                        yield from references(child)
                elif isinstance(value, list):
                    for child in value:
                        yield from references(child)

            for row in rows:
                document = (
                    await remote.call(
                        "get_workflow_contract",
                        {key: row[key] for key in ("namespace", "version")}
                        | {"workflow": row["id"]},
                    )
                )["contract"]
                descriptor = "catalog/workflows/contracts/" + row["descriptor"]
                for path in [
                    descriptor,
                    *[source["path"] for source in document["provenance"]["sources"]],
                ]:
                    await read(path)
                pending = [
                    posixpath.normpath(
                        posixpath.join(
                            posixpath.dirname(descriptor),
                            value["schema"].split("#", 1)[0],
                        )
                    )
                    for value in document["types"].values()
                    if isinstance(value["schema"], str)
                ]
                seen = set()
                while pending:
                    path = pending.pop()
                    if path in seen:
                        continue
                    seen.add(path)
                    schema = json.loads(asset_bytes(await read(path)))
                    for ref in references(schema):
                        target = ref.split("#", 1)[0]
                        if target:
                            pending.append(
                                posixpath.normpath(
                                    posixpath.join(posixpath.dirname(path), target)
                                )
                            )
                received = workflow_documents([descriptor], list(assets.values()))[0]
                assert received["contract"] == document
                assert document["lifecycle"] == "draft"
                selected = compile_workflow(
                    "mcp:bioagents-planning-acceptance", received, tools
                )
                assert selected["runnable"] is False
                cases = [
                    case
                    for case in capture["cases"]
                    if case["subworkflow"] == Path(row["owner"]).stem
                ]
                observed = []
                for case in cases:
                    expected_path = root / case["expected_root"] / "plan.json"
                    assert file_digest(expected_path) == case["artifacts"]["plan.json"]
                    plan = await remote.call(
                        "plan_subworkflow",
                        {"subworkflow_id": case["subworkflow"], **case["arguments"]},
                    )
                    assert plan == json.loads(expected_path.read_text())
                    assert plan["dry_run"] is True
                    observed.append({"scenario": case["scenario"], "plan": plan})

                async def forbid_authorization():
                    raise AssertionError(
                        "A planning-only identity reached execution authorization"
                    )

                with pytest.raises(
                    ExecutionRejected, match="no qualified executable MCP binding"
                ):
                    await execute(
                        selected,
                        list(assets.values()),
                        {},
                        remote,
                        forbid_authorization,
                    )
                evidence.append(
                    {
                        "identity": {
                            key: document[key] for key in ("namespace", "id", "version")
                        },
                        "definition_digest": source_digest(document),
                        "diagnostics": selected["diagnostics"],
                        "plans": observed,
                        "execution_rejected": True,
                    }
                )
        assert not manager.active
        output = (
            root
            / "artifacts/runs/workflow-execution-migration"
            / ("lunar-planning-" + uuid4().hex)
        )
        output.mkdir()
        (output / "run.json").write_text(
            json.dumps(
                {
                    "schema_version": "bioagents.lunar-planning-acceptance/v1",
                    "scope": "all original planning-only composition APIs; no scientific leaf execution",
                    "original_capture": {
                        "path": str(capture_path.relative_to(root)),
                        "digest": file_digest(capture_path),
                    },
                    "workflows": evidence,
                    "received_asset_digests": {
                        path: asset["sha256"] for path, asset in assets.items()
                    },
                    "full_inventory_accepted": False,
                    "scientific_execution_performed": False,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n"
        )

    asyncio.run(scenario())


def test_bioagents_drug_draft_preserves_operation_provenance_scope():
    """Qualify observed scopes without granting execution to an unfinished batch."""
    from copy import deepcopy
    from mcp_connections.bioagents import qualify_cli
    from mcp_connections.client import MCPConnectionError
    from mcp_connections.execution import ExecutionRejected

    root = root_path()
    output = (
        root
        / "artifacts/runs/drug-repurposing-coherence"
        / ("lunar-draft-scope-" + uuid4().hex)
    )
    output.mkdir()
    definition = project_connection("bioagents")
    credentials = {
        **definition.credentials,
        "BIOAGENTS_MCP_ENABLE_CONTROLLED_CLI": "true",
        "BIOAGENTS_MCP_WRITE_ROOTS": json.dumps([str(output)]),
    }

    async def scenario():
        async with SessionManager().open(
            "bioagents-drug-draft-scope", definition.config, credentials
        ) as remote:
            tools = [
                tool.model_dump(mode="json", by_alias=True, exclude_none=True)
                for tool in await remote.tools()
            ]
            advertised = {tool["name"]: tool for tool in tools}
            document = (
                await remote.call(
                    "get_workflow_contract",
                    {
                        "workflow": "drug-repurposing-coherence",
                        "namespace": "bioagents",
                    },
                )
            )["contract"]
            assert document["lifecycle"] == "draft"
            descriptor = "catalog/workflows/contracts/native/drug-repurposing-coherence/workflow.yaml"
            assets = [
                await remote.call("read_agent_asset", {"path": path})
                for path in [
                    descriptor,
                    *[source["path"] for source in document["provenance"]["sources"]],
                ]
            ]
            received = workflow_documents([descriptor], assets)[0]
            profile = await remote.call(
                "get_native_runtime_profile", {"workflow": "drug-repurposing-coherence"}
            )
            received["native_environment"] = profile
            selected = compile_workflow(
                "mcp:bioagents-drug-draft-scope", received, tools
            )
            assert selected["runnable"] is False
            assert set(selected["bindings"]) == set(document["operations"]), selected[
                "diagnostics"
            ]
            for binding in selected["bindings"].values():
                provenance = binding["operation_scope"]["source_provenance"]
                if binding["operation"] == "simulation-run":
                    assert provenance["git"]["query"] == ["rev-parse", "HEAD"]
                    assert provenance["processor"]["query"] == ["-p"]
                else:
                    assert provenance is None
            simulation = next(
                operation
                for operation in document["operations"].values()
                if operation["execution"]["binding"]["operation"] == "simulation-run"
            )
            for tool, field, value in [
                ("git", "query", ["status"]),
                ("processor", "executable", "/bin/sh"),
                ("git", "extra_executable", "/bin/sh"),
            ]:
                invalid = deepcopy(profile)
                invalid["host_scope"]["source_provenance"][tool][field] = value
                with pytest.raises(ValueError):
                    qualify_cli(document, simulation, advertised, invalid)

            async def forbidden():
                raise AssertionError("Draft execution reached authorization")

            with pytest.raises(ExecutionRejected):
                await execute(selected, assets, {}, remote, forbidden)
            with pytest.raises(MCPConnectionError):
                await remote.call(
                    "prepare_native_workflow",
                    {
                        "request": {
                            "workflow": "drug-repurposing-coherence",
                            "operation": "run",
                            "argv": [],
                        }
                    },
                )
            assert not list(
                output.iterdir()
            ), "Draft discovery or rejection performed native workflow writes"
        (output / "draft-scope-evidence.json").write_text(
            json.dumps(
                {
                    "schema_version": "bioagents.lunar-draft-scope-evidence/v1",
                    "selected_contract": document,
                    "runtime_profile": profile,
                    "operation_scopes": {
                        name: binding["operation_scope"]
                        for name, binding in selected["bindings"].items()
                    },
                    "qualification_diagnostics": selected["diagnostics"],
                    "draft_execution_rejected": True,
                    "scientific_execution_performed": False,
                    "full_inventory_accepted": False,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n"
        )

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "case_name",
    [
        "preflight-two-arm-continuous",
        "preflight-cluster-longitudinal",
        "preflight-group-sequential-survival",
        "preflight-mcp-mod-dose-response",
        "preflight-phase-i-dose-escalation",
        "preflight-split-plot-laboratory",
        "preflight-response-surface",
        "preflight-historical-control-bayesian",
        "preflight-constrained-sequential-optimization",
        "power",
        "sample-size",
        "unavailable-provider",
        "stale-plan",
        "changed-design",
        "unapproved-scenario",
    ],
)
def test_bioagents_biostatistical_controller_real_prism_and_mcp(case_name, tmp_path):
    """Compile received source assets and execute the real original controller."""
    import shutil

    root = root_path()
    fixtures = root / "tests/fixtures/workflow-execution-baselines"
    original_runs = Path("artifacts/runs/workflow-execution-migration")
    capture_path = fixtures / "original-biostatistical-20261024T002139Z/capture.json"
    capture = json.loads(capture_path.read_text())
    for name, digest in capture["sources"].items():
        assert file_digest(root / name) == digest, name
    case = next(case for case in capture["cases"] if case["scenario"] == case_name)
    for name, digest in case["input_digests"].items():
        assert file_digest(fixtures / Path(name).relative_to(original_runs)) == digest
    expected_root = fixtures / Path(case["expected_root"]).relative_to(original_runs)
    for name, digest in case["artifacts"].items():
        assert file_digest(expected_root / name) == digest, name
    output = root / case["original_output_root"]
    assert output.is_relative_to(
        root / "artifacts/runs/biostatistical-experimental-design"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    backup = tmp_path / "original"
    if output.exists():
        shutil.move(str(output), backup)
    evidence = output.parent / ("lunar-biostatistical-" + uuid4().hex)
    evidence.mkdir()
    definition = project_connection("bioagents")
    credentials = {
        **definition.credentials,
        "BIOAGENTS_MCP_ENABLE_CONTROLLED_CLI": "true",
        "BIOAGENTS_MCP_INPUT_ROOTS": json.dumps([str(capture_path.parent)]),
        "BIOAGENTS_MCP_WRITE_ROOTS": json.dumps([str(output)]),
    }

    async def scenario():
        manager = SessionManager()
        async with manager.open(
            "bioagents-biostatistical-runtime", definition.config, credentials
        ) as remote:
            tools = [
                tool.model_dump(mode="json", by_alias=True, exclude_none=True)
                for tool in await remote.tools()
            ]
            document = (
                await remote.call(
                    "get_workflow_contract",
                    {
                        "workflow": "biostatistical-experimental-design",
                        "namespace": "bioagents",
                    },
                )
            )["contract"]
            descriptor = "catalog/workflows/contracts/native/biostatistical-experimental-design/workflow.yaml"
            assets = [
                await remote.call("read_agent_asset", {"path": path})
                for path in [
                    descriptor,
                    *[source["path"] for source in document["provenance"]["sources"]],
                ]
            ]
            received = workflow_documents([descriptor], assets)[0]
            assert received["contract"] == document
            received["native_environment"] = await remote.call(
                "get_native_runtime_profile",
                {"workflow": "biostatistical-experimental-design"},
            )
            selected = compile_workflow(
                "mcp:bioagents-biostatistical-acceptance", received, tools
            )
            assert selected["runnable"], selected["diagnostics"]
            argv = list(case["argv"])
            argv[argv.index("--request") + 1] = str(
                fixtures / Path(case["input"]).relative_to(original_runs)
            )
            plan = await remote.call(
                "prepare_native_workflow",
                {
                    "request": {
                        "workflow": "biostatistical-experimental-design",
                        "operation": "run",
                        "argv": argv,
                    }
                },
            )
            assert plan["status"] == "ready_for_explicit_acceptance", plan[
                "blocking_reasons"
            ]
            assert plan["execution_performed"] is False

            async def authorize():
                return None

            result = await execute(
                selected,
                assets,
                {"request": argv, "accepted_plan_digest": plan["digest"]},
                remote,
                authorize,
            )
        assert not manager.active
        assert len(result["calls"]) == 1
        receipt = result["calls"][0]["native_receipt"]
        assert receipt["process_started"] is True
        assert receipt["scientific_conclusion_verified"] is False
        assert receipt["network_access_authorized"] is False
        assert receipt["source_disposition"] == case["terminal_state"]
        assert receipt["output_digest"] == source_digest(case["exit_code"])
        actual = {
            str(path.relative_to(output)): file_digest(path)
            for path in output.rglob("*")
            if path.is_file()
        }
        assert actual == case["artifacts"]
        if case["exit_code"]:
            assert result["status"] != "accepted"
            assert result["outputs"] is None
            assert receipt["status"] == "failed"
        else:
            assert result["status"] == "accepted", result
            assert result["outputs"] == {"result": 0}
            assert receipt["status"] == "completed"
            native = json.loads((output / "result.json").read_text())
            assert native["approval_or_authorization_issued"] is False
            if case_name in {"power", "sample-size"}:
                assert native["terminal_state"] == "awaiting_human_release"
                assert native["provider_execution_performed_by_controller"] is True
                provider = json.loads((output / "provider/raw-result.json").read_text())
                assert provider["receipt"]["provider_code_executed"] is True
                assert provider["receipt"]["provider"] == "statsmodels"
                assert provider["crosscheck"]["receipt"]["provider"] == "scipy"
        if output.exists():
            shutil.copytree(output, evidence / "native-output")
        (evidence / "lunar-execution.json").write_text(
            json.dumps(
                {
                    "schema_version": "bioagents.lunar-biostatistical-execution-case/v1",
                    "scope": "original_design_controller_and_admitted_provider_with_preserved_human_gate",
                    "scenario": case_name,
                    "original_capture": {
                        "path": str(capture_path.relative_to(root)),
                        "digest": file_digest(capture_path),
                    },
                    "selected_contract": document,
                    "selected_runtime_profile": received["native_environment"],
                    "qualification_diagnostics": selected["diagnostics"],
                    "invocation_plan": plan,
                    "execution": result,
                    "artifact_bytes_equal": True,
                    "full_inventory_accepted": False,
                    "scientific_conclusion_verified": False,
                    "application_api_execution_performed": False,
                    "ui_execution_performed": False,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n"
        )

    try:
        asyncio.run(scenario())
    finally:
        if output.exists():
            shutil.rmtree(output)
        if backup.exists():
            shutil.move(str(backup), output)
        if not (evidence / "lunar-execution.json").is_file():
            shutil.rmtree(evidence)


def test_bioagents_mechanistic_operation_scopes_require_acceptance():
    """Observe real scopes and reject stale acceptance before native execution."""
    from mcp_connections.client import MCPConnectionError

    root = root_path()
    output = (
        root
        / "artifacts/runs/melanoma-single-cell-mechanistic"
        / ("lunar-draft-scope-" + uuid4().hex)
    )
    output.mkdir(parents=True)
    cache = output / "cache"
    definition = project_connection("bioagents")
    credentials = {
        **definition.credentials,
        "BIOAGENTS_MCP_ENABLE_CONTROLLED_CLI": "true",
        "BIOAGENTS_MCP_WRITE_ROOTS": json.dumps([str(output), str(cache)]),
        "BIOAGENTS_MCP_CACHE_ROOT": str(cache),
    }

    async def scenario():
        async with SessionManager().open(
            "bioagents-mechanistic-draft-scope", definition.config, credentials
        ) as remote:
            tools = [
                tool.model_dump(mode="json", by_alias=True, exclude_none=True)
                for tool in await remote.tools()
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
            assert document["lifecycle"] == "active"
            descriptor = "catalog/workflows/contracts/native/melanoma-single-cell-mechanistic/workflow.yaml"
            assets = [
                await remote.call("read_agent_asset", {"path": path})
                for path in [
                    descriptor,
                    *[source["path"] for source in document["provenance"]["sources"]],
                ]
            ]
            received = workflow_documents([descriptor], assets)[0]
            profile = await remote.call(
                "get_native_runtime_profile",
                {"workflow": "melanoma-single-cell-mechanistic"},
            )
            received["native_environment"] = profile
            selected = compile_workflow(
                "mcp:bioagents-mechanistic-draft-scope", received, tools
            )
            assert selected["runnable"] is True
            assert set(selected["bindings"]) == set(document["operations"]), selected[
                "diagnostics"
            ]
            scopes = {}
            for binding in selected["bindings"].values():
                scope = binding["operation_scope"]
                scopes[binding["operation"]] = scope
                if binding["operation"] == "plan":
                    assert scope["write_roots"] == []
                    assert scope["runtime_cache_root"] is None
                    assert scope["joblib_semaphores"] is False
                else:
                    assert scope["joblib_semaphores"] is True
                    assert scope["runtime_cache_root"] == str(cache)
                    assert str(cache) in scope["write_roots"]
            assert set(scopes) == {"plan", "run"}

            with pytest.raises(MCPConnectionError):
                await remote.call(
                    "execute_native_workflow",
                    {
                        "request": {
                            "workflow": "melanoma-single-cell-mechanistic",
                            "operation": "plan",
                            "argv": [],
                            "accepted_plan_digest": "sha256:" + "0" * 64,
                        }
                    },
                )
            assert not list(
                output.iterdir()
            ), "Discovery or stale acceptance performed writes"
        (output / "operation-scope-evidence.json").write_text(
            json.dumps(
                {
                    "schema_version": "bioagents.lunar-operation-scope-evidence/v1",
                    "selected_contract": document,
                    "runtime_profile": profile,
                    "operation_scopes": scopes,
                    "runnable": True,
                    "native_execution_performed": False,
                    "scientific_conclusion_verified": False,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n"
        )

    asyncio.run(scenario())
