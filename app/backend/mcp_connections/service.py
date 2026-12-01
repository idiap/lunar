# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Background synchronization publishes only complete validated source snapshots."""

import asyncio
import json
import logging

import anyio
from pydantic import TypeAdapter

from modules.common import connect, json_value
from modules.ai_models import decrypt_api_key

from . import repository
from .client import sessions, MCPConnectionError
from .discovery import discover
from .models import TransportConfig, source_id
from .skill_compiler import compile_skill
from .workflow_compiler import compile_workflow

LOGGER = logging.getLogger(__name__)
SYNC_TASKS = {}


def compile_catalog(source, inventory):
    assets = {asset["path"]: asset for asset in inventory["assets"]}
    skills = [
        compile_skill(source, assets[skill["source_path"]], list(assets.values()))
        for skill in inventory["skills"]
    ]
    from .skill_catalog import compile_skill_workflow

    workflows = [
        (
            compile_skill_workflow(source, workflow)
            if workflow.get("format") == "prism-workflow/v1"
            else compile_workflow(source, workflow, inventory["tools"])
        )
        for workflow in inventory["workflows"]
    ]
    return {**inventory, "source_id": source, "skills": skills, "workflows": workflows}


def safe_diagnostic(error, credentials):
    message = (
        str(error)
        if isinstance(error, MCPConnectionError)
        else "MCP synchronization failed; check the server and its source contracts"
    )
    for key, value in credentials.items():
        if value:
            message = message.replace(value, "[redacted]")
            if key.lower() == "authorization" and value.lower().startswith("bearer "):
                message = message.replace(value[7:], "[redacted]")
    return message


async def synchronize(row):
    owner, identity, generation = row["user_id"], row["id"], row["sync_generation"]
    credentials = {}
    try:
        config = TypeAdapter(TransportConfig).validate_python(
            json_value(row["config"], {})
        )
        credentials = json.loads(decrypt_api_key(row["encrypted_credentials"]))
        async with sessions.open(identity, config, credentials) as remote:
            inventory = await discover(remote, row["adapter"])
        catalog = await anyio.to_thread.run_sync(
            compile_catalog, source_id("mcp", identity), inventory
        )
        connection = await connect()
        try:
            await repository.publish(connection, owner, identity, generation, catalog)
        finally:
            await connection.close()
    except repository.ConnectionNotFound:
        return  # Deletion won the race; a late catalog cannot resurrect it.
    except (Exception, asyncio.CancelledError) as error:
        connection = await connect()
        try:
            await repository.fail_sync(
                connection,
                owner,
                identity,
                generation,
                safe_diagnostic(error, credentials),
            )
        finally:
            await connection.close()
        if isinstance(error, asyncio.CancelledError):
            raise


async def start_sync(connection, owner, identity):
    row = await repository.begin_sync(connection, owner, identity)
    task = asyncio.create_task(synchronize(row))
    SYNC_TASKS[identity] = task

    def completed(finished):
        if SYNC_TASKS.get(identity) is finished:
            SYNC_TASKS.pop(identity, None)
        if not finished.cancelled() and finished.exception() is not None:
            # A database outage must not produce an unobserved task exception or
            # log credentials/source payloads from a remote error.
            LOGGER.error("MCP synchronization could not persist its outcome")

    task.add_done_callback(completed)
    return row


async def stop_sync(identity):
    await sessions.close(identity)
    task = SYNC_TASKS.get(identity)
    if task is not None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def shutdown():
    from .runs import shutdown as shutdown_runs

    await shutdown_runs()
    for identity in list(SYNC_TASKS):
        await stop_sync(identity)
    await sessions.shutdown()
