# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Allow standard skill catalogs without a project-specific adapter."""

from alembic import op

revision = "0021_unified_skill_catalog"
down_revision = "0020_mechformer_mcp"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "ALTER TABLE mcp_connections DROP CONSTRAINT mcp_connections_adapter_check"
    )
    op.execute(
        "ALTER TABLE mcp_connections ADD CONSTRAINT mcp_connections_adapter_check CHECK(adapter IN ('skills','mathformer','bioagents','abducer','ruler','causal-agents','mechformer'))"
    )


def downgrade():
    op.execute(
        "ALTER TABLE mcp_connections DROP CONSTRAINT mcp_connections_adapter_check"
    )
    op.execute(
        "ALTER TABLE mcp_connections ADD CONSTRAINT mcp_connections_adapter_check CHECK(adapter IN ('mathformer','bioagents','abducer','ruler','causal-agents','mechformer'))"
    )
