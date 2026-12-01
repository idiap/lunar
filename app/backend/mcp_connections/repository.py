# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Owner-scoped connection state and atomic, content-addressed revisions."""

import hashlib
import json
from uuid import uuid4

from modules.ai_models import encrypt_api_key, decrypt_api_key
from modules.common import json_value, record_json


class ConnectionNotFound(LookupError):
    pass


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def public_connection(row):
    value = record_json(row)
    value.pop("user_id", None)
    encrypted = value.pop("encrypted_credentials", None)
    value["has_credentials"] = bool(encrypted and decrypt_api_key(encrypted) != "{}")
    value["config"] = json_value(value["config"], {})
    return value


async def create(connection, owner, definition):
    return await connection.fetchrow(
        """INSERT INTO mcp_connections(id,user_id,name,adapter,config,encrypted_credentials)
        VALUES($1,$2,$3,$4,$5::jsonb,$6) RETURNING *""",
        uuid4(),
        owner,
        definition.name,
        definition.adapter,
        canonical_json(definition.config.model_dump()),
        encrypt_api_key(canonical_json(definition.credentials)),
    )


async def list_connections(connection, owner):
    return await connection.fetch(
        """SELECT c.*,
        jsonb_array_length(COALESCE(r.inventory->'skills','[]'::jsonb)) AS skill_count,
        jsonb_array_length(COALESCE(r.inventory->'workflows','[]'::jsonb)) AS workflow_count
        FROM mcp_connections c LEFT JOIN mcp_source_revisions r
        ON r.id=c.revision_id AND r.connection_id=c.id AND r.user_id=c.user_id
        WHERE c.user_id=$1 ORDER BY lower(c.name),c.id""",
        owner,
    )


async def get(connection, owner, identity, *, lock=False):
    row = await connection.fetchrow(
        "SELECT * FROM mcp_connections WHERE user_id=$1 AND id=$2"
        + (" FOR UPDATE" if lock else ""),
        owner,
        identity,
    )
    if row is None:
        raise ConnectionNotFound("MCP connection not found")
    return row


async def begin_sync(connection, owner, identity):
    row = await connection.fetchrow(
        """UPDATE mcp_connections SET sync_generation=sync_generation+1,
        sync_state='syncing',error=NULL,updated_at=NOW()
        WHERE user_id=$1 AND id=$2 AND sync_state<>'syncing' RETURNING *""",
        owner,
        identity,
    )
    if row is None:
        await get(connection, owner, identity)
        raise ValueError("This connection is already synchronizing")
    return row


async def publish(connection, owner, identity, generation, inventory):
    """No partial catalogs or late writes after deletion/newer sync."""
    payload = canonical_json(inventory)
    digest = hashlib.sha256(payload.encode()).hexdigest()
    async with connection.transaction():
        row = await get(connection, owner, identity, lock=True)
        if row["sync_generation"] != generation or row["sync_state"] != "syncing":
            raise ValueError("MCP synchronization was superseded")
        revision = await connection.fetchval(
            """INSERT INTO mcp_source_revisions(id,connection_id,user_id,digest,inventory)
            VALUES($1,$2,$3,$4,$5::jsonb) ON CONFLICT(connection_id,digest)
            DO NOTHING RETURNING id""",
            uuid4(),
            identity,
            owner,
            digest,
            payload,
        )
        if revision is None:
            revision = await connection.fetchval(
                "SELECT id FROM mcp_source_revisions WHERE connection_id=$1 AND user_id=$2 AND digest=$3",
                identity,
                owner,
                digest,
            )
        await connection.execute(
            """UPDATE mcp_connections SET revision_id=$3,sync_state='ready',error=NULL,
            updated_at=NOW(),synced_at=NOW() WHERE id=$1 AND user_id=$2""",
            identity,
            owner,
            revision,
        )
    return revision


async def fail_sync(connection, owner, identity, generation, message):
    await connection.execute(
        """UPDATE mcp_connections SET sync_state='failed',error=$4,updated_at=NOW()
        WHERE user_id=$1 AND id=$2 AND sync_generation=$3 AND sync_state='syncing'""",
        owner,
        identity,
        generation,
        message,
    )


async def revision(connection, owner, identity, revision_id=None):
    row = await get(connection, owner, identity)
    result = await connection.fetchrow(
        """SELECT * FROM mcp_source_revisions
        WHERE user_id=$1 AND connection_id=$2 AND id=$3""",
        owner,
        identity,
        revision_id or row["revision_id"],
    )
    if result is None:
        raise ConnectionNotFound("MCP catalog revision not found")
    return {
        **record_json(result),
        "connection_name": row["name"],
        "inventory": json_value(result["inventory"], {}),
    }


async def workflow_summaries(connection, owner, identity, revision_id):
    """Project list fields in PostgreSQL; leave source, graphs and assets in storage."""
    rows = await connection.fetch(
        """SELECT workflow->>'id' AS id, workflow->>'name' AS name,
        workflow->>'description' AS description,
        workflow->>'conversion_status' AS conversion_status,
        workflow->>'runtime_status' AS runtime_status,
        (workflow->>'runnable')::boolean AS runnable
        FROM mcp_source_revisions r
        CROSS JOIN LATERAL jsonb_array_elements(r.inventory->'workflows')
            WITH ORDINALITY AS items(workflow, position)
        WHERE r.user_id=$1 AND r.connection_id=$2 AND r.id=$3
        ORDER BY position""",
        owner,
        identity,
        revision_id,
    )
    return [dict(row) for row in rows]


async def delete(connection, owner, identity):
    async with connection.transaction():
        await get(connection, owner, identity, lock=True)
        # Historical turn snapshots remain evidence; only active selections change.
        await connection.execute(
            """UPDATE chats SET package_sources=package_sources - $2
            WHERE user_id=$1 AND package_sources ? $2""",
            owner,
            "mcp:" + str(identity),
        )
        await connection.execute(
            "DELETE FROM mcp_connections WHERE user_id=$1 AND id=$2",
            owner,
            identity,
        )


async def recover(connection):
    await connection.execute("""UPDATE mcp_connections SET sync_state='failed',
        error='Synchronization interrupted; refresh this connection',updated_at=NOW()
        WHERE sync_state IN ('pending','syncing')""")
