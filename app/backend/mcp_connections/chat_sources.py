# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Persist chat availability and freeze owner-validated source revisions per turn."""

from uuid import UUID, uuid4

from domain_packages.context import owned_context, VersionNotFound
from modules.common import json_value

from .catalog_routes import owned_sources
from . import repository
from .repository import canonical_json


class SourceUnavailable(PermissionError):
    pass


def parse_source(value):
    if not isinstance(value, str):
        raise ValueError("Package source identity must be text")
    kind, separator, identity = value.partition(":")
    if not separator or kind not in {"package", "mcp"}:
        raise ValueError("Invalid package source identity")
    try:
        parsed = UUID(identity)
    except ValueError:
        raise ValueError("Invalid package source identity") from None
    if str(parsed) != identity:
        raise ValueError("Package source identity must be canonical")
    return kind, parsed


async def validate_selection(connection, owner, selected, previous=()):
    if not isinstance(selected, list) or any(
        not isinstance(item, str) for item in selected
    ):
        raise ValueError("Package selections must be a list of source identities")
    if len(set(selected)) != len(selected):
        raise ValueError("Package selections contain duplicate identities")
    for source in selected:
        parse_source(source)
    available = {
        source["id"]: source for source in await owned_sources(connection, owner)
    }
    for source in selected:
        if source not in available:
            raise SourceUnavailable("Selected package source not found")
        if not available[source]["available"] and source not in previous:
            raise SourceUnavailable(
                "This package source is unavailable; refresh it before enabling it"
            )
    return list(selected)


async def save_selection(connection, owner, chat_id, selected, base_version):
    async with connection.transaction():
        row = await connection.fetchrow(
            """SELECT package_sources FROM chats WHERE id=$1 AND user_id=$2
            AND version_id IS NOT DISTINCT FROM $3 FOR UPDATE""",
            chat_id,
            owner,
            base_version,
        )
        if row is None:
            raise LookupError("Chat not found")
        previous = json_value(row["package_sources"], [])
        value = await validate_selection(connection, owner, selected, previous)
        await connection.execute(
            "UPDATE chats SET package_sources=$3::jsonb,updated_at=NOW() WHERE id=$1 AND user_id=$2",
            chat_id,
            owner,
            canonical_json(value),
        )
        return value


async def freeze_sources(connection, owner, selected):
    sources = {
        source["id"]: source for source in await owned_sources(connection, owner)
    }
    await validate_selection(connection, owner, selected, selected)
    snapshots = []
    for identity in selected:
        source = sources[identity]
        kind, native = parse_source(identity)
        if kind == "package":
            digest = await connection.fetchval(
                "SELECT archive_digest FROM package_versions WHERE user_id=$1 AND id=$2 AND status='ready' AND deletion_started_at IS NULL",
                owner,
                native,
            )
        elif source["revision_id"]:
            record = await repository.revision(
                connection, owner, native, UUID(source["revision_id"])
            )
            digest = record["digest"]
        else:
            digest = None
        snapshots.append(
            {
                "source_id": identity,
                "kind": kind,
                "name": source["name"],
                "revision_id": source["revision_id"],
                "digest": digest,
                "available": source["available"] and digest is not None,
            }
        )
    return snapshots


async def record_turn(connection, owner, chat_id, run_id, sources):
    payload = canonical_json(sources)
    inserted = await connection.fetchval(
        """INSERT INTO chat_source_turns(id,chat_id,user_id,run_id,sources)
        VALUES($1,$2,$3,$4,$5::jsonb) ON CONFLICT(chat_id,run_id) DO NOTHING RETURNING id""",
        uuid4(),
        chat_id,
        owner,
        run_id,
        payload,
    )
    if inserted is None:
        original = await connection.fetchval(
            "SELECT sources FROM chat_source_turns WHERE chat_id=$1 AND user_id=$2 AND run_id=$3",
            chat_id,
            owner,
            run_id,
        )
        if original is None or canonical_json(json_value(original, [])) != payload:
            raise SourceUnavailable(
                "This chat turn is already bound to different package revisions"
            )


async def authorize_source(connection, owner, snapshots, requested):
    frozen = next(
        (source for source in snapshots if source["source_id"] == requested), None
    )
    if frozen is None or not frozen["available"]:
        raise SourceUnavailable(
            "Package source is not enabled and available for this chat turn"
        )
    kind, identity = parse_source(requested)
    if kind == "package":
        try:
            context = await owned_context(connection, owner, identity)
        except VersionNotFound:
            raise SourceUnavailable("Package source is no longer available") from None
        digest = await connection.fetchval(
            "SELECT archive_digest FROM package_versions WHERE id=$1 AND user_id=$2",
            identity,
            owner,
        )
        if (
            digest != frozen["digest"]
            or str(context.version_id) != frozen["revision_id"]
        ):
            raise SourceUnavailable("Package source revision changed during this turn")
        return context
    try:
        row = await repository.get(connection, owner, identity)
    except repository.ConnectionNotFound:
        raise SourceUnavailable("MCP connection is no longer available") from None
    if row["sync_state"] != "ready" or str(row["revision_id"]) != frozen["revision_id"]:
        raise SourceUnavailable(
            "MCP catalog changed or became unavailable during this turn"
        )
    revision = await repository.revision(
        connection, owner, identity, row["revision_id"]
    )
    if revision["digest"] != frozen["digest"]:
        raise SourceUnavailable("MCP source digest changed during this turn")
    return row
