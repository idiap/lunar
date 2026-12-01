# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Only checked source revisions can be discovered, activated, or dispatched."""

import asyncio
from uuid import uuid4

import asyncpg
import pytest

from domain_packages.importer import import_validated
from domain_packages.storage import VersionStorage
from domain_packages.context import bind_context
from mcp_connections import repository, service
from mcp_connections.capabilities import run_capability
from mcp_connections.chat_sources import freeze_sources, SourceUnavailable
from mcp_connections.models import ConnectionCreate, source_id
from mcp_connections.contracts import workflow_documents, skill_document
from modules.chat import _execute_chat_tool, _model_tool_result_content
from modules import common
from test_package_importer import user, staged
from mcp_catalog_fixture import SKILL, SKILL_PATH, WORKFLOW_PATH, snapshot


def test_capabilities_expose_only_checked_owned_sources_and_exact_revisions(
    postgres_url, tmp_path, monkeypatch
):
    monkeypatch.setattr(common, "DATABASE_URL", postgres_url)
    monkeypatch.setenv("LUNAR_PACKAGE_STORAGE_ROOT", str(tmp_path / "store"))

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
                    "name": "Connected research",
                    "adapter": "bioagents",
                    "config": {"transport": "stdio", "command": "python"},
                }
            )
            row = await repository.create(connection, owner, definition)
            remote = source_id("mcp", row["id"])
            inventory = {
                "schema_version": "lunar.mcp-source/v1",
                "adapter": "bioagents",
                "skills": [skill_document(SKILL_PATH, SKILL.encode())],
                "workflows": workflow_documents([WORKFLOW_PATH], snapshot()),
                "assets": snapshot(),
                "tools": [],
            }
            catalog = service.compile_catalog(remote, inventory)
            syncing = await repository.begin_sync(connection, owner, row["id"])
            await repository.publish(
                connection, owner, row["id"], syncing["sync_generation"], catalog
            )
            imported = source_id("package", context.version_id)
            frozen = await freeze_sources(connection, owner, [imported, remote])
            arguments = {"owner": owner, "snapshots": frozen, "ai_model_id": uuid4()}
            listed = await run_capability({"action": "list"}, **arguments)
            assert {entry["source_id"] for entry in listed["entries"]} == {
                imported,
                remote,
            }
            assert not any("instructions" in entry for entry in listed["entries"])
            skill_id = catalog["skills"][0]["id"]
            activated = await run_capability(
                {"action": "activate", "source_id": remote, "item_id": skill_id},
                **arguments,
            )
            assert activated["instructions"] == catalog["skills"][0]["instructions"]
            assert activated["execution_performed"] is False
            reference = await run_capability(
                {
                    "action": "read_reference",
                    "source_id": remote,
                    "item_id": skill_id,
                    "reference_path": WORKFLOW_PATH,
                },
                **arguments,
            )
            assert reference["path"] == WORKFLOW_PATH
            with pytest.raises(SourceUnavailable):
                await run_capability(
                    {
                        "action": "read_reference",
                        "source_id": remote,
                        "item_id": skill_id,
                        "reference_path": "../../etc/passwd",
                    },
                    **arguments,
                )
            workflow = catalog["workflows"][0]
            blocked = await run_capability(
                {"action": "invoke", "source_id": remote, "item_id": workflow["id"]},
                **arguments,
            )
            assert (
                blocked["status"] == "blocked"
                and blocked["execution_performed"] is False
            )
            assert (
                await run_capability(
                    {"action": "list"}, **{**arguments, "snapshots": []}
                )
            )["entries"] == []
            for action in ("list", "activate", "invoke"):
                with pytest.raises(SourceUnavailable):
                    await run_capability(
                        {"action": action, "source_id": remote, "item_id": skill_id},
                        **{**arguments, "snapshots": frozen[:1]},
                    )
            with pytest.raises(SourceUnavailable):
                await run_capability(
                    {"action": "activate", "source_id": remote, "item_id": skill_id},
                    **{**arguments, "owner": other},
                )
            with pytest.raises(SourceUnavailable):
                await run_capability(
                    {"action": "activate", "source_id": imported, "item_id": skill_id},
                    **arguments,
                )
            # Pagination preserves every visible identity without implicit truncation.
            seen, cursor = [], 0
            while True:
                page = await run_capability(
                    {"action": "list", "cursor": cursor},
                    **arguments,
                    result_char_limit=1000,
                )
                seen.extend(entry["id"] for entry in page["entries"])
                cursor = page["next_cursor"]
                if cursor is None:
                    break
            assert set(seen) == {entry["id"] for entry in listed["entries"]}
            assert len(seen) == len(set(seen))
            # A forged direct planner call cannot bypass unchecked package controls.
            with bind_context(context):
                with pytest.raises(SourceUnavailable):
                    await _execute_chat_tool(
                        "planner",
                        {"command_text": "Summarize stock"},
                        model_id=uuid4(),
                        principal=str(owner),
                        source_snapshots=[],
                        observe=None,
                    )
            syncing = await repository.begin_sync(connection, owner, row["id"])
            await repository.publish(
                connection,
                owner,
                row["id"],
                syncing["sync_generation"],
                {**catalog, "changed": True},
            )
            with pytest.raises(SourceUnavailable, match="changed"):
                await run_capability(
                    {"action": "activate", "source_id": remote, "item_id": skill_id},
                    **arguments,
                )
        finally:
            await connection.close()

    asyncio.run(scenario())


def test_governing_skill_instructions_are_not_silently_truncated():
    text = "Preserve this exact governing instruction. " * 1000
    import json

    content = _model_tool_result_content(
        "package_capability", {"instructions": text, "execution_performed": False}
    )
    assert json.loads(content)["instructions"] == text


def test_native_execution_model_projection_is_bounded_and_keeps_owned_run_link():
    import json

    report = "full native report bytes " * 10000
    original = {
        "id": "owned-run",
        "state": "completed",
        "source_id": "mcp:source",
        "workflow_id": "diagnostic",
        "detail_url": "/prism?connection_id=source&run_id=owned-run",
        "result": {
            "status": "accepted",
            "execution_performed": True,
            "outputs": {
                "result": {
                    "summary": {"findings": 42},
                    "artifacts": [
                        {"name": "audit.html", "sha256": "a" * 64, "content": report}
                    ],
                }
            },
            "runtime": {"native_trace": report},
            "calls": [{"execution_performed": True}],
            "replay_artifacts": {"large": report},
        },
    }
    content = _model_tool_result_content("package_capability", original)
    projected = json.loads(content)
    assert len(content) <= 12000
    assert projected["state"] == "completed"
    assert projected["detail_url"] == original["detail_url"]
    assert projected["result"]["execution_performed"] is True
    assert projected["result"]["outputs"]["result"]["summary"]["findings"] == 42
    assert "native_trace" not in content and "replay_artifacts" not in content
    assert original["result"]["outputs"]["result"]["artifacts"][0]["content"] == report
