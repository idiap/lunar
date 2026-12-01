# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Aggregate owned sources without changing selected-version resource APIs."""

import json
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlencode

from starlette.responses import JSONResponse

from domain_packages.context import owned_context, bind_context
from domain_packages.repository import list_versions
from domain_packages.repository_routes import repository_bundle
from prism_runs.service import public_workflows
from skills.repository import list_skills
from skills.serialization import serialize_hierarchy
from modules.common import authenticated_user, connect

from .models import source_id, item_id
from .repository import (
    list_connections,
    public_connection,
    revision,
    workflow_summaries,
)


async def owned_sources(connection, owner):
    sources = []
    for row in await list_versions(connection, owner):
        sources.append(
            {
                "id": source_id("package", row["id"]),
                "kind": "package",
                "name": row["display_name"] + " v" + str(row["version"]),
                "version_id": str(row["id"]),
                "revision_id": str(row["id"]),
                "available": not bool(row["deletion_started_at"]),
                "runtime_state": row["runtime_state"],
                "error": (
                    "Package is being deleted" if row["deletion_started_at"] else None
                ),
            }
        )
    for row in await list_connections(connection, owner):
        value = public_connection(row)
        sources.append(
            {
                "id": source_id("mcp", row["id"]),
                "kind": "mcp",
                "name": row["name"],
                "connection_id": str(row["id"]),
                "revision_id": value["revision_id"],
                "available": row["sync_state"] == "ready"
                and row["revision_id"] is not None,
                "sync_state": row["sync_state"],
                "adapter": row["adapter"],
                "error": row["error"],
                "skill_count": row["skill_count"],
                "workflow_count": row["workflow_count"],
            }
        )
    return sources


def hierarchy_links(hierarchy, source, revision_id=None):
    for role in hierarchy["roles"]:
        for theme in role["themes"]:
            for cluster in theme["clusters"]:
                for skill in cluster["skills"]:
                    from urllib.parse import quote

                    params = (
                        {"package_version_id": source["version_id"]}
                        if source["kind"] == "package"
                        else {
                            "connection_id": source["connection_id"],
                            "revision_id": revision_id,
                        }
                    )
                    skill["detail_url"] = (
                        "/skills/"
                        + quote(skill["skill_id"], safe="")
                        + "?"
                        + urlencode(params)
                    )
                    skill["source_id"] = source["id"]
                    skill["source_item_id"] = item_id(source["id"], skill["skill_id"])
    return hierarchy


async def source_catalog(request):
    user = await authenticated_user(request)
    if isinstance(user, JSONResponse):
        return user
    request.state.authenticated_user = user
    connection = await connect()
    try:
        sources = await owned_sources(connection, user["id"])
        kind = request.url.path.rsplit("/", 1)[-1]
        if kind == "package-sources":
            return JSONResponse({"sources": sources})
        if kind == "workflows" and request.query_params.get("summary") == "1":
            return JSONResponse(
                {"groups": [{"source": source} for source in sources]},
                headers={"Cache-Control": "private, no-cache"},
            )
        selected_source = request.query_params.get("source_id")
        if kind == "workflows" and selected_source is not None:
            sources = [source for source in sources if source["id"] == selected_source]
            if not sources:
                return JSONResponse({"error": "Source not found"}, status_code=404)
        groups = []
        query = request.query_params.get("q", "").strip()
        for source in sources:
            group = {"source": source}
            if source["kind"] == "package":
                if not source["available"]:
                    group.update(
                        error=source["error"],
                        hierarchy={"roles": [], "total": 0},
                        workflows=[],
                    )
                    groups.append(group)
                    continue
                from uuid import UUID

                context = await owned_context(
                    connection, user["id"], UUID(source["version_id"])
                )
                with bind_context(context):
                    if kind == "skills":
                        hierarchy = serialize_hierarchy(
                            await list_skills(connection, query=query)
                        )
                        group["hierarchy"] = hierarchy_links(hierarchy, source)
                    else:
                        # Reuse the digest-verified PRISM projection used by selected
                        # package reads; each source retains its own context.
                        response = await repository_bundle(request)
                        payload = json.loads(bytes(response.body))
                        if response.status_code != 200:
                            group.update(
                                error=payload.get(
                                    "error", "Workflow catalog unavailable"
                                ),
                                workflows=[],
                            )
                        else:
                            group["workflows"] = [
                                {
                                    "id": item_id(source["id"], workflow["id"]),
                                    "name": workflow.get("label", workflow["id"]),
                                    "description": workflow.get("summary", ""),
                                    "detail_url": "/prism?"
                                    + urlencode(
                                        {
                                            "workflow": workflow["id"],
                                            "project": project["id"],
                                            "package_version_id": source["version_id"],
                                        }
                                    ),
                                }
                                for project in payload["projects"]
                                for workflow in project["workflows"]
                            ]
                            view_ids = {
                                workflow["id"]
                                for project in payload["projects"]
                                for workflow in project["workflows"]
                            }
                            for registration in await public_workflows():
                                viewer_id = registration.get("metadata", {}).get(
                                    "viewer_workflow_id", registration["id"]
                                )
                                if viewer_id in view_ids:
                                    continue
                                group["workflows"].append(
                                    {
                                        "id": item_id(source["id"], registration["id"]),
                                        "name": registration.get(
                                            "name", registration["id"]
                                        ),
                                        "description": registration.get(
                                            "metadata", {}
                                        ).get("description", ""),
                                        "detail_url": "/prism?"
                                        + urlencode(
                                            {
                                                "registered_workflow": registration[
                                                    "id"
                                                ],
                                                "package_version_id": source[
                                                    "version_id"
                                                ],
                                            }
                                        ),
                                    }
                                )
            elif source["revision_id"]:
                from uuid import UUID

                if kind == "skills":
                    snapshot = await revision(
                        connection, user["id"], UUID(source["connection_id"])
                    )
                    inventory = snapshot["inventory"]
                    rows: list[Mapping[str, Any]] = [
                        {
                            "skill_id": skill["id"],
                            "display_name": skill["name"],
                            "description": skill["description"],
                            "role": skill["frontmatter"]
                            .get("metadata", {})
                            .get("role", ""),
                            "theme": skill["frontmatter"]
                            .get("metadata", {})
                            .get("theme", ""),
                            "cluster": skill["frontmatter"]
                            .get("metadata", {})
                            .get("cluster", ""),
                            "groups": [],
                        }
                        for skill in inventory["skills"]
                        if not query
                        or query.casefold()
                        in (
                            skill["name"]
                            + " "
                            + skill["description"]
                            + " "
                            + skill["native_id"]
                        ).casefold()
                    ]
                    group["hierarchy"] = hierarchy_links(
                        serialize_hierarchy(rows), source, snapshot["id"]
                    )
                else:
                    summaries = await workflow_summaries(
                        connection,
                        user["id"],
                        UUID(source["connection_id"]),
                        UUID(source["revision_id"]),
                    )
                    group["workflows"] = [
                        {
                            "id": workflow["id"],
                            "name": workflow["name"],
                            "description": workflow["description"],
                            "conversion_status": workflow["conversion_status"],
                            "runtime_status": workflow["runtime_status"],
                            "runnable": workflow["runnable"],
                            "detail_url": "/prism?"
                            + urlencode(
                                {
                                    "connection_id": source["connection_id"],
                                    "revision_id": source["revision_id"],
                                    "workflow": workflow["id"],
                                }
                            ),
                        }
                        for workflow in summaries
                    ]
            else:
                group.update(hierarchy={"roles": [], "total": 0}, workflows=[])
            groups.append(group)
        total = sum(
            group["hierarchy"]["total"] if kind == "skills" else len(group["workflows"])
            for group in groups
        )
        return JSONResponse(
            {"groups": groups, "total": total},
            headers={"Cache-Control": "private, no-cache"},
        )
    finally:
        await connection.close()


def register_source_catalog_routes(mcp):
    for path in (
        "/api/package-sources",
        "/api/package-sources/skills",
        "/api/package-sources/workflows",
    ):
        mcp.custom_route(path, methods=["GET"])(source_catalog)
