# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Unified skill discovery. Workflow skills carry portable PRISM YAML and bindings."""

import json
from pathlib import PurePosixPath

import yaml
from jsonschema import Draft202012Validator

from .contracts import CatalogError, asset_bytes, asset_path, skill_document
from .models import item_id
from .bindings import tool_interface
from .prism_yaml_validator import UniqueLoader, validate_workflow, executor_invocations

SCHEMA = "agent-skills.mcp/v1"


def declarations(paths, payloads):
    documents = {}
    for path in paths:
        try:
            document = yaml.load(payloads[path].decode(), Loader=UniqueLoader)
            validate_workflow(document)
        except (ValueError, KeyError, UnicodeError, yaml.YAMLError) as exc:
            raise CatalogError(f"Invalid PRISM declaration {path}: {exc}") from exc
        if document["id"] in documents:
            raise CatalogError("Duplicate PRISM workflow ID")
        documents[document["id"]] = document
    # Resolve the finite declaration graph without recursively expanding execution.
    for document in documents.values():
        stages = {stage["id"]: stage for stage in document["stages"]}

        def source_type(source):
            if "workflow_input" in source:
                return document["inputs"][source["workflow_input"]]["type"]
            ref = source.get("stage_output", source.get("previous_output"))
            ref = ref[0] if isinstance(ref, list) else ref
            stage, port = ref.split(".")
            return stages[stage]["outputs"][port]["type"]

        for stage in document["stages"]:
            for invocation in executor_invocations(stage):
                child = documents.get(invocation["workflow"])
                if child is None:
                    raise CatalogError("Unresolved PRISM child workflow")
                expected = {
                    name: port["type"] for name, port in child["inputs"].items()
                }
                actual = {}
                for name, source in invocation["inputs"].items():
                    if "input" in source:
                        projected = stage["inputs"][source["input"]]
                        if "previous_output" in projected:
                            raise CatalogError(
                                "Optional value supplied to required child input"
                            )
                        actual[name] = source_type(projected)
                    else:
                        actual[name] = stage["outputs"][source["iteration_state"]][
                            "type"
                        ]
                if actual != expected:
                    raise CatalogError("PRISM child input interface mismatch")
                outputs = {
                    name: next(
                        s
                        for s in child["stages"]
                        if s["id"] == port["stage_output"].split(".")[0]
                    )["outputs"][port["stage_output"].split(".")[1]]
                    for name, port in child["outputs"].items()
                }
                if "iterate" in stage:
                    for name, source in stage["iterate"]["carry"].items():
                        if outputs.get(source["body_output"]) != stage["outputs"][name]:
                            raise CatalogError("PRISM iteration carry type mismatch")
                elif outputs != stage["outputs"]:
                    raise CatalogError("PRISM child output interface mismatch")
    return documents


async def discover_skills(remote, tools, manifest):
    if not isinstance(manifest.get("skills"), list):
        raise CatalogError("list_skills must return all skills")
    assets, expected, rows, seen = {}, {}, [], set()
    for row in manifest["skills"]:
        path = str(asset_path(row["skill_md_path"]))
        if path in seen:
            raise CatalogError("Duplicate skill identity")
        seen.add(path)
        directory = PurePosixPath(path).parent
        if not isinstance(row.get("files"), list):
            raise CatalogError("Skill files are required")
        paths = set()
        for entry in row["files"]:
            entry_path = str(asset_path(entry["path"]))
            if (
                not PurePosixPath(entry_path).is_relative_to(directory)
                or entry_path in paths
            ):
                raise CatalogError("Skill file is duplicated or outside its directory")
            paths.add(entry_path)
            if entry_path in expected and expected[entry_path] != entry["sha256"]:
                raise CatalogError("Conflicting skill file digests")
            expected[entry_path] = entry["sha256"]
        if path not in paths:
            raise CatalogError("Skill manifest omits SKILL.md")
        rows.append((row, paths))
    paths = list(expected)
    batch_size = 64 if any(tool.name == "read_agent_assets" for tool in tools) else 1
    for offset in range(0, len(paths), batch_size):
        selected = paths[offset : offset + batch_size]
        if batch_size == 1:
            received = [await remote.call("read_agent_asset", {"path": selected[0]})]
        else:
            received = (await remote.call("read_agent_assets", {"paths": selected}))[
                "assets"
            ]
        if len(received) != len(selected) or {a.get("path") for a in received} != set(
            selected
        ):
            raise CatalogError("Skill asset batch does not match the requested files")
        for asset in received:
            path = asset["path"]
            if asset.get("sha256") != expected[path]:
                raise CatalogError("Skill snapshot changed during discovery")
            asset_bytes(asset)
            assets[path] = asset
    payloads = {path: asset_bytes(asset) for path, asset in assets.items()}
    skills, workflows = [], []
    advertised = {
        tool.name: tool.model_dump(by_alias=True, exclude_none=True) for tool in tools
    }
    for row, paths in rows:
        path = row["skill_md_path"]
        skill = skill_document(path, payloads[path])
        if (
            row.get("name") != skill["name"]
            or row.get("description") != skill["description"]
        ):
            raise CatalogError("Skill metadata differs from SKILL.md")
        skills.append(skill)
        directory = str(PurePosixPath(path).parent)
        workflow_path = directory + "/workflow.yaml"
        if not skill["name"].endswith("-workflow"):
            continue
        if workflow_path not in paths:
            raise CatalogError("Workflow skill is missing workflow.yaml")
        runtime_path = directory + "/runtime.json"
        if runtime_path not in paths:
            raise CatalogError("Workflow skill is missing runtime.json")
        runtime = json.loads(payloads[runtime_path])
        if runtime.get("schema") != "agent-skills.prism-runtime/v1":
            raise CatalogError("Unsupported PRISM runtime metadata")
        declaration_paths = runtime.get("workflows", [])
        if (
            workflow_path not in declaration_paths
            or not set(declaration_paths) <= paths
        ):
            raise CatalogError(
                "Workflow declaration closure is missing from skill files"
            )
        documents = declarations(declaration_paths, payloads)
        root = yaml.load(payloads[workflow_path], Loader=UniqueLoader)
        if root["id"] != runtime.get("workflow_id"):
            raise CatalogError("Runtime workflow identity mismatch")
        for key in ("input_schema", "output_schema"):
            schema = runtime[key]
            Draft202012Validator.check_schema(schema)
            ports = root["inputs"] if key == "input_schema" else root["outputs"]
            if (
                schema.get("type") != "object"
                or set(schema.get("properties", {})) != set(ports)
                or set(schema.get("required", [])) != set(ports)
                or schema.get("additionalProperties") is not False
            ):
                raise CatalogError("Runtime public port schema mismatch")

            # Offline schemas only: never resolve arbitrary remote references.
            def check_refs(value):
                if isinstance(value, dict):
                    if "$ref" in value and not value["$ref"].startswith("#/"):
                        raise CatalogError("Runtime schemas must be self-contained")
                    for child in value.values():
                        check_refs(child)
                elif isinstance(value, list):
                    for child in value:
                        check_refs(child)

            check_refs(schema)
        tool = advertised.get(runtime.get("tool"))
        if not isinstance(runtime.get("revision"), str) or not runtime["revision"]:
            raise CatalogError("Runtime revision is required")
        runnable = tool is not None
        if tool:
            schema = tool["inputSchema"]
            arguments = {
                "workflow_id": root["id"],
                "inputs": {},
                "revision": runtime["revision"],
            }
            if not Draft202012Validator(schema).is_valid(arguments):
                raise CatalogError("Workflow execution tool interface mismatch")
        workflows.append(
            {
                "format": "prism-workflow/v1",
                "native_id": skill["native_id"],
                "name": root.get("name", skill["name"]),
                "description": skill["description"],
                "source_path": workflow_path,
                "contract": root,
                "declarations": documents,
                "runtime_binding": runtime,
                "tool_interface": tool_interface(tool) if tool else None,
                "runnable": runnable,
                "runtime_status": "runnable" if runnable else "inspection_only",
                "conversion_status": "validated",
                "diagnostics": [] if runnable else ["Execution tool unavailable"],
                "validation": {"valid": True, "runtime_bindings_verified": False},
            }
        )
    return {
        "schema_version": "lunar.mcp-source/v1",
        "catalog_standard": SCHEMA,
        "skills": skills,
        "workflows": workflows,
        "assets": list(assets.values()),
        "tools": list(advertised.values()),
    }


def compile_skill_workflow(source, workflow):
    return {
        **workflow,
        "source_id": source,
        "id": item_id(source, workflow["native_id"]),
    }


async def execute_skill_workflow(workflow, inputs, remote, authorize):
    from .execution import ExecutionRejected, digest, validate_payload

    binding = workflow["runtime_binding"]
    validate_payload(binding["input_schema"], inputs, location="workflow inputs")
    await authorize()
    tools = {
        tool.name: tool.model_dump(by_alias=True, exclude_none=True)
        for tool in await remote.tools()
    }
    tool = tools.get(binding["tool"])
    if tool is None or tool_interface(tool) != workflow["tool_interface"]:
        raise ExecutionRejected(
            "Workflow execution interface changed; refresh the connection"
        )
    await authorize()
    response = await remote.call(
        binding["tool"],
        {
            "workflow_id": binding["workflow_id"],
            "inputs": inputs,
            "revision": binding["revision"],
        },
    )
    if (
        response.get("schema") != "agent-skills.prism-result/v1"
        or response.get("workflow_id") != binding["workflow_id"]
        or response.get("revision") != binding["revision"]
        or response.get("status") not in {"complete", "exhausted", "error"}
    ):
        raise ExecutionRejected("Invalid workflow execution receipt")
    accepted = response["status"] == "complete"
    if accepted:
        validate_payload(
            binding["output_schema"],
            response.get("outputs"),
            location="workflow outputs",
        )
    return {
        "status": "accepted" if accepted else "failed",
        "outputs": response.get("outputs") if accepted else None,
        "execution_performed": response.get("execution_performed", False),
        "calls": [
            {
                "tool": binding["tool"],
                "execution_performed": response.get("execution_performed", False),
                "status": "accepted" if accepted else "rejected",
                "native_receipt": response,
            }
        ],
        "runtime": response,
        "input_digest": digest(inputs),
        "output_digest": digest(response["outputs"]) if accepted else None,
        "replay_artifacts": {},
    }
