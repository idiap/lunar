# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Keep source-bound MCP PRISM run evidence after connection deletion."""

from alembic import op

revision = "0017_mcp_execution_runs"
down_revision = "0016_mcp_connections"
branch_labels = None
depends_on = None


def upgrade():
    # Connection and revision identities are historical evidence, deliberately
    # independent of the removable live connection and its credential records.
    op.execute("""
    CREATE TABLE mcp_execution_runs (
        id UUID PRIMARY KEY,
        user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        connection_id UUID NOT NULL,
        revision_id UUID NOT NULL,
        source_digest TEXT NOT NULL,
        workflow_id TEXT NOT NULL,
        input_digest TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('running','completed','failed','cancelled')),
        result JSONB,
        error TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        finished_at TIMESTAMPTZ
    );
    CREATE INDEX ix_mcp_runs_owner ON mcp_execution_runs(user_id,created_at DESC);
    """)


def downgrade():
    op.execute("DROP TABLE mcp_execution_runs")
