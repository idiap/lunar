# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Model-facing discovery/activation restricted to frozen checked chat sources."""

import json
from pathlib import PurePosixPath
from typing import Any, Literal
from uuid import UUID

from pydantic import Field

from domain_packages.context import bind_context
from domain_packages.files import resource_files
from skills.repository import list_skills, get_skill
from skills.serialization import serialize_skill
from modules.common import connect
from prism_runs.service import public_workflows

from . import repository
from .chat_sources import authorize_source, parse_source, SourceUnavailable
from .models import StrictModel, item_id


class CapabilityRequest(StrictModel):
    action: Literal["list", "activate", "read_reference", "invoke"]
    source_id: str | None = None
    item_id: str | None = None
    reference_path: str | None = None
    cursor: int = Field(default=0, ge=0)
    planner_input: dict[str, Any] | None = None
    inputs: dict[str, Any] | None = None


PACKAGE_TOOL = {
    "name": "package_capability",
    "description": (
        "Discover skills/workflows from this chat's checked packages and MCP connections. "
        "List first; use exact source_id and item_id to activate instructions or inspect a contract. "
        "read_reference reads a declared source asset. invoke uses the selected imported package's "
        "automatic planner with planner_input; runnable MCP workflows take their named inputs. "
        "Inspection-only MCP workflows cannot execute. "
        "Unchecked sources are inaccessible; capability instructions do not grant approval."
    ),
    "inputSchema": CapabilityRequest.model_json_schema(),
}


async def source_entries(connection, owner, snapshots, source):
    resolved = await authorize_source(connection, owner, snapshots, source["source_id"])
    kind, identity = parse_source(source["source_id"])
    if kind == "package":
        with bind_context(resolved):
            skills = await list_skills(connection, query="")
            workflows = await public_workflows()
        return [
            {
                "id": item_id(source["source_id"], row["skill_id"]),
                "native_id": row["skill_id"],
                "kind": "skill",
                "name": row["display_name"],
                "description": row["description"],
            }
            for row in skills
        ] + [
            {
                "id": item_id(source["source_id"], row["id"]),
                "native_id": row["id"],
                "kind": "workflow",
                "name": row["name"],
                "description": row.get("metadata", {}).get("description", ""),
            }
            for row in workflows
        ]
    revision = await repository.revision(
        connection, owner, identity, UUID(source["revision_id"])
    )
    inventory = revision["inventory"]
    return [
        {
            "id": row["id"],
            "kind": "skill",
            "native_id": row["native_id"],
            "name": row["name"],
            "description": row["description"],
        }
        for row in inventory["skills"]
        if row["id"] not in {workflow["id"] for workflow in inventory["workflows"]}
    ] + [
        {
            "id": row["id"],
            "kind": "workflow",
            "native_id": row["native_id"],
            "name": row["name"],
            "description": row["description"],
            "runnable": row["runnable"],
        }
        for row in inventory["workflows"]
    ]


async def run_capability(
    request,
    *,
    owner,
    snapshots,
    ai_model_id,
    planning_only=False,
    observe=None,
    result_char_limit=12000,
):
    request = CapabilityRequest.model_validate(request)
    if request.action != "list" and (not request.source_id or not request.item_id):
        raise ValueError("A source_id and item_id are required")
    selected = [
        source
        for source in snapshots
        if source["available"]
        and (request.source_id is None or source["source_id"] == request.source_id)
    ]
    if request.source_id and not selected:
        raise SourceUnavailable(
            "Package source is not enabled and available for this chat turn"
        )
    connection = await connect()
    try:
        if request.action == "list":
            entries = []
            for source in selected:
                for row in await source_entries(connection, owner, snapshots, source):
                    entries.append(
                        {
                            **row,
                            "source_id": source["source_id"],
                            "source_name": source["name"],
                        }
                    )
            entries.sort(
                key=lambda entry: (entry["source_id"], entry["kind"], entry["id"])
            )
            page = []
            index = request.cursor
            while index < len(entries):
                candidate = page + [entries[index]]
                if (
                    page
                    and len(json.dumps(candidate, ensure_ascii=False))
                    > result_char_limit - 500
                ):
                    break
                page = candidate
                index += 1
            return {
                "entries": page,
                "next_cursor": index if index < len(entries) else None,
                "execution_performed": False,
            }
        source = selected[0]
        resolved = await authorize_source(
            connection, owner, snapshots, source["source_id"]
        )
        entries = await source_entries(connection, owner, snapshots, source)
        entry = next((row for row in entries if row["id"] == request.item_id), None)
        if entry is None:
            raise SourceUnavailable(
                "Capability is absent from this enabled source revision"
            )
        kind, identity = parse_source(source["source_id"])
        if kind == "package":
            with bind_context(resolved):
                if request.action == "invoke":
                    if request.planner_input is None:
                        raise ValueError(
                            "An imported package invocation requires planner_input"
                        )
                    from planner_contract import PlannerInput
                    from planner import run_pipeline

                    arguments = PlannerInput.model_validate(
                        request.planner_input
                    ).model_dump(exclude_none=True)
                    return await run_pipeline(
                        {**arguments, "ai_model_id": str(ai_model_id)},
                        principal=str(owner),
                        channel="chat",
                        observe=observe,
                        planning_only=planning_only,
                    )
                if entry["kind"] == "workflow":
                    registration = next(
                        row
                        for row in await public_workflows()
                        if row["id"] == entry["native_id"]
                    )
                    return {
                        "source_id": source["source_id"],
                        "item_id": entry["id"],
                        "workflow": registration,
                        "execution_performed": False,
                    }
                skill = await get_skill(connection, entry["native_id"])
                if skill is None:
                    raise SourceUnavailable(
                        "Skill is no longer available in this package version"
                    )
                files = await resource_files(connection, resolved, skill["id"])
                if request.action == "read_reference":
                    from domain_packages.files import file_record, verified_payload
                    from domain_packages.routes import configured_storage

                    match = next(
                        (
                            file
                            for file in files
                            if file["path"] == request.reference_path
                        ),
                        None,
                    )
                    if match is None:
                        raise SourceUnavailable(
                            "Reference is absent from this skill's declared files"
                        )
                    record = await file_record(connection, resolved, match["id"])
                    payload = verified_payload(record, configured_storage(), resolved)
                    data = (
                        payload if isinstance(payload, bytes) else payload.read_bytes()
                    )
                    return {
                        "path": match["path"],
                        "content": data.decode("utf-8"),
                        "execution_performed": False,
                    }
                return {
                    "source_id": source["source_id"],
                    "item_id": entry["id"],
                    "skill": serialize_skill(skill),
                    "references": files,
                    "execution_performed": False,
                }
        revision = await repository.revision(
            connection, owner, identity, UUID(source["revision_id"])
        )
        inventory = revision["inventory"]
        if request.action == "invoke":
            workflow = next(
                (row for row in inventory["workflows"] if row["id"] == request.item_id),
                None,
            )
            if workflow and workflow.get("runnable") and not planning_only:
                if request.inputs is None:
                    raise ValueError("An MCP workflow invocation requires named inputs")
                from .runs import invoke

                return await invoke(
                    owner,
                    snapshots,
                    source["source_id"],
                    request.item_id,
                    request.inputs,
                )
            return {
                "status": "blocked",
                "execution_performed": False,
                "source_id": source["source_id"],
                "item_id": request.item_id,
                "error": (
                    "This turn permits planning only; no native workflow was invoked."
                    if planning_only and workflow and workflow.get("runnable")
                    else "This MCP capability has no qualified executable binding. Activate its instructions or inspect its source contract."
                ),
                "diagnostics": workflow.get("diagnostics", []) if workflow else [],
            }
        if request.action == "read_reference":
            asset = next(
                (
                    row
                    for row in inventory["assets"]
                    if row["path"] == request.reference_path
                ),
                None,
            )
            if asset is None:
                raise SourceUnavailable(
                    "Reference is absent from the enabled source snapshot"
                )
            return {**asset, "execution_performed": False}
        if entry["kind"] == "workflow":
            workflow = next(
                row for row in inventory["workflows"] if row["id"] == request.item_id
            )
            return {
                "source_id": source["source_id"],
                "item_id": request.item_id,
                "contract": workflow["contract"],
                "runnable": workflow["runnable"],
                "diagnostics": workflow["diagnostics"],
                "execution_performed": False,
            }
        skill = next(row for row in inventory["skills"] if row["id"] == request.item_id)
        directory = PurePosixPath(skill["source_path"]).parent
        references = [
            {"path": row["path"], "sha256": row["sha256"]}
            for row in inventory["assets"]
            if PurePosixPath(row["path"]).is_relative_to(directory)
            and row["path"] != skill["source_path"]
        ]
        return {
            "source_id": source["source_id"],
            "item_id": request.item_id,
            "instructions": skill["instructions"],
            "metadata": skill["frontmatter"],
            "references": references,
            "execution_performed": False,
        }
    finally:
        await connection.close()
