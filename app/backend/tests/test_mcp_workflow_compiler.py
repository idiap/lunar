# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""PRISM graphs preserve separate source calls and named payload boundaries."""

from copy import deepcopy

from prism.language import parse_source, check, elaborate, compile as compile_program

from mcp_connections.contracts import workflow_documents
from mcp_connections.workflow_compiler import compile_workflow
from mcp_catalog_fixture import WORKFLOW_PATH, contract, snapshot, switch_contract


def converted(document=None, source="mcp:first"):
    workflow = workflow_documents([WORKFLOW_PATH], snapshot(document))[0]
    return compile_workflow(source, workflow)


def test_source_sequence_compiles_to_real_prism_graph_without_executable_claims():
    result = converted()
    assert result["conversion_status"] == "converted"
    assert result["runnable"] is False
    assert result["contract"] == contract()
    compile_program(elaborate(check(parse_source(result["prism_source"]))))
    calls = [
        entry for entry in result["source_mapping"] if entry["role"] == "source_call"
    ]
    assert len(calls) == 1
    assert calls[0]["operation"] == "analyze"
    assert any(
        node["id"] == calls[0]["occurrence"] for node in result["graph"]["nodes"]
    )


def test_two_calls_keep_order_dataflow_and_distinct_occurrences():
    document = contract()
    second = deepcopy(document["flow"]["steps"][0])
    second["id"] = "review"
    second["arguments"]["request"] = {"ref": "steps.analyze.outputs.candidate"}
    document["flow"]["steps"].append(second)
    document["outputs"]["candidate"]["value"] = {
        "ref": "steps.review.outputs.candidate"
    }
    result = converted(document)
    calls = [
        entry for entry in result["source_mapping"] if entry["role"] == "source_call"
    ]
    assert [item["source_step_id"] for item in calls] == ["analyze", "review"]
    assert calls[0]["occurrence"] != calls[1]["occurrence"]
    assert any(
        edge["source"] == calls[0]["occurrence"]
        and edge["target"] == calls[1]["occurrence"]
        and edge["kind"] == "data"
        for edge in result["graph"]["edges"]
    )


def test_conversion_is_deterministic_source_qualified_and_preserves_policy():
    first, again, other = converted(), converted(), converted(source="mcp:other")
    assert first == again
    assert first["id"] != other["id"]
    assert first["contract"]["policy"]["authority"]["forbidden"] == ["approve"]
    assert "Payload_Packet" in first["prism_source"]


def test_unlowered_gate_remains_explicitly_unsupported_never_an_automatic_pass():
    document = contract()
    document["flow"]["steps"].append(
        {
            "id": "approval",
            "kind": "gate",
            "condition": {"literal": True},
            "on_false": "blocked",
        }
    )
    result = converted(document)
    assert result["conversion_status"] == "unsupported"
    assert result["runnable"] is False
    assert "gate" in result["diagnostics"][0]
    assert "prism_source" not in result


def test_multi_port_signatures_preserve_named_typed_dataflow():
    document = contract()
    document["inputs"]["support"] = {"type": "Packet"}
    operation = document["operations"]["analyze"]
    operation["inputs"]["support"] = {"type": "Packet"}
    operation["outputs"]["support"] = {"type": "Packet"}
    document["flow"]["steps"][0]["arguments"]["support"] = {"ref": "inputs.support"}
    document["outputs"]["support"] = {
        "type": "Packet",
        "value": {"ref": "steps.analyze.outputs.support"},
    }
    result = converted(document)
    assert result["conversion_status"] == "converted"
    assert result["contract"] == document
    calls = [
        entry for entry in result["source_mapping"] if entry["role"] == "source_call"
    ]
    assert len(calls) == 1
    # Both source inputs must reach the same original operation occurrence.
    dependencies = {
        edge["source"]
        for edge in result["graph"]["edges"]
        if edge["target"] == calls[0]["occurrence"] and edge["kind"] == "data"
    }
    assert {"port_request", "port_support"} <= dependencies
    compile_program(elaborate(check(parse_source(result["prism_source"]))))


def test_zero_port_operation_and_empty_outputs_remain_a_real_source_call():
    document = contract()
    document["operations"]["analyze"].update(inputs={}, outputs={})
    document["flow"]["steps"][0]["arguments"] = {}
    document["outputs"] = {}
    result = converted(document)
    assert result["conversion_status"] == "converted"
    assert result["contract"]["outputs"] == {}
    assert (
        len(
            [
                entry
                for entry in result["source_mapping"]
                if entry["role"] == "source_call"
            ]
        )
        == 1
    )
    compile_program(elaborate(check(parse_source(result["prism_source"]))))


def test_optional_inputs_remain_typed_presence_values_in_the_source_graph():
    document = contract()
    document["inputs"]["support"] = {"type": "Packet", "required": False}
    document["operations"]["analyze"]["inputs"]["support"] = {
        "type": "Packet",
        "required": False,
    }
    document["flow"]["steps"][0]["arguments"]["support"] = {"ref": "inputs.support"}
    result = converted(document)
    assert result["conversion_status"] == "converted"
    assert not result["runnable"]  # Source remains specification-only.
    assert result["contract"] == document
    mapping = next(
        row for row in result["source_mapping"] if row["role"] == "source_call"
    )
    assert any(
        edge["source"] == "port_support"
        and edge["target"] == mapping["occurrence"]
        and edge["kind"] == "data"
        for edge in result["graph"]["edges"]
    )
    compile_program(elaborate(check(parse_source(result["prism_source"]))))


def test_switch_keeps_every_branch_and_explicit_condition_dataflow():
    document = switch_contract()
    result = converted(document)
    assert result["conversion_status"] == "converted"
    assert result["contract"] == document
    assert not result["runnable"]
    calls = [row for row in result["source_mapping"] if row["role"] == "source_call"]
    assert len(calls) == 3
    assert len({row["occurrence"] for row in calls}) == 3
    assert [row["source"] for row in calls] == [
        "flow.cases[0].body.steps[0]",
        "flow.cases[1].body.steps[0]",
        "flow.default.steps[0]",
    ]
    router = next(
        row for row in result["source_mapping"] if row["role"] == "control_router"
    )
    assert router["conditions"] == [case["when"] for case in document["flow"]["cases"]]
    assert any(
        edge["source"] == "port_request"
        and edge["target"] == router["occurrence"]
        and edge["kind"] == "data"
        for edge in result["graph"]["edges"]
    )
    assert all(
        any(node["id"] == call["occurrence"] for node in result["graph"]["nodes"])
        for call in calls
    )
    assert (
        len(
            {
                edge["label"]
                for edge in result["graph"]["edges"]
                if edge["source"] == router["occurrence"]
                and edge["label"].startswith("case ")
            }
        )
        == 3
    )
    assert list(result["payload_projections"]["Packet"].values()) == [["text"]]
    assert converted(document) == result


def test_unsupported_comparison_is_diagnostic_and_never_guessed():
    document = switch_contract()
    document["types"]["Packet"]["schema"]["properties"]["text"] = {"type": "integer"}
    for case in document["flow"]["cases"]:
        case["body"]["steps"][0]["arguments"]["request"]["literal"]["text"] = 1
    document["flow"]["default"]["steps"][0]["arguments"]["request"]["literal"][
        "text"
    ] = 1
    document["flow"]["cases"][0]["when"] = {
        "eq": [{"ref": "inputs.request.text"}, {"literal": 1}]
    }
    document["flow"]["cases"][1]["when"] = {"literal": True}
    result = converted(document)
    assert result["conversion_status"] == "unsupported"
    assert not result["runnable"]
    assert "typed scalar adapter" in result["diagnostics"][0]


def test_switch_resolves_received_transitive_field_schema_without_changing_contract():
    import json
    from mcp_catalog_fixture import asset

    document = switch_contract()
    schema = document["types"]["Packet"]["schema"]
    schema["properties"]["text"] = {"$ref": "value.json#/$defs/text"}
    document["types"]["Packet"]["schema"] = "schemas/packet.json"
    assets = snapshot(document) + [
        asset("skills/analyze/schemas/packet.json", json.dumps(schema)),
        asset(
            "skills/analyze/schemas/value.json",
            json.dumps({"$defs": {"text": {"type": "string"}}}),
        ),
    ]
    workflow = workflow_documents([WORKFLOW_PATH], assets)[0]
    assert workflow["condition_field_types"]["Packet"]["text"] == "string"
    result = compile_workflow("mcp:first", workflow)
    assert result["conversion_status"] == "converted"
    assert result["contract"] == document
    assert list(result["payload_projections"]["Packet"].values()) == [["text"]]
    assert "file:" not in str(workflow["condition_field_types"])
    assert not result["runnable"]


def test_received_non_string_condition_remains_unsupported():
    import json
    from mcp_catalog_fixture import asset

    document = switch_contract()
    schema = document["types"]["Packet"]["schema"]
    schema["properties"]["text"] = {"type": "integer"}
    document["types"]["Packet"]["schema"] = "schemas/packet.json"
    for case in document["flow"]["cases"]:
        case["body"]["steps"][0]["arguments"]["request"]["literal"]["text"] = 1
    document["flow"]["default"]["steps"][0]["arguments"]["request"]["literal"][
        "text"
    ] = 1
    document["flow"]["cases"][0]["when"] = {
        "eq": [{"ref": "inputs.request.text"}, {"literal": 1}]
    }
    document["flow"]["cases"][1]["when"] = {"literal": True}
    assets = snapshot(document) + [
        asset("skills/analyze/schemas/packet.json", json.dumps(schema))
    ]
    workflow = workflow_documents([WORKFLOW_PATH], assets)[0]
    assert workflow["condition_field_types"]["Packet"]["text"] == "integer"
    result = compile_workflow("mcp:first", workflow)
    assert result["conversion_status"] == "unsupported"
    assert not result["runnable"]
    assert "typed scalar adapter" in result["diagnostics"][0]
