# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Owned run lifecycle for converted MCP workflows and their runtime evidence."""

import asyncio
import json
from urllib.parse import urlencode
from uuid import UUID, uuid4

import anyio
from pydantic import TypeAdapter

from modules.ai_models import decrypt_api_key
from modules.common import connect, json_value, record_json

from . import repository
from .chat_sources import authorize_source, parse_source, SourceUnavailable
from .client import sessions, MCPConnectionError, MCPSessionCancelled
from .execution import execute, ExecutionRejected, digest
from .models import TransportConfig

RUN_TASKS = {}
RUN_SCOPES = {}


def public_run(row):
    value = record_json(row)
    value.pop("user_id", None)
    value["result"] = json_value(value["result"], None)
    value["detail_url"] = "/prism?" + urlencode(
        {"connection_id": value["connection_id"], "run_id": value["id"]}
    )
    task = RUN_TASKS.get(UUID(value["id"]))
    value["can_cancel"] = (
        value["state"] == "running" and task is not None and not task.done()
    )
    return value


async def get_run(connection, owner, run_id):
    row = await connection.fetchrow(
        "SELECT * FROM mcp_execution_runs WHERE user_id=$1 AND id=$2", owner, run_id
    )
    if row is None:
        raise LookupError("MCP workflow run not found")
    return public_run(row)


async def list_runs(connection, owner, identity):
    # History remains owner-readable after a live connection is deleted.
    rows = await connection.fetch(
        "SELECT * FROM mcp_execution_runs WHERE user_id=$1 AND connection_id=$2 ORDER BY created_at DESC,id DESC",
        owner,
        identity,
    )
    return [public_run(row) for row in rows]


async def recover(connection):
    await connection.execute("""UPDATE mcp_execution_runs SET state='failed',
        error='Execution interrupted by application restart; no native retry was attempted',
        finished_at=NOW() WHERE state='running'""")


async def start(owner, snapshots, source_id, workflow_id, inputs):
    """Return the durable owned run after validation and before native completion."""
    run_id = uuid4()
    started = asyncio.get_running_loop().create_future()

    async def execute_run():
        with anyio.CancelScope() as scope:
            RUN_SCOPES[run_id] = scope
            try:
                return await invoke(
                    owner,
                    snapshots,
                    source_id,
                    workflow_id,
                    inputs,
                    run_id=run_id,
                    started=started,
                    cancel_scope=scope,
                )
            except BaseException as error:
                if not started.done():
                    started.set_exception(error)
                raise
            finally:
                RUN_SCOPES.pop(run_id, None)

    task = asyncio.create_task(execute_run(), name="mcp-run-" + str(run_id))
    RUN_TASKS[run_id] = task

    def finished(completed):
        RUN_TASKS.pop(run_id, None)
        if not started.done():
            started.set_exception(
                MCPSessionCancelled("MCP workflow execution ended before acceptance")
            )
        if started.done() and not started.cancelled():
            started.exception()
        if not completed.cancelled():
            completed.exception()  # Exceptions reach the start response or durable run.

    task.add_done_callback(finished)
    try:
        return await asyncio.shield(started)
    except BaseException:
        # Cancellation before acceptance must not strand a native task. Once a
        # durable ID was accepted, the job survives a disconnected browser.
        if not started.done():
            stop_task(run_id, task)
            await asyncio.shield(asyncio.gather(task, return_exceptions=True))
            if started.done() and not started.cancelled():
                started.exception()
        raise


async def cancel(connection, owner, run_id):
    value = await get_run(connection, owner, run_id)
    if value["state"] != "running":
        return value
    task = RUN_TASKS.get(run_id)
    if task is None:
        raise ExecutionRejected("Run cancellation is unavailable; refresh its status")
    stop_task(run_id, task)
    await asyncio.shield(asyncio.gather(task, return_exceptions=True))
    return await get_run(connection, owner, run_id)


async def shutdown():
    tasks = list(RUN_TASKS.values())
    for identity, task in list(RUN_TASKS.items()):
        stop_task(identity, task)
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


def stop_task(identity, task):
    scope = RUN_SCOPES.get(identity)
    if scope is not None:
        # Cooperative cancellation also reaches from-thread native calls, while
        # shielding the PRISM worker until it has unwound and released resources.
        scope.cancel()
    elif not task.cancelling():
        task.cancel()  # The job has not entered its run scope yet.


async def invoke(
    owner,
    snapshots,
    source_id,
    workflow_id,
    inputs,
    *,
    run_id=None,
    started=None,
    cancel_scope=None,
):
    """Only trusted turn/API snapshots supply source identity, never model pins."""
    frozen = next(
        (source for source in snapshots if source["source_id"] == source_id), None
    )
    if frozen is None or frozen["kind"] != "mcp":
        raise SourceUnavailable("This MCP source is not enabled for invocation")
    connection = await connect()
    run_id = run_id or uuid4()
    created = False
    try:
        await authorize_source(connection, owner, snapshots, source_id)
        kind, identity = parse_source(source_id)
        if kind != "mcp":
            raise SourceUnavailable("This source is not an MCP connection")
        row = await repository.get(connection, owner, identity)
        revision = await repository.revision(
            connection, owner, row["id"], UUID(frozen["revision_id"])
        )
        inventory = revision["inventory"]
        workflow = next(
            (item for item in inventory["workflows"] if item["id"] == workflow_id), None
        )
        if workflow is None or not workflow.get("runnable"):
            raise ExecutionRejected(
                "This workflow has no qualified executable MCP binding"
            )
        # Mark cleanup responsibility before the insert await: cancellation can
        # arrive after PostgreSQL commits but before the driver returns.
        created = True
        inserted = await connection.fetchrow(
            """INSERT INTO mcp_execution_runs(id,user_id,connection_id,revision_id,
            source_digest,workflow_id,input_digest,state) VALUES($1,$2,$3,$4,$5,$6,$7,'running') RETURNING *""",
            run_id,
            owner,
            row["id"],
            UUID(revision["id"]),
            revision["digest"],
            workflow_id,
            digest(inputs),
        )
        if started is not None and not started.done():
            started.set_result(public_run(inserted))
        config = TypeAdapter(TransportConfig).validate_python(
            json_value(row["config"], {})
        )
        credentials = json.loads(decrypt_api_key(row["encrypted_credentials"]))

        async def authorize():
            try:
                await authorize_source(connection, owner, snapshots, source_id)
            except SourceUnavailable as error:
                raise ExecutionRejected(str(error)) from None

        # The same connection key allows deletion/shutdown to cancel every native
        # session. Its creating task owns the MCP SDK's cancellation scopes.
        binding = workflow.get("runtime_binding", {})
        session_options = {}
        # Scientific planning can also wait on model generation. Both research
        # requests use the longer budget; connection setup keeps its short limit.
        if binding.get("schema") == "lunar.bioagents-research/v1":
            session_options["request_timeout_seconds"] = (
                config.execution_timeout_seconds
            )
        async with sessions.open(
            row["id"], config, credentials, **session_options
        ) as remote:
            result = await execute(
                workflow, inventory["assets"], inputs, remote, authorize
            )
        if cancel_scope is not None and cancel_scope.cancel_called:
            raise MCPSessionCancelled("MCP workflow execution was cancelled")
        result.update(
            source_id=source_id,
            revision_id=revision["id"],
            source_digest=revision["digest"],
        )
        await connection.execute(
            """UPDATE mcp_execution_runs SET state=$3,result=$4::jsonb,finished_at=NOW()
            WHERE id=$1 AND user_id=$2 AND state='running'""",
            run_id,
            owner,
            {
                "accepted": "completed",
                "blocked": "blocked",
                "cancelled": "cancelled",
            }.get(result["status"], "failed"),
            repository.canonical_json(result),
        )
        return await get_run(connection, owner, run_id)
    except BaseException as error:
        if created:
            cancelled = isinstance(
                error, (asyncio.CancelledError, MCPSessionCancelled)
            ) or (cancel_scope is not None and cancel_scope.cancel_called)
            message = (
                str(error)
                if isinstance(error, MCPConnectionError)
                else (
                    "MCP workflow execution was cancelled"
                    if cancelled
                    else "MCP workflow execution failed or exceeded its timeout"
                )
            )
            # Exception strings and tracebacks from native libraries never enter
            # durable records. Controlled schema/source errors contain no values.
            with anyio.CancelScope(shield=True):
                await connection.execute(
                    """UPDATE mcp_execution_runs SET state=$3,error=$4,finished_at=NOW()
                    WHERE id=$1 AND user_id=$2 AND state='running'""",
                    run_id,
                    owner,
                    "cancelled" if cancelled else "failed",
                    message,
                )
            if isinstance(error, (MCPConnectionError, TimeoutError)):
                return await get_run(connection, owner, run_id)
        raise
    finally:
        with anyio.CancelScope(shield=True):
            await connection.close()
