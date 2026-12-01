# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Real PostgreSQL ownership, publication, deletion, and migration behavior."""

import asyncio
import json
from uuid import uuid4

import asyncpg
import pytest

from mcp_connections.models import ConnectionCreate
from mcp_connections import repository as repo
from test_package_importer import user, staged
from domain_packages.importer import import_validated
from domain_packages.storage import VersionStorage


def definition():
    return ConnectionCreate.model_validate(
        {
            "name": "Research",
            "adapter": "bioagents",
            "config": {
                "transport": "stdio",
                "command": "python",
                "args": ["server.py"],
            },
            "credentials": {"TOKEN": "test-secret-do-not-display"},
        }
    )


def test_owned_revisions_are_atomic_deduplicated_and_deleted(postgres_url):
    async def scenario():
        connection = await asyncpg.connect(postgres_url)
        try:
            owner, foreign = await user(connection), await user(connection)
            row = await repo.create(connection, owner, definition())
            identity = row["id"]
            assert "test-secret" not in json.dumps(repo.public_connection(row))
            assert repo.public_connection(row)["has_credentials"] is True
            assert "test-secret" not in row["encrypted_credentials"]
            assert not await repo.list_connections(connection, foreign)
            for action in (repo.get, repo.begin_sync, repo.revision, repo.delete):
                with pytest.raises(repo.ConnectionNotFound):
                    await action(connection, foreign, identity)
            syncing = await repo.begin_sync(connection, owner, identity)
            with pytest.raises(ValueError, match="already synchronizing"):
                await repo.begin_sync(connection, owner, identity)
            inventory = {"skills": [{"id": "one"}], "workflows": []}
            first = await repo.publish(
                connection, owner, identity, syncing["sync_generation"], inventory
            )
            syncing = await repo.begin_sync(connection, owner, identity)
            second = await repo.publish(
                connection, owner, identity, syncing["sync_generation"], inventory
            )
            assert first == second
            assert (
                await connection.fetchval("SELECT count(*) FROM mcp_source_revisions")
                == 1
            )
            syncing = await repo.begin_sync(connection, owner, identity)
            await repo.fail_sync(
                connection,
                owner,
                identity,
                syncing["sync_generation"],
                "Missing schema",
            )
            assert (await repo.get(connection, owner, identity))[
                "sync_state"
            ] == "failed"
            assert (await repo.revision(connection, owner, identity))[
                "inventory"
            ] == inventory
            with pytest.raises(ValueError, match="superseded"):
                await repo.publish(
                    connection, owner, identity, syncing["sync_generation"], {}
                )

            chat = uuid4()
            source = "mcp:" + str(identity)
            await connection.execute(
                "INSERT INTO chats(id,user_id,title,package_sources) VALUES($1,$2,'test',$3::jsonb)",
                chat,
                owner,
                json.dumps([source, "package:other"]),
            )
            await connection.execute(
                "INSERT INTO chat_source_turns(id,chat_id,user_id,run_id,sources) VALUES($1,$2,$3,'turn',$4::jsonb)",
                uuid4(),
                chat,
                owner,
                json.dumps([{"source_id": source, "revision_id": str(first)}]),
            )
            other = await repo.create(connection, owner, definition())
            await repo.delete(connection, owner, identity)
            assert (
                await connection.fetchval("SELECT count(*) FROM mcp_source_revisions")
                == 0
            )
            assert json.loads(
                await connection.fetchval(
                    "SELECT package_sources FROM chats WHERE id=$1", chat
                )
            ) == ["package:other"]
            assert json.loads(
                await connection.fetchval(
                    "SELECT sources FROM chat_source_turns WHERE chat_id=$1", chat
                )
            )[0]["revision_id"] == str(first)
            assert (await repo.get(connection, owner, other["id"]))[
                "name"
            ] == "Research"
            with pytest.raises(repo.ConnectionNotFound):
                await repo.publish(
                    connection, owner, identity, syncing["sync_generation"], inventory
                )
        finally:
            await connection.close()

    asyncio.run(scenario())


def test_migration_backfills_existing_chats_and_recovery_keeps_catalog(
    postgres_url, tmp_path
):
    async def setup():
        connection = await asyncpg.connect(postgres_url)
        try:
            owner = await user(connection)
            context = await import_validated(
                connection,
                VersionStorage(tmp_path / "store"),
                user_id=owner,
                archive=staged(tmp_path, "existing"),
            )
            chats = [uuid4(), uuid4()]
            for chat, version in zip(chats, [context.version_id, None]):
                await connection.execute(
                    "INSERT INTO chats(id,user_id,title,version_id) VALUES($1,$2,'existing',$3)",
                    chat,
                    owner,
                    version,
                )
            return chats, context.version_id, owner
        finally:
            await connection.close()

    from alembic import command
    from alembic.config import Config
    from pathlib import Path

    backend = Path(__file__).resolve().parents[1]
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "migrations"))
    command.downgrade(config, "0015_package_deletion")
    chats, version, owner = asyncio.run(setup())
    command.upgrade(config, "head")

    async def check():
        connection = await asyncpg.connect(postgres_url)
        try:
            assert json.loads(
                await connection.fetchval(
                    "SELECT package_sources FROM chats WHERE id=$1", chats[0]
                )
            ) == ["package:" + str(version)]
            assert (
                json.loads(
                    await connection.fetchval(
                        "SELECT package_sources FROM chats WHERE id=$1", chats[1]
                    )
                )
                == []
            )
            row = await repo.create(connection, owner, definition())
            syncing = await repo.begin_sync(connection, owner, row["id"])
            revision = await repo.publish(
                connection, owner, row["id"], syncing["sync_generation"], {"skills": []}
            )
            await repo.begin_sync(connection, owner, row["id"])
            await repo.recover(connection)
            recovered = await repo.get(connection, owner, row["id"])
            assert recovered["sync_state"] == "failed"
            assert recovered["revision_id"] == revision
        finally:
            await connection.close()

    asyncio.run(check())
