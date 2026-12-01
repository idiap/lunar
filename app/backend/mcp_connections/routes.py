# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Authenticated connection lifecycle APIs independent of package selection."""

from uuid import UUID
from urllib.parse import quote
from pathlib import PurePosixPath

from pydantic import ValidationError
from starlette.responses import JSONResponse, Response

from modules.common import authenticated_user, connect

from .models import ConnectionCreate, StrictModel
from . import repository, service
from .contracts import asset_bytes


class WorkflowInvocation(StrictModel):
    workflow_id: str
    revision_id: UUID
    inputs: dict
    background: bool = False


async def execution_runs(request):
    from .chat_sources import freeze_sources, SourceUnavailable
    from .execution import ExecutionRejected
    from .runs import invoke, start, cancel, get_run, list_runs

    owner = await authenticated_user(request)
    if isinstance(owner, JSONResponse):
        return owner
    connection = await connect()
    try:
        identity = UUID(request.path_params["connection_id"])
        if request.path_params.get("run_id"):
            value = await get_run(
                connection, owner["id"], UUID(request.path_params["run_id"])
            )
            if value["connection_id"] != str(identity):
                raise LookupError("MCP workflow run not found")
            if request.method == "POST":
                value = await cancel(connection, owner["id"], UUID(value["id"]))
            return JSONResponse(value)
        if request.method == "GET":
            return JSONResponse(
                {"runs": await list_runs(connection, owner["id"], identity)}
            )
        arguments = WorkflowInvocation.model_validate(await request.json())
        source = "mcp:" + str(identity)
        snapshots = await freeze_sources(connection, owner["id"], [source])
        if snapshots[0]["revision_id"] != str(arguments.revision_id):
            raise SourceUnavailable(
                "The selected MCP revision changed; reopen the workflow"
            )
        execute = start if arguments.background else invoke
        value = await execute(
            owner["id"], snapshots, source, arguments.workflow_id, arguments.inputs
        )
        return JSONResponse(value, status_code=202 if arguments.background else 201)
    except (SourceUnavailable, ExecutionRejected) as error:
        return JSONResponse({"error": str(error)}, status_code=409)
    except LookupError:
        return JSONResponse(
            {"error": "MCP workflow run or connection not found"}, status_code=404
        )
    except (ValueError, ValidationError):
        return JSONResponse(
            {"error": "Invalid workflow invocation request"}, status_code=422
        )
    finally:
        await connection.close()


async def connections(request):
    owner = await authenticated_user(request)
    if isinstance(owner, JSONResponse):
        return owner
    definition = None
    if request.method == "POST":
        try:
            definition = ConnectionCreate.model_validate(await request.json())
        except ValidationError as error:
            return JSONResponse(
                {
                    "error": "Invalid MCP connection",
                    "details": error.errors(
                        include_input=False, include_url=False, include_context=False
                    ),
                },
                status_code=422,
            )
        except ValueError:
            return JSONResponse({"error": "Invalid JSON request"}, status_code=422)
    connection = await connect()
    try:
        if definition is None:
            rows = await repository.list_connections(connection, owner["id"])
            return JSONResponse(
                {"connections": [repository.public_connection(row) for row in rows]}
            )
        row = await repository.create(connection, owner["id"], definition)
        syncing = await service.start_sync(connection, owner["id"], row["id"])
        return JSONResponse(repository.public_connection(syncing), status_code=202)
    finally:
        await connection.close()


async def connection_action(request):
    owner = await authenticated_user(request)
    if isinstance(owner, JSONResponse):
        return owner
    try:
        identity = UUID(request.path_params["connection_id"])
        requested_revision = (
            UUID(request.query_params["revision_id"])
            if "revision_id" in request.query_params
            else None
        )
    except ValueError:
        return JSONResponse(
            {"error": "Invalid connection or revision identity"}, status_code=400
        )
    connection = await connect()
    try:
        if request.method == "DELETE":
            await repository.delete(connection, owner["id"], identity)
            await service.stop_sync(identity)
            return JSONResponse({"deleted": True})
        if request.method == "POST":
            row = await service.start_sync(connection, owner["id"], identity)
            return JSONResponse(repository.public_connection(row), status_code=202)
        if request.url.path.endswith(("/catalog", "/asset", "/input-schema")):
            snapshot = await repository.revision(
                connection, owner["id"], identity, requested_revision
            )
            if request.url.path.endswith("/input-schema"):
                import anyio
                from .input_schema import input_schema

                workflow = next(
                    (
                        item
                        for item in snapshot["inventory"]["workflows"]
                        if item["id"] == request.query_params.get("workflow_id")
                    ),
                    None,
                )
                if workflow is None:
                    return JSONResponse(
                        {"error": "MCP workflow not found"}, status_code=404
                    )
                schema = await anyio.to_thread.run_sync(
                    input_schema, workflow, snapshot["inventory"]["assets"]
                )
                return JSONResponse(
                    {
                        "revision_id": snapshot["id"],
                        "workflow_id": workflow["id"],
                        "input_schema": schema,
                    }
                )
            if request.url.path.endswith("/asset"):
                path = request.query_params.get("path")
                asset = next(
                    (
                        value
                        for value in snapshot["inventory"]["assets"]
                        if value["path"] == path
                    ),
                    None,
                )
                if asset is None:
                    return JSONResponse(
                        {"error": "MCP source asset not found"}, status_code=404
                    )
                filename = quote(PurePosixPath(asset["path"]).name, safe="")
                return Response(
                    asset_bytes(asset),
                    media_type="application/octet-stream",
                    headers={
                        "Content-Disposition": "attachment; filename*=UTF-8''"
                        + filename,
                        "X-Content-Type-Options": "nosniff",
                        "Cache-Control": "private, no-cache",
                    },
                )
            return JSONResponse(snapshot)
        return JSONResponse(
            repository.public_connection(
                await repository.get(connection, owner["id"], identity)
            )
        )
    except repository.ConnectionNotFound:
        return JSONResponse(
            {"error": "MCP connection or catalog not found"}, status_code=404
        )
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=409)
    finally:
        await connection.close()


def register_connection_routes(mcp):
    mcp.custom_route("/api/mcp-connections", methods=["GET", "POST"])(connections)
    mcp.custom_route("/api/mcp-connections/{connection_id}", methods=["GET", "DELETE"])(
        connection_action
    )
    mcp.custom_route("/api/mcp-connections/{connection_id}/refresh", methods=["POST"])(
        connection_action
    )
    mcp.custom_route("/api/mcp-connections/{connection_id}/catalog", methods=["GET"])(
        connection_action
    )
    mcp.custom_route("/api/mcp-connections/{connection_id}/asset", methods=["GET"])(
        connection_action
    )
    mcp.custom_route(
        "/api/mcp-connections/{connection_id}/input-schema", methods=["GET"]
    )(connection_action)
    mcp.custom_route(
        "/api/mcp-connections/{connection_id}/runs", methods=["GET", "POST"]
    )(execution_runs)
    mcp.custom_route(
        "/api/mcp-connections/{connection_id}/runs/{run_id}", methods=["GET"]
    )(execution_runs)
    mcp.custom_route(
        "/api/mcp-connections/{connection_id}/runs/{run_id}/cancel", methods=["POST"]
    )(execution_runs)
