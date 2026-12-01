# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Read the four native registries and reconcile their source asset snapshots."""

import hashlib
import anyio

from .bioagents import PROFILE_TOOL, profile_target

from .contracts import (
    CatalogError,
    asset_bytes,
    asset_path,
    skill_document,
    strict_yaml,
    workflow_documents,
)


def rows(value, *, count_keys=()):
    if not isinstance(value, dict) or not isinstance(value.get("workflows"), list):
        raise CatalogError("The native server returned no workflow registry")
    result = value["workflows"]
    for key in count_keys:
        if key in value and value[key] != len(result):
            raise CatalogError("Native workflow count does not match its registry")
    return result


def identity(document):
    try:
        return tuple(document[key] for key in ("namespace", "id", "version"))
    except (KeyError, TypeError):
        raise CatalogError("Workflow is missing its canonical identity") from None


async def native_workflows(remote, adapter):
    """Use source-owned list/read APIs, never arbitrary executable tool calls."""
    result = []
    if adapter in {"mathformer", "causal-agents", "mechformer"}:
        prefix = adapter.replace("-", "_")
        offset, seen, summaries, expected = 0, set(), [], None
        while True:
            page = await remote.call(
                prefix + "_list_workflows", {"offset": offset, "limit": 1000}
            )
            if not page.get("ok"):
                raise CatalogError("Source workflow discovery failed")
            if expected is not None and expected != page.get("total_count"):
                raise CatalogError("Source catalog changed during discovery")
            expected = page.get("total_count")
            summaries.extend(rows(page))
            offset = page.get("next_offset")
            if offset is None:
                break
            if not isinstance(offset, int) or offset in seen:
                raise CatalogError("Source repeated a pagination offset")
            seen.add(offset)
        if len(summaries) != expected:
            raise CatalogError("Source workflow pagination is incomplete")
        for row in summaries:
            detail = await remote.call(
                prefix + "_show_workflow", {"workflow_id": row["id"]}
            )
            if not detail.get("ok") or not isinstance(detail.get("workflow_yaml"), str):
                raise CatalogError("Source did not return the requested workflow")
            document = strict_yaml(detail["workflow_yaml"])
            if document.get("id") != row["id"]:
                raise CatalogError("Source workflow identity changed during discovery")
            result.append(document)
    elif adapter == "bioagents":
        registry = await remote.call("list_workflow_contracts")
        for row in rows(registry, count_keys=("workflow_count",)):
            detail = await remote.call(
                "get_workflow_contract",
                {
                    "workflow": row["id"],
                    "namespace": row["namespace"],
                    "version": row["version"],
                },
            )
            document = detail.get("contract")
            if identity(document) != identity(row):
                raise CatalogError(
                    "BioAgents workflow identity changed during discovery"
                )
            result.append(document)
    elif adapter == "abducer":
        registry = await remote.call("list_workflows")
        for row in rows(registry):
            detail = await remote.call("get_workflow", {"workflow_id": row["id"]})
            document = detail.get("contract")
            if identity(document) != identity(row):
                raise CatalogError("Abducer workflow identity changed during discovery")
            result.append(document)
    elif adapter == "ruler":
        registry = await remote.call("ruler_workflow_list")
        for row in rows(registry, count_keys=("count",)):
            detail = await remote.call(
                "ruler_workflow_show",
                {
                    "workflow": row["id"],
                    "namespace": row["namespace"],
                    "version": row["version"],
                },
            )
            document = detail.get("contract")
            if identity(document) != identity(row):
                raise CatalogError("RULER workflow identity changed during discovery")
            result.append(document)
    else:
        raise CatalogError("Unsupported project adapter")
    identities = [identity(document) for document in result]
    if len(set(identities)) != len(identities):
        raise CatalogError("Native registry contains duplicate workflow identities")
    return result


async def read_assets(remote):
    """Read the additive source-owned asset interface, including every page."""
    cursor, seen, entries, paths = None, set(), [], set()
    while True:
        page = await remote.call(
            "list_agent_assets", {"cursor": cursor} if cursor else {}
        )
        if page.get("schema_version") != "agent-skills.mcp-assets/v1" or not isinstance(
            page.get("entries"), list
        ):
            raise CatalogError("Unsupported MCP Agent Skills asset manifest")
        for entry in page["entries"]:
            path = str(asset_path(entry.get("path")))
            if path in paths:
                raise CatalogError("Duplicate MCP asset path: " + path)
            if entry.get("kind") not in {"skill", "workflow", "asset"}:
                raise CatalogError("Unsupported MCP asset kind")
            paths.add(path)
            entries.append(entry)
        cursor = page.get("next_cursor")
        if cursor is None:
            break
        if not isinstance(cursor, str) or not cursor or cursor in seen:
            raise CatalogError("MCP asset manifest repeated a pagination cursor")
        seen.add(cursor)
    assets = []
    for entry in entries:
        value = await remote.call("read_agent_asset", {"path": entry["path"]})
        payload = asset_bytes(value)
        if (
            value["path"] != entry["path"]
            or entry.get("sha256") != hashlib.sha256(payload).hexdigest()
        ):
            raise CatalogError("MCP asset changed during discovery: " + entry["path"])
        assets.append(value)
    return entries, assets


async def discover(remote, adapter):
    tools = await remote.tools()
    names = {tool.name for tool in tools}
    if "list_skills" in names:
        from .skill_catalog import SCHEMA, discover_skills
        manifest = await remote.call("list_skills")
        if manifest.get("schema_version") == SCHEMA:
            if "read_agent_asset" not in names:
                raise CatalogError("Skill catalog requires read_agent_asset")
            return {**await discover_skills(remote, tools, manifest), "adapter": adapter}
    if adapter == "skills":
        raise CatalogError("This server must provide list_skills with agent-skills.mcp/v1")
    required = {"list_agent_assets", "read_agent_asset"}
    if not required <= names:
        raise CatalogError(
            "This server does not expose the complete Agent Skills asset interface. "
            "Update its read-only MCP integration to provide list_agent_assets and read_agent_asset."
        )
    native = await native_workflows(remote, adapter)
    entries, assets = await read_assets(remote)
    payloads = {asset["path"]: asset_bytes(asset) for asset in assets}
    workflows = await anyio.to_thread.run_sync(
        workflow_documents,
        [entry["path"] for entry in entries if entry["kind"] == "workflow"],
        assets,
    )
    native_by_id = {identity(document): document for document in native}
    found = {
        identity(workflow["contract"]): workflow["contract"] for workflow in workflows
    }
    if found != native_by_id:
        raise CatalogError(
            "MCP assets do not match the complete native workflow registry"
        )
    skills = [
        skill_document(entry["path"], payloads[entry["path"]])
        for entry in entries
        if entry["kind"] == "skill"
    ]
    if adapter == "bioagents":
        profile_tool = next((tool for tool in tools if tool.name == PROFILE_TOOL), None)
        if profile_tool and (
            profile_tool.annotations and profile_tool.annotations.readOnlyHint
        ):
            for workflow in workflows:
                target = profile_target(workflow["contract"])
                if target:
                    workflow["native_environment"] = await remote.call(
                        PROFILE_TOOL, {"workflow": target}
                    )
        registry = await remote.call("list_skills")
        paths = {row["skill_md_path"] for row in registry["skills"]}
        if registry.get("skill_count") != len(paths) or not paths <= {
            skill["source_path"] for skill in skills
        }:
            raise CatalogError("MCP assets omit BioAgents catalog skills")
    return {
        "schema_version": "lunar.mcp-source/v1",
        "adapter": adapter,
        "skills": skills,
        "workflows": workflows,
        "assets": assets,
        "tools": [tool.model_dump(by_alias=True, exclude_none=True) for tool in tools],
    }
