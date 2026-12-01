# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Real PRISM execution and MCP calls enforce typed ports and source budgets."""

import asyncio
from copy import deepcopy
import json
from pathlib import Path
import sys

import pytest

from mcp_connections.client import SessionManager, MCPSessionCancelled
from mcp_connections.discovery import discover
from mcp_connections.execution import (
    execute,
    ExecutionRejected,
    PayloadCodec,
    native_outputs,
)
from mcp_connections.models import StdioConfig
from mcp_connections.service import compile_catalog
from mcp_connections.workflow_compiler import compile_workflow
from mcp_connections.contracts import workflow_documents
from mcp_catalog_fixture import snapshot, WORKFLOW_PATH, switch_contract
from mcp_connections.workflow_contract.validator import Semantics
from prism.language.core import RecordValue

SERVER = Path(__file__).parent / "fixtures/mcp_connection_server.py"


def test_mathformer_dispatch_identity_is_checked_without_loosening_payload_validation():
    binding = {"kind": "mathformer.hub", "workflow_id": "hub_repo_status_workflow"}
    response = {
        "workflow_id": binding["workflow_id"],
        "ok": True,
        "returncode": 0,
        "stdout": "native status",
        "unexpected": "must remain subject to source schema",
    }
    output = native_outputs(binding, response)
    assert output == {
        "result": {
            "ok": True,
            "returncode": 0,
            "stdout": "native status",
            "unexpected": "must remain subject to source schema",
        }
    }
    assert response["workflow_id"] == binding["workflow_id"]
    for invalid in (
        None,
        {"ok": True},
        {**response, "workflow_id": "different_workflow"},
    ):
        with pytest.raises(ExecutionRejected, match="workflow identity"):
            native_outputs(binding, invalid)
    with pytest.raises(ExecutionRejected, match="reported failure"):
        native_outputs(binding, {**response, "ok": False})


async def allow():
    return None


def scenario(test, tmp_path):
    async def run_test():
        ledger = tmp_path / "calls.jsonl"
        manager = SessionManager()
        config = StdioConfig(command=sys.executable, args=[str(SERVER), "--executable"])
        failure = None
        async with manager.open(
            "source", config, {"MCP_FIXTURE_CALL_LEDGER": str(ledger)}
        ) as remote:
            inventory = await discover(remote, "bioagents")
            catalog = compile_catalog("mcp:test", inventory)
            workflow = catalog["workflows"][0]
            assert workflow["runnable"] is True, workflow["diagnostics"]
            try:
                await test(remote, workflow, catalog, ledger)
            except Exception as error:
                failure = error
        assert not manager.active
        if failure is not None:
            raise failure

    asyncio.run(run_test())


def test_runtime_calls_real_native_tool_and_keeps_attributable_replay(tmp_path):
    async def test(remote, workflow, catalog, ledger):
        checks = []

        async def authorize():
            checks.append(True)

        result = await execute(
            workflow,
            catalog["assets"],
            {"request": {"text": "hello"}},
            remote,
            authorize,
        )
        assert result["status"] == "accepted"
        assert result["outputs"] == {"candidate": {"text": "hello reviewed"}}
        assert result["execution_performed"] is True
        assert len(checks) == 3  # entry, tool discovery, immediately before dispatch
        assert [json.loads(line) for line in ledger.read_text().splitlines()] == [
            {"text": "hello"}
        ]
        assert result["calls"][0]["source_id"] == "mcp:test"
        assert result["calls"][0]["status"] == "accepted"
        assert result["runtime"]["effect_records"]
        assert result["runtime"]["provenance"]
        assert result["replay_artifacts"]
        assert result["input_digest"] != result["output_digest"]

    scenario(test, tmp_path)


@pytest.mark.parametrize("text", ["invalid-output", "native-failure"])
def test_invalid_native_results_are_failed_with_recorded_receipts(tmp_path, text):
    async def test(remote, workflow, catalog, ledger):
        result = await execute(
            workflow, catalog["assets"], {"request": {"text": text}}, remote, allow
        )
        assert result["status"] == "failed"
        assert result["outputs"] is None
        assert result["calls"][0]["status"] == "rejected"
        assert result["runtime"]["effect_records"]
        assert "fixture-private-secret" not in json.dumps(result)
        assert len(ledger.read_text().splitlines()) == 1

    scenario(test, tmp_path)


def test_invalid_input_never_reaches_native_tool(tmp_path):
    async def test(remote, workflow, catalog, ledger):
        with pytest.raises(ExecutionRejected, match="source schema"):
            await execute(
                workflow, catalog["assets"], {"request": {"text": 7}}, remote, allow
            )
        assert not ledger.exists()

    scenario(test, tmp_path)


def test_multi_port_runtime_preserves_both_named_inputs_and_outputs(tmp_path):
    async def test(remote, workflow, catalog, ledger):
        document = deepcopy(workflow["contract"])
        document["inputs"]["support"] = {"type": "Packet"}
        operation = document["operations"]["analyze"]
        operation["inputs"]["support"] = {"type": "Packet"}
        operation["outputs"]["support"] = {"type": "Packet"}
        operation["execution"]["binding"].update(
            target="analyze_pair", operation="analyze_pair"
        )
        document["flow"]["steps"][0]["arguments"]["support"] = {"ref": "inputs.support"}
        document["outputs"]["support"] = {
            "type": "Packet",
            "value": {"ref": "steps.analyze.outputs.support"},
        }
        assets = snapshot(document)
        qualified = compile_workflow(
            "mcp:test", workflow_documents([WORKFLOW_PATH], assets)[0], catalog["tools"]
        )
        result = await execute(
            qualified,
            assets,
            {"request": {"text": "claim"}, "support": {"text": "evidence"}},
            remote,
            allow,
        )
        assert result["status"] == "accepted"
        assert result["outputs"] == {
            "candidate": {"text": "claim checked against evidence"},
            "support": {"text": "evidence"},
        }
        assert len(result["calls"]) == 1
        assert result["calls"][0]["tool"] == "analyze_pair"

    scenario(test, tmp_path)


def test_false_boolean_output_is_a_value_not_an_invented_failure(tmp_path):
    async def test(remote, workflow, catalog, ledger):
        document = deepcopy(workflow["contract"])
        document["types"]["Decision"] = {"schema": {"type": "boolean"}}
        document["operations"]["analyze"]["outputs"] = {"ok": {"type": "Decision"}}
        binding = document["operations"]["analyze"]["execution"]["binding"]
        binding.update(target="false_result", operation="false_result")
        document["outputs"] = {
            "ok": {"type": "Decision", "value": {"ref": "steps.analyze.outputs.ok"}}
        }
        assets = snapshot(document)
        qualified = compile_workflow(
            "mcp:test", workflow_documents([WORKFLOW_PATH], assets)[0], catalog["tools"]
        )
        result = await execute(
            qualified, assets, {"request": {"text": "check"}}, remote, allow
        )
        assert result["status"] == "accepted"
        assert result["outputs"] == {"ok": False}
        assert result["calls"][0]["status"] == "accepted"

    scenario(test, tmp_path)


def test_source_becoming_unavailable_blocks_next_native_call(tmp_path):
    async def test(remote, workflow, catalog, ledger):
        checks = []

        async def authorize():
            checks.append(True)
            if len(checks) > 1:
                raise ExecutionRejected("The source was deleted")

        result = await execute(
            workflow,
            catalog["assets"],
            {"request": {"text": "hello"}},
            remote,
            authorize,
        )
        assert result["status"] == "failed"
        assert result["execution_performed"] is False
        assert not ledger.exists()

    scenario(test, tmp_path)


def test_call_budget_stops_second_source_occurrence(tmp_path):
    async def test(remote, workflow, catalog, ledger):
        workflow = deepcopy(workflow)
        document = workflow["contract"]
        second = deepcopy(document["flow"]["steps"][0])
        second["id"] = "review"
        second["arguments"]["request"] = {"ref": "steps.analyze.outputs.candidate"}
        document["flow"]["steps"].append(second)
        document["outputs"]["candidate"]["value"] = {
            "ref": "steps.review.outputs.candidate"
        }
        document["policy"]["limits"]["max_operation_calls"] = 1
        workflow = compile_workflow("mcp:test", workflow, catalog["tools"])
        result = await execute(
            workflow, catalog["assets"], {"request": {"text": "hello"}}, remote, allow
        )
        assert result["status"] == "failed"
        assert [call["status"] for call in result["calls"]] == ["accepted", "rejected"]
        assert "budget" in result["calls"][1]["error"]
        assert len(ledger.read_text().splitlines()) == 1

    scenario(test, tmp_path)


def test_source_wall_time_cancels_waiting_native_call(tmp_path):
    async def test(remote, workflow, catalog, ledger):
        workflow = deepcopy(workflow)
        workflow["contract"]["policy"]["limits"]["wall_time_seconds"] = 1
        with pytest.raises(TimeoutError):
            await execute(
                workflow,
                catalog["assets"],
                {"request": {"text": "wait"}},
                remote,
                allow,
            )
        assert len(ledger.read_text().splitlines()) == 1
        # Cancelling the call must leave the managed session able to close.
        assert (await remote.call("echo", {"value": "still connected"}))[
            "value"
        ] == "still connected"

    scenario(test, tmp_path)


def test_cost_policy_cannot_be_silently_ignored(tmp_path):
    async def test(remote, workflow, catalog, ledger):
        workflow = deepcopy(workflow)
        workflow["contract"]["policy"]["limits"].update(max_cost=1, currency="USD")
        qualified = compile_workflow("mcp:test", workflow, catalog["tools"])
        assert qualified["runnable"] is False
        assert any("cost" in gap for gap in qualified["diagnostics"])
        with pytest.raises(ExecutionRejected, match="no qualified"):
            await execute(
                qualified,
                catalog["assets"],
                {"request": {"text": "hello"}},
                remote,
                allow,
            )
        assert not ledger.exists()

    scenario(test, tmp_path)


def test_changed_tool_interface_blocks_dispatch_until_refresh(tmp_path):
    async def test(remote, workflow, catalog, ledger):
        workflow = deepcopy(workflow)
        workflow["bindings"]["analyze"]["interface"]["annotations"][
            "readOnlyHint"
        ] = False
        result = await execute(
            workflow, catalog["assets"], {"request": {"text": "hello"}}, remote, allow
        )
        assert result["status"] == "failed"
        assert result["execution_performed"] is False
        assert "contract changed" in result["calls"][0]["error"]
        assert not ledger.exists()

    scenario(test, tmp_path)


def test_cancelling_native_runtime_waits_for_session_and_worker_cleanup(tmp_path):
    async def test():
        manager = SessionManager()
        ledger = tmp_path / "calls.jsonl"

        async def native_run():
            config = StdioConfig(
                command=sys.executable, args=[str(SERVER), "--executable"]
            )
            async with manager.open(
                "cancel-runtime", config, {"MCP_FIXTURE_CALL_LEDGER": str(ledger)}
            ) as remote:
                catalog = compile_catalog(
                    "mcp:test", await discover(remote, "bioagents")
                )
                await execute(
                    catalog["workflows"][0],
                    catalog["assets"],
                    {"request": {"text": "wait"}},
                    remote,
                    allow,
                )

        task = asyncio.create_task(native_run())
        try:

            async def started():
                while not ledger.exists():
                    if task.done():
                        await task
                    await asyncio.sleep(0.01)

            await asyncio.wait_for(started(), timeout=10)
            await manager.close("cancel-runtime")
            with pytest.raises(MCPSessionCancelled):
                await task
            assert not manager.active
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    asyncio.run(test())


@pytest.mark.parametrize(
    "supplied,expected",
    [
        ({}, "native-default"),
        ({"support": None}, "null"),
        ({"support": {"text": "evidence"}}, "evidence"),
    ],
)
def test_optional_input_presence_survives_real_prism_and_mcp(
    tmp_path, supplied, expected
):
    async def test(remote, workflow, catalog, ledger):
        document = deepcopy(workflow["contract"])
        document["types"]["NullablePacket"] = {
            "schema": {
                "anyOf": [document["types"]["Packet"]["schema"], {"type": "null"}]
            }
        }
        port = {"type": "NullablePacket", "required": False}
        document["inputs"]["support"] = port
        operation = document["operations"]["analyze"]
        operation["inputs"]["support"] = port
        operation["execution"]["binding"].update(
            target="optional_packet", operation="optional_packet"
        )
        document["flow"]["steps"][0]["arguments"]["support"] = {"ref": "inputs.support"}
        assets = snapshot(document)
        qualified = compile_workflow(
            "mcp:test", workflow_documents([WORKFLOW_PATH], assets)[0], catalog["tools"]
        )
        assert qualified["runnable"], qualified["diagnostics"]
        result = await execute(
            qualified, assets, {"request": {"text": "check"}, **supplied}, remote, allow
        )
        assert result["status"] == "accepted"
        assert result["outputs"] == {"candidate": {"text": expected}}
        called = json.loads(ledger.read_text().splitlines()[0])
        assert called["support"] == supplied.get("support", "native-default")
        assert result["runtime"]["effect_records"] and result["replay_artifacts"]

    scenario(test, tmp_path)


@pytest.mark.parametrize(
    "mode,expected",
    [
        ("omitted", "native-default"),
        ("literal", "null"),
        ("required_reference", "evidence"),
    ],
)
def test_optional_operation_argument_can_be_omitted_or_supplied(
    tmp_path, mode, expected
):
    async def test(remote, workflow, catalog, ledger):
        document = deepcopy(workflow["contract"])
        document["types"]["NullablePacket"] = {
            "schema": {
                "anyOf": [document["types"]["Packet"]["schema"], {"type": "null"}]
            }
        }
        operation = document["operations"]["analyze"]
        operation["inputs"]["support"] = {"type": "NullablePacket", "required": False}
        operation["execution"]["binding"].update(
            target="optional_packet", operation="optional_packet"
        )
        values = {"request": {"text": "check"}}
        if mode == "literal":
            document["flow"]["steps"][0]["arguments"]["support"] = {"literal": None}
        elif mode == "required_reference":
            document["inputs"]["support"] = {"type": "NullablePacket"}
            document["flow"]["steps"][0]["arguments"]["support"] = {
                "ref": "inputs.support"
            }
            values["support"] = {"text": "evidence"}
        assets = snapshot(document)
        qualified = compile_workflow(
            "mcp:test", workflow_documents([WORKFLOW_PATH], assets)[0], catalog["tools"]
        )
        assert qualified["runnable"], qualified["diagnostics"]
        result = await execute(qualified, assets, values, remote, allow)
        assert result["status"] == "accepted"
        assert result["outputs"] == {"candidate": {"text": expected}}

    scenario(test, tmp_path)


@pytest.mark.parametrize(
    "text,expected",
    [("missing", "native-default"), ("null", "null"), ("present", "present")],
)
def test_optional_native_output_is_forwarded_without_inventing_a_null(
    tmp_path, text, expected
):
    async def test(remote, workflow, catalog, ledger):
        document = deepcopy(workflow["contract"])
        document["types"]["NullablePacket"] = {
            "schema": {
                "anyOf": [document["types"]["Packet"]["schema"], {"type": "null"}]
            }
        }
        first = document["operations"]["analyze"]
        review = deepcopy(first)
        first["outputs"]["candidate"] = {"type": "NullablePacket", "required": False}
        first["execution"]["binding"].update(
            target="optional_result", operation="optional_result"
        )
        review["inputs"]["support"] = {"type": "NullablePacket", "required": False}
        review["execution"]["binding"].update(
            target="optional_packet", operation="optional_packet"
        )
        document["operations"]["review"] = review
        document["flow"]["steps"].append(
            {
                "id": "review",
                "kind": "call",
                "operation": "review",
                "arguments": {
                    "request": {"ref": "inputs.request"},
                    "support": {"ref": "steps.analyze.outputs.candidate"},
                },
            }
        )
        document["outputs"]["candidate"]["value"] = {
            "ref": "steps.review.outputs.candidate"
        }
        assets = snapshot(document)
        qualified = compile_workflow(
            "mcp:test", workflow_documents([WORKFLOW_PATH], assets)[0], catalog["tools"]
        )
        assert qualified["runnable"], qualified["diagnostics"]
        result = await execute(
            qualified, assets, {"request": {"text": text}}, remote, allow
        )
        assert result["status"] == "accepted"
        assert result["outputs"] == {"candidate": {"text": expected}}
        assert len(result["calls"]) == 2
        assert result["runtime"]["effect_records"]

    scenario(test, tmp_path)


@pytest.mark.parametrize("value", [7, False, {}, {"text": 4}])
def test_invalid_present_optional_input_is_rejected_before_mcp(tmp_path, value):
    async def test(remote, workflow, catalog, ledger):
        document = deepcopy(workflow["contract"])
        document["inputs"]["support"] = {"type": "Packet", "required": False}
        operation = document["operations"]["analyze"]
        operation["inputs"]["support"] = {"type": "Packet", "required": False}
        operation["execution"]["binding"].update(
            target="optional_packet", operation="optional_packet"
        )
        document["flow"]["steps"][0]["arguments"]["support"] = {"ref": "inputs.support"}
        assets = snapshot(document)
        qualified = compile_workflow(
            "mcp:test", workflow_documents([WORKFLOW_PATH], assets)[0], catalog["tools"]
        )
        with pytest.raises(ExecutionRejected, match="source schema"):
            await execute(
                qualified,
                assets,
                {"request": {"text": "check"}, "support": value},
                remote,
                allow,
            )
        assert not ledger.exists()

    scenario(test, tmp_path)


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize(
    "selection,expected",
    [("first", "first"), ("second", "second"), ("unmatched", "fallback")],
)
def test_switch_executes_only_first_matching_branch_or_default(
    tmp_path, nested, selection, expected
):
    async def test(remote, workflow, catalog, ledger):
        document = switch_contract(
            workflow["contract"],
            reference="inputs.request.text" if nested else "inputs.selector",
        )
        inputs = {"request": {"text": selection}}
        if not nested:
            document["types"]["Selector"] = {"schema": {"type": "string"}}
            document["inputs"]["selector"] = {"type": "Selector"}
            inputs["selector"] = selection
        assets = snapshot(document)
        qualified = compile_workflow(
            "mcp:test", workflow_documents([WORKFLOW_PATH], assets)[0], catalog["tools"]
        )
        assert qualified["runnable"], qualified["diagnostics"]
        result = await execute(qualified, assets, inputs, remote, allow)
        assert result["status"] == "accepted"
        assert result["outputs"] == {"candidate": {"text": expected + " reviewed"}}
        assert [json.loads(line) for line in ledger.read_text().splitlines()] == [
            {"text": expected}
        ]
        assert len(result["calls"]) == 1
        expected_location = (
            "flow.default.steps[0]"
            if expected == "fallback"
            else "flow.cases["
            + str(0 if expected == "first" else 1)
            + "].body.steps[0]"
        )
        expected_call = next(
            row["occurrence"]
            for row in qualified["source_mapping"]
            if row["source"] == expected_location
        )
        assert expected_call in json.dumps(result["runtime"])
        assert result["runtime"]["effect_records"] and result["replay_artifacts"]

    scenario(test, tmp_path)


def test_compiled_branch_view_cannot_disagree_with_native_payload(tmp_path):
    document = switch_contract()
    assets = snapshot(document)
    workflow = compile_workflow(
        "mcp:test", workflow_documents([WORKFLOW_PATH], assets)[0]
    )
    codec = PayloadCodec(workflow, Semantics(document, tmp_path, tmp_path))
    record = codec.encode(
        "WorkflowInputs", document["inputs"], {"request": {"text": "first"}}, "input"
    )
    payload = record.fields["port_request"]
    field = next(iter(workflow["payload_projections"]["Packet"]))
    forged = RecordValue(
        record.type_name,
        {
            "port_request": RecordValue(
                payload.type_name, {**payload.fields, field: '"second"'}
            ),
        },
    )
    with pytest.raises(ExecutionRejected, match="view differs"):
        codec.decode("WorkflowInputs", document["inputs"], forged, "input")


def test_switch_string_selector_preserves_quotes_newlines_and_unicode(tmp_path):
    async def test(remote, workflow, catalog, ledger):
        document = switch_contract(workflow["contract"])
        selection = 'quoted "value"\n雪'
        document["flow"]["cases"][0]["when"] = {
            "all": [
                {"eq": [{"ref": "inputs.request.text"}, {"literal": selection}]},
                {"not": {"literal": False}},
            ]
        }
        assets = snapshot(document)
        qualified = compile_workflow(
            "mcp:test", workflow_documents([WORKFLOW_PATH], assets)[0], catalog["tools"]
        )
        result = await execute(
            qualified, assets, {"request": {"text": selection}}, remote, allow
        )
        assert result["status"] == "accepted"
        assert result["outputs"] == {"candidate": {"text": "first reviewed"}}
        assert len(result["calls"]) == 1

    scenario(test, tmp_path)


def test_switch_exports_can_reference_inherited_inputs(tmp_path):
    async def test(remote, workflow, catalog, ledger):
        document = switch_contract(workflow["contract"])
        document["flow"]["outputs"]["candidate"]["value"] = {"ref": "inputs.request"}
        assets = snapshot(document)
        qualified = compile_workflow(
            "mcp:test", workflow_documents([WORKFLOW_PATH], assets)[0], catalog["tools"]
        )
        result = await execute(
            qualified, assets, {"request": {"text": "first"}}, remote, allow
        )
        assert result["status"] == "accepted"
        assert result["outputs"] == {"candidate": {"text": "first"}}
        assert len(result["calls"]) == 1

    scenario(test, tmp_path)


def test_parallel_source_calls_keep_independent_dataflow_and_both_results(tmp_path):
    async def test(remote, workflow, catalog, ledger):
        document = deepcopy(workflow["contract"])
        branches = {}
        for name in ("left", "right"):
            branches[name] = {
                "kind": "sequence",
                "steps": [
                    {
                        "id": "analyze",
                        "kind": "call",
                        "operation": "analyze",
                        "arguments": {"request": {"literal": {"text": name}}},
                    }
                ],
                "outputs": {
                    "candidate": {
                        "type": "Packet",
                        "value": {"ref": "steps.analyze.outputs.candidate"},
                    }
                },
            }
        document["flow"] = {
            "kind": "parallel",
            "branches": branches,
            "join": "all",
            "max_concurrency": 1,
            "outputs": {
                name: {
                    "type": "Packet",
                    "value": {"ref": "branches." + name + ".outputs.candidate"},
                }
                for name in branches
            },
        }
        document["outputs"] = {
            name: {"type": "Packet", "value": {"ref": "flow.outputs." + name}}
            for name in branches
        }
        assets = snapshot(document)
        qualified = compile_workflow(
            "mcp:test", workflow_documents([WORKFLOW_PATH], assets)[0], catalog["tools"]
        )
        assert qualified["runnable"], qualified["diagnostics"]
        calls = [
            row["occurrence"]
            for row in qualified["source_mapping"]
            if row["role"] == "source_call"
        ]
        assert len(calls) == 2
        assert not any(
            edge["source"] in calls and edge["target"] in calls
            for edge in qualified["graph"]["edges"]
        )
        result = await execute(
            qualified, assets, {"request": {"text": "unused"}}, remote, allow
        )
        assert result["status"] == "accepted"
        assert result["outputs"] == {
            "left": {"text": "left reviewed"},
            "right": {"text": "right reviewed"},
        }
        assert {
            json.loads(line)["text"] for line in ledger.read_text().splitlines()
        } == {"left", "right"}
        assert len(result["calls"]) == 2

    scenario(test, tmp_path)


@pytest.mark.parametrize("branch", ["case", "default"])
def test_switch_cannot_hide_an_unqualified_failure_disposition(tmp_path, branch):
    async def test(remote, workflow, catalog, ledger):
        document = switch_contract(workflow["contract"])
        body = (
            document["flow"]["cases"][0]["body"]
            if branch == "case"
            else document["flow"]["default"]
        )
        body["steps"][0]["on_failure"] = "blocked"
        assets = snapshot(document)
        qualified = compile_workflow(
            "mcp:test", workflow_documents([WORKFLOW_PATH], assets)[0], catalog["tools"]
        )
        assert qualified["conversion_status"] == "converted"
        assert not qualified["runnable"]
        assert any("failure disposition" in item for item in qualified["diagnostics"])
        with pytest.raises(ExecutionRejected):
            await execute(
                qualified, assets, {"request": {"text": "first"}}, remote, allow
            )
        assert not ledger.exists()

    scenario(test, tmp_path)


@pytest.mark.parametrize(
    "mode", ["absent", "present", "omitted_argument", "required_reference"]
)
def test_projected_payload_views_preserve_optional_argument_presence(tmp_path, mode):
    async def test(remote, workflow, catalog, ledger):
        document = switch_contract(workflow["contract"])
        port = {"type": "Packet", "required": False}
        document["inputs"]["support"] = {
            "type": "Packet",
            "required": mode == "required_reference",
        }
        operation = document["operations"]["analyze"]
        operation["inputs"]["support"] = port
        operation["execution"]["binding"].update(
            target="optional_packet", operation="optional_packet"
        )
        if mode != "omitted_argument":
            for body in [case["body"] for case in document["flow"]["cases"]] + [
                document["flow"]["default"]
            ]:
                body["steps"][0]["arguments"]["support"] = {"ref": "inputs.support"}
        inputs = {"request": {"text": "first"}}
        if mode in {"present", "required_reference"}:
            inputs["support"] = {"text": "evidence"}
        assets = snapshot(document)
        qualified = compile_workflow(
            "mcp:test", workflow_documents([WORKFLOW_PATH], assets)[0], catalog["tools"]
        )
        result = await execute(qualified, assets, inputs, remote, allow)
        assert result["status"] == "accepted"
        expected = (
            "evidence"
            if mode in {"present", "required_reference"}
            else "native-default"
        )
        assert result["outputs"] == {"candidate": {"text": expected}}
        assert len(result["calls"]) == 1

    scenario(test, tmp_path)


def test_runtime_resolves_received_schema_files_in_canonical_scratch_root(tmp_path):
    from mcp_catalog_fixture import asset

    async def test(remote, workflow, catalog, ledger):
        document = deepcopy(workflow["contract"])
        packet = document["types"]["Packet"]["schema"]
        document["types"]["Packet"]["schema"] = "schemas/packet.json"
        assets = snapshot(document) + [
            asset("skills/analyze/schemas/packet.json", json.dumps(packet))
        ]
        qualified = compile_workflow(
            "mcp:test", workflow_documents([WORKFLOW_PATH], assets)[0], catalog["tools"]
        )
        result = await execute(
            qualified, assets, {"request": {"text": "schema files"}}, remote, allow
        )
        assert result["status"] == "accepted"
        assert result["outputs"] == {"candidate": {"text": "schema files reviewed"}}
        assert len(ledger.read_text().splitlines()) == 1

    scenario(test, tmp_path)


@pytest.mark.parametrize("lifecycle", ["draft", "deprecated"])
def test_nonactive_source_cannot_qualify_or_bypass_execution_with_a_cached_flag(
    tmp_path, lifecycle
):
    async def test(remote, workflow, catalog, ledger):
        document = deepcopy(workflow["contract"])
        document["lifecycle"] = lifecycle
        selected = workflow_documents([WORKFLOW_PATH], snapshot(document))[0]
        qualified = compile_workflow("mcp:test", selected, catalog["tools"])
        assert not qualified["runnable"]
        assert any("Only active" in gap for gap in qualified["diagnostics"])
        assert qualified["runtime_source"] is None
        # A stale eligibility flag or previously compiled program cannot override
        # the lifecycle of the selected source definition at dispatch time.
        workflow["contract"]["lifecycle"] = lifecycle
        with pytest.raises(ExecutionRejected, match="Only active"):
            await execute(
                workflow,
                catalog["assets"],
                {"request": {"text": "must not run"}},
                remote,
                allow,
            )
        assert not ledger.exists()

    scenario(test, tmp_path)


@pytest.mark.parametrize("disposition", [None, "budget_exhausted", "blocked", "fail"])
def test_native_loop_carries_state_and_propagates_exhaustion(tmp_path, disposition):
    from test_mcp_workflow_loops import loop_contract

    async def test(remote, _workflow, catalog, ledger):
        document = loop_contract()
        document["lifecycle"] = "active"
        document["policy"]["limits"]["max_operation_calls"] = 10
        operation = document["operations"]["analyze"]
        del operation["outputs"]["stop"]
        operation["execution"] = {
            "mode": "deterministic",
            "binding": {
                "adapter": "mcp.tool",
                "kind": "tool",
                "target": "analyze_packet",
                "operation": "analyze_packet",
            },
        }
        document["flow"]["until"] = {
            "eq": [
                {"ref": "body.outputs.candidate.text"},
                {
                    "literal": (
                        "hello reviewed reviewed" if disposition is None else "never"
                    )
                },
            ]
        }
        if disposition:
            document["flow"]["on_exhausted"] = disposition
        assets = snapshot(document)
        workflow = compile_workflow(
            "mcp:test", workflow_documents([WORKFLOW_PATH], assets)[0], catalog["tools"]
        )
        assert workflow["runnable"], workflow["diagnostics"]
        result = await execute(
            workflow, assets, {"request": {"text": "hello"}}, remote, allow
        )
        assert len(result["calls"]) == (4 if disposition else 2)
        assert len(ledger.read_text().splitlines()) == len(result["calls"])
        if disposition:
            assert result["outputs"] is None
            assert result["failure_disposition"] == disposition
            assert result["status"] == (
                "blocked" if disposition == "blocked" else "failed"
            )
        else:
            assert result["status"] == "accepted"
            assert result["outputs"]["candidate"] == {"text": "hello reviewed reviewed"}
            assert result["outputs"]["text"] == "hello reviewed reviewed"

    scenario(test, tmp_path)
