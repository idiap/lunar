# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Tool labels come from PRISM literals, including source-defined wrappers."""

from domain_packages.format.source_workflows import SourceProject

STAGES = ["problem_framing", "mechanism_proposing", "assembly_compilation",
          "structure_validation", "simulation_optimization", "interpretation",
          "feasibility_assessment", "reporting"]

SOURCE = '''def invoke(request: String, access: ToolCall) -> Result[String, ToolError] ! {Tool.Call}:
    return tool_call[String]("source.fetch", request, connect[String]("fixture"), access)

def child_call(request: String, access: ToolCall) -> Result[String, ToolError] ! {Tool.Call}:
    return tool_call[String]("child.operation", request, connect[String]("fixture"), access)

workflow child(request: String, access: ToolCall) -> String
    fails ToolError
    ! {Tool.Call}:
    [value: child_call(request, access)]
    return value

def wrapper(request: String, access: ToolCall) -> Result[String, ToolError] ! {Tool.Call}:
    nested = try solve child(request, access)
    return helper(request, access)

def helper(request: String, access: ToolCall) -> Result[String, ToolError] ! {Tool.Call}:
    return wrapper(request, access) if request == "" else invoke(request, access)

workflow parent(request: String, access: ToolCall) -> String
    fails ToolError
    ! {Tool.Call}:
    [value: wrapper(request, access)]
    return value
'''


def graph(source=SOURCE):
    project = SourceProject({"main.prism": source})
    declaration = next(d for d in project.programs["main.prism"].declarations
                       if getattr(d, "name", "") == "parent")
    return project.graph("main.prism", declaration)


def test_resolves_literal_symbol_through_wrappers_without_expanding_nested_workflows():
    result = graph()
    node = next(n for n in result["nodes"] if n["kind"] == "occurrence")
    assert node["method"] == "wrapper"
    assert [op["name"] for op in node["tool_operations"]] == ["source.fetch"]
    operation = node["tool_operations"][0]
    assert operation["source"] == "main.prism"
    assert '"source.fetch"' in SOURCE.splitlines()[operation["source_span"]["line"]-1]
    assert all(n["id"] != "access" for n in result["nodes"])
    assert all(e["source"] != "access" and e["target"] != "access" for e in result["edges"])
    assert {"name": "access", "type": "ToolCall"} in result["input"]
    assert [n["tool_operations"][0]["name"] for n in result["nodes"] if n["kind"] == "occurrence"] == ["source.fetch"]


def test_changing_the_literal_changes_the_label_metadata_without_changing_topology():
    original, changed = graph(), graph(SOURCE.replace('"source.fetch"', '"source.refresh"'))
    assert original["edges"] == changed["edges"]
    assert [n["id"] for n in original["nodes"]] == [n["id"] for n in changed["nodes"]]
    node = next(n for n in changed["nodes"] if n["kind"] == "occurrence")
    assert node["tool_operations"][0]["name"] == "source.refresh"


def test_dynamic_symbols_are_not_guessed_from_function_names():
    source = SOURCE.replace('"source.fetch", request', 'request, request')
    node = next(n for n in graph(source)["nodes"] if n["kind"] == "occurrence")
    assert "tool_operations" not in node


def test_connection_qualification_does_not_change_logical_operation_evidence():
    original = graph()
    qualified = graph(SOURCE.replace('"fixture"', '"mcp:a-much-longer-connection-identity"'))
    assert original == qualified


def test_capability_omission_follows_the_prism_type_not_the_parameter_name():
    result = graph(SOURCE.replace("access", "authority"))
    assert all(n["id"] != "authority" for n in result["nodes"])
    assert {"name": "authority", "type": "ToolCall"} in result["input"]
    data_source = '''def echo(value: String) -> String:
    return value

workflow parent(access: String) -> String:
    [value: echo(access)]
    return value
'''
    result = graph(data_source)
    assert any(n["id"] == "access" and n["output_type"] == "String" for n in result["nodes"])
    assert any(e["source"] == "access" and e["target"] == "value" for e in result["edges"])


def test_imported_tool_helper_keeps_its_actual_source_location():
    source = '''from tools import invoke

workflow parent(request: String, access: ToolCall) -> String
    fails ToolError
    ! {Tool.Call}:
    [value: invoke(request, access)]
    return value
'''
    project = SourceProject({"main.prism": source, "tools.prism": SOURCE.split("\ndef child_call")[0]})
    declaration = next(d for d in project.programs["main.prism"].declarations
                       if getattr(d, "name", "") == "parent")
    node = next(n for n in project.graph("main.prism", declaration)["nodes"] if n["kind"] == "occurrence")
    assert node["tool_operations"][0]["name"] == "source.fetch"
    assert node["tool_operations"][0]["source"] == "tools.prism"


def retry_source():
    helpers = "\n\n".join(
        f'def {name}(request: String, access: ToolCall) -> Result[String, ToolError] ! {{Tool.Call}}:\n'
        f'    return tool_call[String]("{name}", request, connect[String]("fixture"), access)'
        for name in STAGES
    )
    return helpers + '''

workflow parent(request: String, access: ToolCall) -> String
    fails ToolError
    ! {Tool.Call}:
    sequence:
        [state: problem_framing(request, access)]
        repeat refinement_policy(20, until = state != "proposal"):
            repeat refinement_policy(20, until = state != "proposal"):
                repeat refinement_policy(20, until = state != "proposal"):
                    [state: mechanism_proposing(state, access)]
                [state: assembly_compilation(state, access)]
                [state: structure_validation(state, access)]
            repeat refinement_policy(20, until = state != "simulation"):
                [state: simulation_optimization(state, access)]
                [state: interpretation(state, access)]
                [state: feasibility_assessment(state, access)]
        repeat refinement_policy(3, until = state != "reporting"):
            [state: reporting(state, access)]
    return state
'''


def test_tool_workflow_has_only_operation_boxes_and_direct_backward_repeat_arrows():
    source = retry_source()
    result = graph(source)
    nodes = {n["id"]: n for n in result["nodes"]}
    assert len(nodes) == 8
    assert all(n["kind"] == "occurrence" for n in nodes.values())
    assert [n["tool_operations"][0]["name"] for n in nodes.values()] == STAGES
    assert result["failure"] == "ToolError"
    assert all(n["failure_type"] == "ToolError" for n in nodes.values())
    assert result["output"] == "String"
    assert {"name": "access", "type": "ToolCall"} in result["input"]
    repeats = [e for e in result["edges"] if e["kind"] == "repeat"]
    assert len(result["edges"]) == 12 and len(repeats) == 5
    pairs = {(nodes[e["source"]]["method"], nodes[e["target"]]["method"]) for e in repeats}
    assert pairs == {
        ("mechanism_proposing", "mechanism_proposing"),
        ("structure_validation", "mechanism_proposing"),
        ("feasibility_assessment", "simulation_optimization"),
        ("feasibility_assessment", "mechanism_proposing"),
        ("reporting", "reporting"),
    }
    for edge in repeats:
        assert edge["source_file"] == "main.prism"
        assert edge["source_code"] == source.splitlines()[edge["source_span"]["line"]-1].strip()
        assert edge["policy"]["arguments"][0]["value"]["value"] in {3, 20}
        assert edge["until"] is not None


def test_editing_a_repeat_updates_its_backward_arrow_bound():
    original = graph(retry_source())
    changed = graph(retry_source().replace("refinement_policy(3,", "refinement_policy(2,"))
    assert original["nodes"] == changed["nodes"]
    original_edge = next(e for e in original["edges"] if e["source"] == e["target"] and "(3," in e.get("source_code", ""))
    changed_edge = next(e for e in changed["edges"] if e["source"] == original_edge["source"] and e["kind"] == "repeat")
    assert changed_edge["policy"]["arguments"][0]["value"]["value"] == 2
