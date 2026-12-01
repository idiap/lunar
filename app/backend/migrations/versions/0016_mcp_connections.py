# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Owned MCP definitions, immutable catalogs, and saved chat availability."""

from alembic import op

revision = "0016_mcp_connections"
down_revision = "0015_package_deletion"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE TABLE mcp_connections (
        id UUID PRIMARY KEY,
        user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        adapter TEXT NOT NULL CHECK(adapter IN ('mathformer','bioagents','abducer','ruler')),
        config JSONB NOT NULL,
        encrypted_credentials TEXT NOT NULL,
        sync_state TEXT NOT NULL DEFAULT 'pending'
            CHECK(sync_state IN ('pending','syncing','ready','failed')),
        sync_generation BIGINT NOT NULL DEFAULT 0,
        error TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        synced_at TIMESTAMPTZ,
        UNIQUE(id,user_id)
    );
    CREATE INDEX ix_mcp_connections_owner ON mcp_connections(user_id);
    CREATE TABLE mcp_source_revisions (
        id UUID PRIMARY KEY,
        connection_id UUID NOT NULL,
        user_id UUID NOT NULL,
        digest TEXT NOT NULL CHECK(digest ~ '^[0-9a-f]{64}$'),
        inventory JSONB NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        UNIQUE(connection_id,digest),
        UNIQUE(id,connection_id,user_id),
        FOREIGN KEY(connection_id,user_id) REFERENCES mcp_connections(id,user_id) ON DELETE CASCADE
    );
    ALTER TABLE mcp_connections ADD COLUMN revision_id UUID;
    ALTER TABLE mcp_connections ADD CONSTRAINT fk_mcp_active_revision
        FOREIGN KEY(revision_id,id,user_id)
        REFERENCES mcp_source_revisions(id,connection_id,user_id)
        DEFERRABLE INITIALLY DEFERRED;
    ALTER TABLE chats ADD COLUMN package_sources JSONB NOT NULL DEFAULT '[]'::jsonb
        CHECK(jsonb_typeof(package_sources)='array');
    ALTER TABLE chats ADD CONSTRAINT uq_chats_mcp_owner UNIQUE(id,user_id);
    UPDATE chats SET package_sources=jsonb_build_array('package:' || version_id::text)
        WHERE version_id IS NOT NULL;
    CREATE TABLE chat_source_turns (
        id UUID PRIMARY KEY,
        chat_id UUID NOT NULL,
        user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        run_id TEXT NOT NULL,
        sources JSONB NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        UNIQUE(chat_id,run_id),
        FOREIGN KEY(chat_id,user_id) REFERENCES chats(id,user_id) ON DELETE CASCADE
    );
    """)


def downgrade():
    op.execute("""
    DROP TABLE chat_source_turns;
    ALTER TABLE chats DROP CONSTRAINT uq_chats_mcp_owner;
    ALTER TABLE chats DROP COLUMN package_sources;
    ALTER TABLE mcp_connections DROP CONSTRAINT fk_mcp_active_revision;
    DROP TABLE mcp_source_revisions;
    DROP TABLE mcp_connections;
    """)
