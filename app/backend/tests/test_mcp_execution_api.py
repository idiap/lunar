# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Authenticated real database/MCP/PRISM executions leave durable owned history."""

import asyncio
import sys

from starlette.testclient import TestClient

from mcp_connections.runs import recover
from modules.common import connect
from test_mcp_connection_api import application, setup_owners, wait_for_sync, SERVER


def test_owned_run_execution_revision_pins_failures_and_deleted_connection_history(
    postgres_url, monkeypatch, tmp_path
):
    tokens = setup_owners(postgres_url, monkeypatch)
    ledger = tmp_path / "calls.jsonl"
    definition = {
        "name": "Native operations",
        "adapter": "bioagents",
        "config": {
            "transport": "stdio",
            "command": sys.executable,
            "args": [str(SERVER), "--executable"],
        },
        "credentials": {"MCP_FIXTURE_CALL_LEDGER": str(ledger)},
    }
    with TestClient(application()) as client:
        import auth

        client.cookies.set(auth.SESSION_COOKIE, tokens[0])
        created = client.post("/api/mcp-connections", json=definition)
        assert created.status_code == 202, created.text
        identity = created.json()["id"]
        base = "/api/mcp-connections/" + identity
        row = wait_for_sync(client, base)
        assert row["sync_state"] == "ready", row
        snapshot = client.get(base + "/catalog").json()
        workflow = snapshot["inventory"]["workflows"][0]
        assert workflow["runnable"] is True
        schema_path = base + "/input-schema"
        schema_query = {"workflow_id": workflow["id"], "revision_id": snapshot["id"]}
        schema_response = client.get(schema_path, params=schema_query)
        assert schema_response.status_code == 200, schema_response.text
        assert schema_response.json()["revision_id"] == snapshot["id"]
        schema = schema_response.json()["input_schema"]
        assert schema["required"] == ["request"]
        assert schema["properties"]["request"]["properties"]["text"]["type"] == "string"
        client.cookies.set(auth.SESSION_COOKIE, tokens[1])
        assert client.get(schema_path, params=schema_query).status_code == 404
        client.cookies.set(auth.SESSION_COOKIE, tokens[0])
        assert (
            client.get(
                schema_path, params={**schema_query, "workflow_id": "other-source"}
            ).status_code
            == 404
        )
        arguments = {
            "workflow_id": workflow["id"],
            "revision_id": snapshot["id"],
            "inputs": {"request": {"text": "hello"}},
        }
        response = client.post(base + "/runs", json=arguments)
        assert response.status_code == 201, response.text
        run = response.json()
        assert run["state"] == "completed", run
        assert run["result"]["outputs"] == {"candidate": {"text": "hello reviewed"}}
        assert run["result"]["runtime"]["effect_records"]
        assert run["revision_id"] == snapshot["id"]
        assert run["source_digest"] == snapshot["digest"]
        assert "encrypted_credentials" not in str(run)
        detail = base + "/runs/" + run["id"]
        assert client.get(detail).json() == run
        client.cookies.set(auth.SESSION_COOKIE, tokens[1])
        assert client.get(detail).status_code == 404
        assert client.get(base + "/runs").json() == {"runs": []}
        assert client.post(base + "/runs", json=arguments).status_code in {404, 409}
        client.cookies.set(auth.SESSION_COOKIE, tokens[0])
        failed = client.post(
            base + "/runs",
            json={**arguments, "inputs": {"request": {"text": "invalid-output"}}},
        ).json()
        assert failed["state"] == "failed"
        assert failed["result"]["outputs"] is None
        assert failed["result"]["calls"][0]["status"] == "rejected"
        from uuid import uuid4

        assert (
            client.post(
                base + "/runs", json={**arguments, "revision_id": str(uuid4())}
            ).status_code
            == 409
        )
        assert len(ledger.read_text().splitlines()) == 2
        assert client.delete(base).status_code == 200
        assert client.get(detail).json() == run
        assert len(client.get(base + "/runs").json()["runs"]) == 2
        assert client.post(base + "/runs", json=arguments).status_code in {404, 409}
        assert len(ledger.read_text().splitlines()) == 2


def test_interrupted_run_is_failed_without_automatic_native_retry(
    postgres_url, monkeypatch
):
    setup_owners(postgres_url, monkeypatch)

    async def scenario():
        connection = await connect()
        try:
            from uuid import uuid4

            owner = await connection.fetchval("SELECT id FROM users LIMIT 1")
            run_id = uuid4()
            await connection.execute(
                """INSERT INTO mcp_execution_runs
                (id,user_id,connection_id,revision_id,source_digest,workflow_id,input_digest,state)
                VALUES($1,$2,$3,$4,$5,'fixture',$5,'running')""",
                run_id,
                owner,
                uuid4(),
                uuid4(),
                "a" * 64,
            )
            await recover(connection)
            row = await connection.fetchrow(
                "SELECT * FROM mcp_execution_runs WHERE id=$1", run_id
            )
            assert row is not None
            assert row["state"] == "failed"
            assert "no native retry" in row["error"]
            assert row["finished_at"]
        finally:
            await connection.close()

    asyncio.run(scenario())


def test_background_runs_return_durable_ids_and_cancel_only_owned_execution(
    postgres_url, monkeypatch, tmp_path
):
    import time
    from uuid import uuid4
    from mcp_connections import runs
    from mcp_connections.client import sessions

    tokens = setup_owners(postgres_url, monkeypatch)
    ledger = tmp_path / "background-calls.jsonl"
    definition = {
        "name": "Background operations",
        "adapter": "bioagents",
        "config": {
            "transport": "stdio",
            "command": sys.executable,
            "args": [str(SERVER), "--executable"],
        },
        "credentials": {"MCP_FIXTURE_CALL_LEDGER": str(ledger)},
    }
    with TestClient(application()) as client:
        import auth

        client.cookies.set(auth.SESSION_COOKIE, tokens[0])
        identity = client.post("/api/mcp-connections", json=definition).json()["id"]
        base = "/api/mcp-connections/" + identity
        assert wait_for_sync(client, base)["sync_state"] == "ready"
        catalog = client.get(base + "/catalog").json()
        arguments = {
            "workflow_id": catalog["inventory"]["workflows"][0]["id"],
            "revision_id": catalog["id"],
            "background": True,
            "inputs": {"request": {"text": "wait"}},
        }
        waiting = client.post(base + "/runs", json=arguments)
        assert waiting.status_code == 202, waiting.text
        waiting = waiting.json()
        detail = base + "/runs/" + waiting["id"]
        assert waiting["state"] == "running" and waiting["can_cancel"]
        deadline = time.monotonic() + 10
        while not ledger.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ledger.exists(), "The accepted run never reached the native MCP tool"
        assert '"wait"' in ledger.read_text()
        assert client.get(detail).json()["state"] == "running"
        client.cookies.set(auth.SESSION_COOKIE, tokens[1])
        assert client.post(detail + "/cancel").status_code == 404
        client.cookies.set(auth.SESSION_COOKIE, tokens[0])
        assert (
            client.post(
                "/api/mcp-connections/"
                + str(uuid4())
                + "/runs/"
                + waiting["id"]
                + "/cancel"
            ).status_code
            == 404
        )
        # A second run shares the connection, not the first run's task/session.
        other = client.post(
            base + "/runs", json={**arguments, "inputs": {"request": {"text": "hello"}}}
        )
        assert other.status_code == 202, other.text
        other_detail = base + "/runs/" + other.json()["id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            completed = client.get(other_detail).json()
            if completed["state"] != "running":
                break
            time.sleep(0.02)
        assert completed["state"] == "completed", completed
        assert completed["result"]["outputs"] == {
            "candidate": {"text": "hello reviewed"}
        }
        assert client.get(detail).json()["state"] == "running"
        cancelled = client.post(detail + "/cancel")
        assert cancelled.status_code == 200, cancelled.text
        cancelled = cancelled.json()
        assert cancelled["state"] == "cancelled" and not cancelled["can_cancel"]
        assert cancelled["finished_at"] and cancelled["revision_id"] == catalog["id"]
        assert client.post(detail + "/cancel").json() == cancelled
        assert client.get(other_detail).json() == completed
        assert len(client.get(base + "/runs").json()["runs"]) == 2
        assert len(ledger.read_text().splitlines()) == 2
    assert not runs.RUN_TASKS and not sessions.active


def test_background_invocation_rejects_unqualified_source_without_stranded_task(
    postgres_url, monkeypatch
):
    from mcp_connections import runs

    tokens = setup_owners(postgres_url, monkeypatch)
    with TestClient(application()) as client:
        import auth

        client.cookies.set(auth.SESSION_COOKIE, tokens[0])
        identity = client.post(
            "/api/mcp-connections",
            json={
                "name": "Inspection only",
                "adapter": "bioagents",
                "config": {
                    "transport": "stdio",
                    "command": sys.executable,
                    "args": [str(SERVER), "--catalog"],
                },
            },
        ).json()["id"]
        base = "/api/mcp-connections/" + identity
        assert wait_for_sync(client, base)["sync_state"] == "ready"
        catalog = client.get(base + "/catalog").json()
        response = client.post(
            base + "/runs",
            json={
                "workflow_id": catalog["inventory"]["workflows"][0]["id"],
                "revision_id": catalog["id"],
                "background": True,
                "inputs": {"request": {"text": "must not run"}},
            },
        )
        assert response.status_code == 409, response.text
        assert client.get(base + "/runs").json() == {"runs": []}
    assert not runs.RUN_TASKS


def test_application_shutdown_finishes_cancellation_without_native_retry(
    postgres_url, monkeypatch, tmp_path
):
    import time
    from uuid import UUID
    from mcp_connections import runs
    from mcp_connections.client import sessions

    tokens = setup_owners(postgres_url, monkeypatch)
    ledger = tmp_path / "shutdown-calls.jsonl"
    with TestClient(application()) as client:
        import auth

        client.cookies.set(auth.SESSION_COOKIE, tokens[0])
        identity = client.post(
            "/api/mcp-connections",
            json={
                "name": "Shutdown operations",
                "adapter": "bioagents",
                "config": {
                    "transport": "stdio",
                    "command": sys.executable,
                    "args": [str(SERVER), "--executable"],
                },
                "credentials": {"MCP_FIXTURE_CALL_LEDGER": str(ledger)},
            },
        ).json()["id"]
        base = "/api/mcp-connections/" + identity
        assert wait_for_sync(client, base)["sync_state"] == "ready"
        catalog = client.get(base + "/catalog").json()
        response = client.post(
            base + "/runs",
            json={
                "workflow_id": catalog["inventory"]["workflows"][0]["id"],
                "revision_id": catalog["id"],
                "background": True,
                "inputs": {"request": {"text": "wait"}},
            },
        )
        assert response.status_code == 202, response.text
        run_id = UUID(response.json()["id"])
        deadline = time.monotonic() + 10
        while not ledger.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ledger.exists()
    assert not runs.RUN_TASKS and not sessions.active

    async def inspect():
        connection = await connect()
        try:
            row = await connection.fetchrow(
                "SELECT * FROM mcp_execution_runs WHERE id=$1", run_id
            )
            assert row is not None
            assert row["state"] == "cancelled"
            assert row["finished_at"] and "cancelled" in row["error"]
        finally:
            await connection.close()

    asyncio.run(inspect())
    assert len(ledger.read_text().splitlines()) == 1
