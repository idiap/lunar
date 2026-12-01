# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
# SPDX-License-Identifier: Apache-2.0
"""Exercise generated PRISM loops with the real parser, checker and runtime."""

import json

import pytest
from prism.language import parse_source, check, elaborate, compile as compile_program
from prism.language.core import Ok, Err
from prism.runtime import FakeEffectHandler, run

from mcp_connections.workflow_compiler import compile_workflow
from mcp_catalog_fixture import contract, switch_contract
from test_mcp_workflow_compiler import converted


def loop_contract():
    document = contract()
    document["types"].update(
        StopFlag={"schema": {"type": "boolean"}},
        Text={"schema": {"type": "string"}},
    )
    document["operations"]["analyze"]["outputs"]["stop"] = {"type": "StopFlag"}
    document["flow"] = {
        "kind": "loop",
        "state_type": "Packet",
        "initial": {"ref": "inputs.request"},
        "max_iterations": 4,
        "on_exhausted": "budget_exhausted",
        "body": {
            "kind": "call",
            "operation": "analyze",
            "arguments": {"request": {"ref": "loop.state"}},
        },
        "next_state": {"ref": "body.outputs.candidate"},
        "until": {"ref": "body.outputs.stop"},
        "outputs": {"candidate": {"type": "Packet", "value": {"ref": "loop.state"}}},
    }
    document["outputs"] = {
        "candidate": {"type": "Packet", "value": {"ref": "flow.outputs.candidate"}},
        "text": {"type": "Text", "value": {"ref": "flow.outputs.candidate.text"}},
    }
    return document


def test_loop_keeps_native_repeat_state_stop_bound_and_exhaustion():
    document = loop_contract()
    result = converted(document)
    assert result["conversion_status"] == "converted"
    assert result["contract"] == document
    assert converted(document) == result
    assert not result["runnable"]
    assert result["runtime_source"] is None
    loop = next(row for row in result["source_mapping"] if row["role"] == "loop")
    for key in (
        "state_type",
        "initial",
        "next_state",
        "until",
        "max_iterations",
        "on_exhausted",
    ):
        assert loop[key] == document["flow"][key]
    assert any(edge["kind"] == "repeat" for edge in result["graph"]["edges"])
    assert any(
        edge["kind"] == "guard" and edge["label"] == "exhausted → stop"
        for edge in result["graph"]["edges"]
    )
    assert "repeat refinement_policy(4, until = " in result["prism_source"]
    assert 'disposition="budget_exhausted"' in result["prism_source"]
    assert list(result["payload_projections"]["Packet"].values()) == [["text"]]


@pytest.mark.parametrize("stop_at", [1, 2, 4, None])
def test_generated_loop_executes_carried_state_and_stops_exactly(stop_at):
    result = converted(loop_contract())
    call = next(row for row in result["source_mapping"] if row["role"] == "source_call")
    field = next(iter(result["payload_projections"]["Packet"]))

    # Supply a deterministic implementation of the source operation. The actual
    # generated repeat, state adapters, stop predicate and exit execute unchanged.
    def packet(index):
        return (
            "Payload_Packet(payload_json="
            + json.dumps(json.dumps({"text": str(index)}, separators=(",", ":")))
            + ", "
            + field
            + "="
            + json.dumps(json.dumps(str(index)))
            + ")"
        )

    helper = [
        "def advance(request: OperationInput_analyze) -> OperationOutput_analyze:"
    ]
    selected = 'OperationOutput_analyze(port_candidate=request.port_request, port_stop=Payload_StopFlag(payload_json="false"))'
    for index in reversed(range(4)):
        selected = (
            "(OperationOutput_analyze(port_candidate="
            + packet(index + 1)
            + ", port_stop=Payload_StopFlag(payload_json="
            + json.dumps("true" if index + 1 == stop_at else "false")
            + ")) if request.port_request."
            + field
            + " == "
            + json.dumps(json.dumps(str(index)))
            + " else "
            + selected
            + ")"
        )
    helper.extend(
        [
            "    return " + selected,
            "configured = analyze_workflow(" + call["occurrence"] + "=advance)",
            "def main() -> Result[WorkflowOutputs, ReasoningStopped[analyze_workflow]]:",
            "    initial = " + packet(0),
            "    return solve analyze_workflow(initial) using configured(initial)",
        ]
    )
    source = result["prism_source"] + "\n" + "\n".join(helper) + "\n"
    output = run(
        compile_program(elaborate(check(parse_source(source)))),
        handler=FakeEffectHandler(),
    )
    calls = [
        event
        for event in output.trace
        if event.kind == "workflow-node"
        and event.metadata["declared_contract"]["execution_kind"] == "method"
    ]
    assert len(calls) == (stop_at or 4)
    if stop_at is None:
        assert isinstance(output.result, Err)
        assert output.result.error.selector == "exhausted"
        assert output.status == "rejected"
    else:
        assert isinstance(output.result, Ok)
        fields = output.result.value.fields
        assert json.loads(fields["port_candidate"].fields["payload_json"]) == {
            "text": str(stop_at)
        }
        assert json.loads(fields["port_text"].fields["payload_json"]) == str(stop_at)


def test_loop_body_switch_preserves_enum_routes_and_all_calls():
    document = loop_contract()
    routed = switch_contract(reference="loop.state.text")["flow"]
    document["types"]["Packet"]["schema"]["properties"]["text"] = {
        "enum": ["first", "second", "fallback"]
    }
    for body in [case["body"] for case in routed["cases"]] + [routed["default"]]:
        body["outputs"]["stop"] = {
            "type": "StopFlag",
            "value": {"ref": "steps.analyze.outputs.stop"},
        }
    routed["outputs"]["stop"] = {
        "type": "StopFlag",
        "value": {"ref": "selected.outputs.stop"},
    }
    document["flow"]["body"] = routed
    del document["outputs"]["text"]
    result = converted(document)
    assert result["conversion_status"] == "converted"
    assert (
        len([row for row in result["source_mapping"] if row["role"] == "source_call"])
        == 3
    )
    assert (
        len([edge for edge in result["graph"]["edges"] if edge["kind"] == "repeat"])
        == 1
    )


def test_non_boolean_stop_is_diagnostic_instead_of_truthy():
    document = loop_contract()
    document["types"]["StopFlag"]["schema"] = {"type": "string"}
    result = compile_workflow("mcp:test", {"contract": document})
    assert result["conversion_status"] == "unsupported"
    assert "typed scalar adapter" in result["diagnostics"][0]


def test_nested_output_does_not_invent_an_optional_field():
    document = loop_contract()
    document["types"]["Packet"]["schema"]["required"] = []
    result = compile_workflow("mcp:test", {"contract": document})
    assert result["conversion_status"] == "unsupported"
    assert "guaranteed inline schema" in result["diagnostics"][0]


def test_projection_views_propagate_through_an_earlier_input_adapter():
    document = contract()
    document["types"]["Outer"] = {
        "schema": {
            "type": "object",
            "required": ["packet"],
            "properties": {"packet": document["types"]["Packet"]["schema"]},
        }
    }
    document["types"]["Text"] = {"schema": {"type": "string"}}
    document["inputs"]["request"]["type"] = "Outer"
    document["flow"]["steps"][0]["arguments"]["request"] = {
        "ref": "inputs.request.packet"
    }
    document["outputs"]["text"] = {
        "type": "Text",
        "value": {"ref": "steps.analyze.outputs.candidate.text"},
    }
    result = converted(document)
    assert result["conversion_status"] == "converted"
    assert sorted(result["payload_projections"]["Outer"].values()) == [
        ["packet"],
        ["packet", "text"],
    ]


def test_branch_local_loop_is_explicitly_unsupported_until_exits_are_scoped():
    document = loop_contract()
    document["flow"] = {
        "kind": "switch",
        "cases": [{"when": {"literal": True}, "body": document["flow"]}],
        "default": document["flow"],
        "outputs": {},
    }
    result = compile_workflow("mcp:test", {"contract": document})
    assert result["conversion_status"] == "unsupported"
    assert "scoped exit adapter" in result["diagnostics"][0]
