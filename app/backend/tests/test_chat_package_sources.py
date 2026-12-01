# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Chat selections cannot retarget frozen turns or grant foreign source access."""

import asyncio
import json
from uuid import uuid4

import asyncpg
import pytest

from mcp_connections import repository
from mcp_connections.models import ConnectionCreate, source_id
from mcp_connections.chat_sources import (
    SourceUnavailable,
    validate_selection,
    save_selection,
    freeze_sources,
    record_turn,
    authorize_source,
)
from test_package_importer import user, staged
from domain_packages.importer import import_validated
from domain_packages.storage import VersionStorage


def test_saved_selections_and_frozen_turns_are_distinct_and_owner_bound(
    postgres_url, tmp_path
):
    async def scenario():
        connection = await asyncpg.connect(postgres_url)
        try:
            owner, other = await user(connection), await user(connection)
            context = await import_validated(
                connection,
                VersionStorage(tmp_path / "store"),
                user_id=owner,
                archive=staged(tmp_path, "package"),
            )
            definition = ConnectionCreate.model_validate(
                {
                    "name": "Connected",
                    "adapter": "bioagents",
                    "config": {"transport": "stdio", "command": "python"},
                }
            )
            row = await repository.create(connection, owner, definition)
            sync = await repository.begin_sync(connection, owner, row["id"])
            await repository.publish(
                connection,
                owner,
                row["id"],
                sync["sync_generation"],
                {"skills": [], "workflows": []},
            )
            imported, remote = source_id("package", context.version_id), source_id(
                "mcp", row["id"]
            )
            chat = uuid4()
            await connection.execute(
                "INSERT INTO chats(id,user_id,title,version_id) VALUES($1,$2,'Selection',$3)",
                chat,
                owner,
                context.version_id,
            )
            selections = await save_selection(
                connection, owner, chat, [imported, remote], context.version_id
            )
            assert selections == [imported, remote]
            frozen = await freeze_sources(connection, owner, selections)
            assert len(frozen) == 2 and all(source["available"] for source in frozen)
            await record_turn(connection, owner, chat, "first-turn", frozen)
            assert (
                await authorize_source(connection, owner, frozen, imported) == context
            )
            authorized = await authorize_source(connection, owner, frozen, remote)
            assert isinstance(authorized, asyncpg.Record)
            assert authorized["id"] == row["id"]
            # A later checkbox change does not rewrite the original turn snapshot.
            await save_selection(connection, owner, chat, [], context.version_id)
            assert (
                json.loads(
                    await connection.fetchval(
                        "SELECT package_sources FROM chats WHERE id=$1", chat
                    )
                )
                == []
            )
            assert (
                json.loads(
                    await connection.fetchval(
                        "SELECT sources FROM chat_source_turns WHERE chat_id=$1", chat
                    )
                )
                == frozen
            )
            with pytest.raises(SourceUnavailable, match="different package revisions"):
                await record_turn(connection, owner, chat, "first-turn", [])
            with pytest.raises(SourceUnavailable):
                await authorize_source(connection, owner, [], imported)
            with pytest.raises(SourceUnavailable):
                await authorize_source(connection, other, frozen, remote)
            with pytest.raises(SourceUnavailable):
                await validate_selection(connection, other, [imported])
            with pytest.raises(LookupError, match="Chat not found"):
                await save_selection(connection, other, chat, [], context.version_id)
            with pytest.raises(LookupError, match="Chat not found"):
                await save_selection(connection, owner, chat, [], None)
            # Updating the source invalidates new native calls in the old turn.
            sync = await repository.begin_sync(connection, owner, row["id"])
            await repository.publish(
                connection,
                owner,
                row["id"],
                sync["sync_generation"],
                {"skills": [], "workflows": [], "changed": True},
            )
            with pytest.raises(SourceUnavailable, match="changed"):
                await authorize_source(connection, owner, frozen, remote)
            assert (
                await authorize_source(connection, owner, frozen, imported) == context
            )
            await repository.delete(connection, owner, row["id"])
            with pytest.raises(SourceUnavailable):
                await authorize_source(connection, owner, frozen, remote)
        finally:
            await connection.close()

    asyncio.run(scenario())


def test_offline_selection_can_be_retained_but_not_newly_enabled_or_invoked(
    postgres_url,
):
    async def scenario():
        connection = await asyncpg.connect(postgres_url)
        try:
            owner = await user(connection)
            definition = ConnectionCreate.model_validate(
                {
                    "name": "Offline",
                    "adapter": "abducer",
                    "config": {"transport": "stdio", "command": "python"},
                }
            )
            row = await repository.create(connection, owner, definition)
            remote = source_id("mcp", row["id"])
            with pytest.raises(SourceUnavailable, match="unavailable"):
                await validate_selection(connection, owner, [remote])
            assert await validate_selection(connection, owner, [remote], [remote]) == [
                remote
            ]
            frozen = await freeze_sources(connection, owner, [remote])
            assert frozen[0]["available"] is False
            with pytest.raises(SourceUnavailable):
                await authorize_source(connection, owner, frozen, remote)
            with pytest.raises(ValueError, match="duplicate"):
                await validate_selection(connection, owner, [remote, remote], [remote])
            for invalid in (
                ["mcp:invalid"],
                ["package:" + str(uuid4())],
                ["mcp:" + str(uuid4()).upper()],
            ):
                with pytest.raises((ValueError, SourceUnavailable)):
                    await validate_selection(connection, owner, invalid)
        finally:
            await connection.close()

    asyncio.run(scenario())
