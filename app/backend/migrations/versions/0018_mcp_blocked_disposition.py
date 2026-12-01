# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Preserve source-declared blocked dispositions in durable MCP runs."""

from alembic import op

revision = "0018_mcp_blocked_disposition"
down_revision = "0017_mcp_execution_runs"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "ALTER TABLE mcp_execution_runs DROP CONSTRAINT mcp_execution_runs_state_check"
    )
    op.execute(
        "ALTER TABLE mcp_execution_runs ADD CONSTRAINT mcp_execution_runs_state_check CHECK(state IN ('running','completed','failed','cancelled','blocked'))"
    )


def downgrade():
    # Preserve the original native disposition in result JSON when returning to
    # an older application that cannot represent it as a run state.
    op.execute("UPDATE mcp_execution_runs SET state='failed' WHERE state='blocked'")
    op.execute(
        "ALTER TABLE mcp_execution_runs DROP CONSTRAINT mcp_execution_runs_state_check"
    )
    op.execute(
        "ALTER TABLE mcp_execution_runs ADD CONSTRAINT mcp_execution_runs_state_check CHECK(state IN ('running','completed','failed','cancelled'))"
    )
