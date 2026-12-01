# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""The displayed graph is an unmodified projection of verified PRISM bytes."""

from copy import deepcopy
import hashlib
import pytest
from domain_packages.format.source_workflows import SourceProject
from mcp_connections.contracts import CatalogError, workflow_documents
from mcp_connections.workflow_compiler import compile_workflow
from mcp_catalog_fixture import contract, snapshot, asset, WORKFLOW_PATH

PATH = "catalog/workflows/prism/design.prism"
STAGES = ["problem_framing", "mechanism_proposing", "assembly_compilation",
          "structure_validation", "simulation_optimization", "interpretation",
          "feasibility_assessment", "reporting"]


def source():
    declarations = "\n\n".join(
        f"def {name}(packet: Packet) -> Packet:\n    return packet" for name in STAGES
    )
    nodes = "\n".join(f"        [stage_{i}: {name}({'request' if i == 0 else 'stage_'+str(i-1)})]"
                      for i, name in enumerate(STAGES))
    return ("type Packet:\n    payload_json: String\n\n" + declarations +
            "\n\nworkflow design(request: Packet) -> Packet:\n    sequence:\n" + nodes +
            "\n    return stage_7\n\ndef main(request: Packet) -> Packet:\n    return solve design(request)\n")


def authored(text):
    doc = contract()
    doc["operations"] = {name: deepcopy(doc["operations"]["analyze"]) for name in STAGES}
    doc["flow"]["steps"] = [{"id": name, "kind": "call", "operation": name,
        "arguments": {"request": {"ref": "inputs.request"}}} for name in STAGES]
    doc["outputs"]["candidate"]["value"]["ref"] = "steps.reporting.outputs.candidate"
    doc["extensions"]["lunar.prism"] = {"source": PATH, "declaration": "design", "payload_projections": {}}
    doc["provenance"]["sources"].append({"path": PATH, "digest": "sha256:"+hashlib.sha256(text.encode()).hexdigest()})
    return doc


def converted(text):
    doc = authored(text)
    workflow = workflow_documents([WORKFLOW_PATH], [*snapshot(doc), asset(PATH, text)])[0]
    return compile_workflow("mcp:source", workflow)


def test_eight_stage_graph_is_exact_source_projection():
    text = source()
    result = converted(text)
    project = SourceProject({PATH: text})
    declaration = next(d for d in project.programs[PATH].declarations if getattr(d, "name", "") == "design")
    assert result["graph"] == project.graph(PATH, declaration)
    assert result["prism_source"] == text
    assert [n["method"] for n in result["graph"]["nodes"] if n["kind"] == "occurrence"] == STAGES
    assert "stage_graph" not in result
    assert "architecture_view" not in result


def test_editing_prism_updates_graph_without_editing_an_image():
    original = converted(source())
    changed = converted(source().replace("stage_3", "validated_geometry"))
    assert changed["graph"] != original["graph"]
    assert "validated_geometry" in {n["id"] for n in changed["graph"]["nodes"]}
    assert "stage_3" not in {n["id"] for n in changed["graph"]["nodes"]}


def test_missing_stage_cannot_publish_a_stale_eight_stage_graph():
    text = source().replace("        [stage_3: structure_validation(stage_2)]\n", "").replace("simulation_optimization(stage_3)", "simulation_optimization(stage_2)")
    result = converted(text)
    assert result["conversion_status"] == "unsupported"
    assert "graph" not in result


def test_displayed_workflow_must_be_the_executed_entrypoint():
    result = converted(source().replace("return solve design(request)", "return request"))
    assert result["conversion_status"] == "unsupported"
    assert "graph" not in result


@pytest.mark.parametrize("mutation", ["removed", "rebudgeted"])
def test_retry_controls_cannot_disappear_while_stage_calls_remain(mutation):
    text = source().replace(
        "workflow design(",
        "def document_retry(limit: Int) -> RefinementPolicy:\n    return refinement_policy(limit)\n\nworkflow design(",
    ).replace(
        "        [stage_7: reporting(stage_6)]",
        "        repeat document_retry(3, until = True):\n            [stage_7: reporting(stage_6)]",
    )
    doc = authored(text)
    report = doc["flow"]["steps"][-1]
    doc["flow"]["steps"][-1] = {
        "id": "document_retry", "kind": "loop", "state_type": "Packet",
        "initial": {"literal": {"text": "request"}}, "max_iterations": 3,
        "on_exhausted": "fail", "body": report,
        "next_state": {"ref": "body.outputs.candidate"}, "until": {"literal": True},
        "outputs": {"candidate": {"type": "Packet", "value": {"ref": "body.outputs.candidate"}}},
    }
    doc["outputs"]["candidate"]["value"] = {"ref": "steps.document_retry.outputs.candidate"}
    def compile_text(value):
        doc["provenance"]["sources"][-1]["digest"] = "sha256:" + hashlib.sha256(value.encode()).hexdigest()
        workflow = workflow_documents([WORKFLOW_PATH], [*snapshot(doc), asset(PATH, value)])[0]
        return compile_workflow("mcp:source", workflow)
    assert compile_text(text)["conversion_status"] == "converted"
    if mutation == "removed":
        text = text.replace("        repeat document_retry(3, until = True):\n", "").replace(
            "            [stage_7:", "        [stage_7:")
    else:
        text = text.replace("document_retry(3,", "document_retry(4,")
    result = compile_text(text)
    assert result["conversion_status"] == "unsupported"
    assert "retry controls" in result["diagnostics"][0]
    assert "graph" not in result


@pytest.mark.parametrize("change", ["missing", "uncited", "stale"])
def test_native_source_must_be_received_and_digest_bound(change):
    text = source()
    doc = authored(text)
    assets = [*snapshot(doc), asset(PATH, text)]
    if change == "missing":
        assets.pop()
    else:
        if change == "uncited":
            doc["provenance"]["sources"] = [s for s in doc["provenance"]["sources"] if s["path"] != PATH]
        else:
            doc["provenance"]["sources"][-1]["digest"] = "sha256:" + "0"*64
        assets = [*snapshot(doc), asset(PATH, text)]
    with pytest.raises(CatalogError):
        workflow_documents([WORKFLOW_PATH], assets)
