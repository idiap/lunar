# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Allow source-owned Causal Agents MCP connections."""

from alembic import op

revision = "0019_causal_agents_mcp"
down_revision = "0018_mcp_blocked_disposition"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "ALTER TABLE mcp_connections DROP CONSTRAINT mcp_connections_adapter_check"
    )
    op.execute(
        "ALTER TABLE mcp_connections ADD CONSTRAINT mcp_connections_adapter_check CHECK(adapter IN ('mathformer','bioagents','abducer','ruler','causal-agents'))"
    )


def downgrade():
    # Refuse a lossy downgrade while connections require the new adapter.
    op.execute(
        "ALTER TABLE mcp_connections DROP CONSTRAINT mcp_connections_adapter_check"
    )
    op.execute(
        "ALTER TABLE mcp_connections ADD CONSTRAINT mcp_connections_adapter_check CHECK(adapter IN ('mathformer','bioagents','abducer','ruler'))"
    )
