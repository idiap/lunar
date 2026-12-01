# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Allow source-owned MechFormer MCP connections."""

from alembic import op

revision = "0020_mechformer_mcp"
down_revision = "0019_causal_agents_mcp"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "ALTER TABLE mcp_connections DROP CONSTRAINT mcp_connections_adapter_check"
    )
    op.execute(
        "ALTER TABLE mcp_connections ADD CONSTRAINT mcp_connections_adapter_check CHECK(adapter IN ('mathformer','bioagents','abducer','ruler','causal-agents','mechformer'))"
    )


def downgrade():
    # Refuse a lossy downgrade while connections require the new adapter.
    op.execute(
        "ALTER TABLE mcp_connections DROP CONSTRAINT mcp_connections_adapter_check"
    )
    op.execute(
        "ALTER TABLE mcp_connections ADD CONSTRAINT mcp_connections_adapter_check CHECK(adapter IN ('mathformer','bioagents','abducer','ruler','causal-agents'))"
    )
