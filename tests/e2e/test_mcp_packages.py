# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Real browser -> Lunar -> PostgreSQL -> PRISM -> MCP workflow execution.

Local source servers stabilize inputs; no mock replaces the application,
conversion, authorization, schemas, runtime, native calls, or persistence.
"""

import asyncio
from contextlib import contextmanager
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import UUID, uuid4

import asyncpg
import auth
import httpx
import modules.common as common
import pytest
from playwright.sync_api import expect

from test_package_browser import browser_session, browser_zip, chat_provider, port

pytestmark = pytest.mark.e2e
ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "app/backend/tests/fixtures/mcp_connection_server.py"


@contextmanager
def source_server(transport, root, ledger, failure):
    token = "local-e2e-mcp-token"
    if transport == "stdio":
        yield None, None
        return
    address = port()
    with (root / "mcp-http.log").open("w") as log:
        process = subprocess.Popen(
            [
                sys.executable,
                str(SERVER),
                "--executable",
                "--schema-files",
                "--transport",
                "streamable-http",
                "--port",
                str(address),
            ],
            env={
                **os.environ,
                "PYTHONDONTWRITEBYTECODE": "1",
                "MCP_FIXTURE_AUTHORIZATION": "Bearer " + token,
                "MCP_FIXTURE_CALL_LEDGER": str(ledger),
                "MCP_FIXTURE_FAILURE_FILE": str(failure),
            },
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        endpoint = f"http://127.0.0.1:{address}/mcp"
        try:
            deadline = time.monotonic() + 15
            while True:
                try:
                    httpx.get(endpoint, timeout=0.2)
                    break
                except httpx.TransportError:
                    if process.poll() is not None or time.monotonic() >= deadline:
                        pytest.fail("The real HTTP MCP fixture did not start")
                    time.sleep(0.05)
            yield endpoint, token
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                # Stateless MCP may keep a remote operation alive after client
                # cancellation. This test owns the whole fixture process.
                process.kill()
                process.wait(timeout=5)


def wait_for_native_call(ledger, text):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if ledger.exists() and any(
            json.loads(line).get("text") == text
            for line in ledger.read_text().splitlines()
        ):
            return
        time.sleep(0.02)
    pytest.fail("The browser run did not reach the real MCP native tool")


def wait_for_sync_state(page, base, previous_generation, expected):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        row = page.request.get(base).json()
        if row["sync_generation"] > previous_generation and row["sync_state"] not in {
            "pending",
            "syncing",
        }:
            assert row["sync_state"] == expected, row
            return row
        time.sleep(0.05)
    pytest.fail("The requested UI refresh did not reach its terminal sync state")


@pytest.mark.parametrize("transport", ["stdio", "streamable-http"])
def test_mcp_workflow_browser_execution_and_lifecycle(
    e2e_database_url, tmp_path, monkeypatch, transport, caplog
):
    for module in (auth, common):
        monkeypatch.setattr(module, "DATABASE_URL", e2e_database_url)
    monkeypatch.setenv("LUNAR_PACKAGE_STORAGE_ROOT", str(tmp_path / "store"))

    async def setup():
        connection = await asyncpg.connect(e2e_database_url)
        try:
            owner = uuid4()
            await connection.execute(
                "INSERT INTO users(id,email,password_hash,email_verified_at) VALUES($1,$2,'disabled',NOW())",
                owner,
                str(owner) + "@example.invalid",
            )
            return owner, await auth.create_session(owner)
        finally:
            await connection.close()

    owner, token = asyncio.run(setup())
    import server

    application = importlib.reload(server).app
    ledger, failure = tmp_path / "native-calls.jsonl", tmp_path / "fail-discovery"
    with (
        source_server(transport, tmp_path, ledger, failure) as (endpoint, bearer),
        browser_session(application, tmp_path, token) as (page, errors, url),
    ):
        page.goto(url + "/repository")
        expect(page.get_by_role("heading", name="Packages", exact=True)).to_be_visible()
        assert (
            page.request.get(url + "/mcp?package_version_id=" + str(uuid4())).status
            == 401
        )
        expect(
            page.get_by_role("button", name="Import package", exact=True)
        ).to_be_visible()
        page.get_by_role("link", name="Add MCP connection", exact=True).click()
        dialog = page.get_by_role("dialog")
        name = "Native source " + transport
        dialog.get_by_label("Name", exact=True).fill(name)
        if transport == "stdio":
            dialog.get_by_label("Command", exact=True).fill(sys.executable)
            dialog.get_by_label("Arguments (JSON array)", exact=True).fill(
                json.dumps([str(SERVER), "--executable", "--schema-files"])
            )
            dialog.get_by_label("Working directory", exact=True).fill(str(ROOT))
            dialog.get_by_label("Environment overrides (JSON object)", exact=True).fill(
                json.dumps(
                    {
                        "PYTHONDONTWRITEBYTECODE": "1",
                        "MCP_FIXTURE_CALL_LEDGER": str(ledger),
                        "MCP_FIXTURE_FAILURE_FILE": str(failure),
                    }
                )
            )
        else:
            dialog.get_by_role("combobox", name="Transport", exact=True).click()
            page.get_by_role("option", name="Streamable HTTP", exact=True).click()
            dialog.get_by_label("MCP endpoint", exact=True).fill(endpoint)
            dialog.get_by_label("Bearer token (optional)", exact=True).fill(bearer)
        with page.expect_response(
            lambda response: response.url.endswith("/api/mcp-connections")
            and response.request.method == "POST"
        ) as accepted:
            dialog.get_by_role("button", name="Add connection", exact=True).click()
        created = accepted.value.json()
        assert accepted.value.status == 202, created
        connection_id = created["id"]
        base = "/api/mcp-connections/" + connection_id
        card = page.get_by_role("article", name=name, exact=True)
        expect(card.get_by_role("status")).to_have_text("Catalog ready", timeout=30000)
        revision = page.request.get(base).json()["revision_id"]
        assert not ledger.exists(), "Discovery triggered a native workflow"
        page.get_by_role("link", name="Skills", exact=True).click()
        expect(page.get_by_role("button").filter(has_text=name)).to_be_visible()
        page.get_by_role("link").filter(has_text="analyze").click()
        expect(
            page.get_by_text(
                "Read the request and return a candidate. Preserve its validation status."
            )
        ).to_be_visible()
        page.get_by_role("link", name="Workflows", exact=True).click()
        page.get_by_role("link").filter(has_text="analyze_workflow").click()
        expect(
            page.get_by_role("heading", name="analyze_workflow", exact=True)
        ).to_be_visible()
        expect(page.locator(".react-flow")).to_be_visible()
        workflow_url = page.url
        page.get_by_role("tab", name="Runs", exact=True).click()
        page.get_by_role("textbox", name="Text", exact=False).fill(
            "Browser native request"
        )
        page.get_by_role("button", name="Run workflow", exact=True).click()
        expect(page.get_by_role("heading", name="Completed", exact=True)).to_be_visible(
            timeout=20000
        )
        expect(page.get_by_role("region", name="Workflow outputs")).to_contain_text(
            "Browser native request reviewed"
        )
        expect(page.get_by_role("region", name="Native call receipts")).to_contain_text(
            "Completed"
        )
        assert [json.loads(line) for line in ledger.read_text().splitlines()] == [
            {"text": "Browser native request"}
        ]
        run_href = page.get_by_role("link", name="Open run", exact=True).get_attribute(
            "href"
        )
        run_id = page.request.get(base + "/runs").json()["runs"][0]["id"]
        run = page.request.get(base + "/runs/" + run_id).json()
        assert run["state"] == "completed" and run["revision_id"] == revision
        assert (
            run["result"]["runtime"]["effect_records"]
            and run["result"]["runtime"]["provenance"]
        )
        page.screenshot(
            path=str(tmp_path / "mcp-workflow-completed.png"), full_page=True
        )
        page.get_by_role("textbox", name="Text", exact=False).fill("wait")
        page.get_by_role("button", name="Run workflow", exact=True).click()
        wait_for_native_call(ledger, "wait")
        page.get_by_role("button", name="Cancel run", exact=True).click()
        expect(page.get_by_role("heading", name="Cancelled", exact=True)).to_be_visible(
            timeout=15000
        )
        assert len(ledger.read_text().splitlines()) == 2
        page.goto(url + "/mcp-connections")
        generation = page.request.get(base).json()["sync_generation"]
        with page.expect_response(
            lambda response: response.url.endswith(base + "/refresh")
        ):
            card.get_by_role("button", name="Refresh", exact=True).click()
        expect(card.get_by_role("status")).to_have_text("Catalog ready", timeout=30000)
        refreshed = wait_for_sync_state(page, base, generation, "ready")
        assert refreshed["revision_id"] == revision
        generation = refreshed["sync_generation"]
        failure.write_text("Discovery unavailable")
        card.get_by_role("button", name="Refresh", exact=True).click()
        wait_for_sync_state(page, base, generation, "failed")
        expect(card.get_by_role("status")).to_have_text(
            "Connection needs attention", timeout=30000
        )
        expect(
            card.get_by_text(
                "The last successful catalog remains available for inspection."
            )
        ).to_be_visible()
        assert page.request.get(base + "/catalog").json()["id"] == revision
        page.goto(workflow_url)
        page.get_by_role("tab", name="Runs", exact=True).click()
        expect(
            page.get_by_role("button", name="Run workflow", exact=True)
        ).to_be_disabled()
        expect(
            page.get_by_role("status").filter(has_text="Connection failed")
        ).to_be_visible()
        assert len(ledger.read_text().splitlines()) == 2
        page.goto(url + "/mcp-connections")
        card.get_by_role("button", name="Delete connection", exact=True).click()
        page.get_by_role("alertdialog").get_by_role(
            "button", name="Delete connection", exact=True
        ).click()
        expect(card).to_have_count(0, timeout=15000)
        page.goto(url + run_href)
        expect(
            page.get_by_role("heading", name="Completed", exact=True)
        ).to_be_visible()
        expect(page.get_by_role("region", name="Workflow outputs")).to_contain_text(
            "Browser native request reviewed"
        )
        assert page.request.get(base).status == 404
        assert not page.request.get("/api/package-sources/skills").json()["groups"]
        assert not errors, errors

    async def verify_history():
        connection = await asyncpg.connect(e2e_database_url)
        try:
            rows = await connection.fetch(
                "SELECT * FROM mcp_execution_runs WHERE user_id=$1 ORDER BY created_at",
                owner,
            )
            assert len(rows) == 2 and [row["state"] for row in rows] == [
                "completed",
                "cancelled",
            ]
            assert (
                await connection.fetchval(
                    "SELECT COUNT(*) FROM mcp_connections WHERE user_id=$1", owner
                )
                == 0
            )
            assert (
                await connection.fetchval(
                    "SELECT COUNT(*) FROM mcp_source_revisions WHERE connection_id=$1",
                    UUID(connection_id),
                )
                == 0
            )
        finally:
            await connection.close()

    asyncio.run(verify_history())
    assert not any(
        "unhandled exception during asyncio.run() shutdown" in record.getMessage()
        for record in caplog.records
    )


def test_mixed_packages_chat_checkboxes_control_real_native_calls(
    e2e_database_url, tmp_path, monkeypatch
):
    """Real HTTP model tool calls cannot escape saved per-chat source choices."""
    for module in (auth, common):
        monkeypatch.setattr(module, "DATABASE_URL", e2e_database_url)
    monkeypatch.setenv("LUNAR_PACKAGE_STORAGE_ROOT", str(tmp_path / "store"))

    async def setup():
        connection = await asyncpg.connect(e2e_database_url)
        try:
            owner = uuid4()
            await connection.execute(
                "INSERT INTO users(id,email,password_hash,email_verified_at) VALUES($1,$2,'disabled',NOW())",
                owner,
                str(owner) + "@example.invalid",
            )
            return await auth.create_session(owner)
        finally:
            await connection.close()

    token = asyncio.run(setup())
    package = browser_zip(tmp_path, "mixed-import")
    import server

    application = importlib.reload(server).app
    calls, outputs, requests = [{"action": "list"}], [], []
    with (
        chat_provider(calls=calls, outputs=outputs, requests=requests) as model_url,
        browser_session(application, tmp_path, token) as (page, errors, url),
    ):
        connections, ledgers = [], []
        for name in ("Research alpha", "Research beta"):
            ledger = tmp_path / (name + ".jsonl")
            ledgers.append(ledger)
            if not connections:
                page.goto(url + "/repository")
            else:
                page.get_by_role("link", name="Packages", exact=True).click()
            page.get_by_role("link", name="Add MCP connection", exact=True).click()
            dialog = page.get_by_role("dialog")
            dialog.get_by_label("Name", exact=True).fill(name)
            dialog.get_by_label("Command", exact=True).fill(sys.executable)
            dialog.get_by_label("Arguments (JSON array)", exact=True).fill(
                json.dumps([str(SERVER), "--executable", "--schema-files"])
            )
            dialog.get_by_label("Environment overrides (JSON object)", exact=True).fill(
                json.dumps(
                    {
                        "PYTHONDONTWRITEBYTECODE": "1",
                        "MCP_FIXTURE_CALL_LEDGER": str(ledger),
                    }
                )
            )
            with page.expect_response(
                lambda response: response.url.endswith("/api/mcp-connections")
                and response.request.method == "POST"
            ) as accepted:
                dialog.get_by_role("button", name="Add connection", exact=True).click()
            connection_id = accepted.value.json()["id"]
            expect(
                page.get_by_role("article", name=name).get_by_role("status")
            ).to_have_text("Catalog ready", timeout=30000)
            catalog = page.request.get(
                "/api/mcp-connections/" + connection_id + "/catalog"
            ).json()["inventory"]
            connections.append((connection_id, catalog))

        # ZIP import and both MCP groups coexist in the actual aggregate views.
        page.get_by_role("link", name="Packages", exact=True).click()
        with page.expect_response(
            lambda response: response.url.endswith("/api/packages/import")
            and response.request.method == "POST"
        ) as imported:
            page.get_by_label("Package ZIP").set_input_files(package)
        assert imported.value.status == 201, imported.value.text()
        expect(page.get_by_label("Package version", exact=True)).not_to_have_value("")
        version = page.get_by_label("Package version", exact=True).input_value()
        for path in ("/skills", "/prism"):
            page.get_by_role(
                "link", name="Skills" if path == "/skills" else "Workflows", exact=True
            ).click()
            for name in ("Research alpha", "Research beta", "Warehouse"):
                expect(page.get_by_role("button").filter(has_text=name)).to_be_visible()
            duplicates = page.get_by_role("link").filter(
                has_text="analyze_workflow" if path == "/prism" else "analyze"
            )
            expect(duplicates).to_have_count(2)
            for index, (connection_id, _) in enumerate(connections):
                href = duplicates.nth(index).get_attribute("href")
                # Catalog ordering is not part of identity; both IDs must occur.
                assert any(
                    "connection_id=" + identity in href for identity, _ in connections
                )
            hrefs = [duplicates.nth(index).get_attribute("href") for index in range(2)]
            assert hrefs[0] != hrefs[1]
            assert all(
                any("connection_id=" + identity in href for href in hrefs)
                for identity, _ in connections
            )
            duplicates.nth(1).click()
            expect(
                page.get_by_role(
                    "heading",
                    name="analyze_workflow" if path == "/prism" else "analyze",
                    exact=True,
                )
            ).to_be_visible()

        created = page.request.post(
            "/api/ai-models",
            data={
                "name": "Local package model",
                "provider": "openai",
                "model_id": "local-e0",
                "api_base": model_url,
                "api_key": "local-fixture",
            },
        )
        assert created.status == 201, created.text()
        page.get_by_role("link", name="Chat", exact=True).click()

        def packages():
            page.get_by_role("button", name="Packages", exact=False).click()
            dialog = page.get_by_role("dialog", name="Packages for this chat")
            expect(dialog.get_by_role("checkbox")).to_have_count(3)
            return dialog

        dialog = packages()
        dialog.get_by_role("checkbox", name="Warehouse", exact=False).uncheck()
        for name in ("Research alpha", "Research beta"):
            dialog.get_by_role("checkbox", name=name, exact=False).check()
        dialog.get_by_role("button", name="Save packages", exact=True).click()
        expect(dialog).not_to_be_visible()

        def send(text, count):
            page.get_by_label("Chat message").fill(text)
            page.get_by_label("Chat message").press("Enter")
            expect(page.locator(".chat-message.assistant")).to_have_count(
                count, timeout=30000
            )
            expect(page.locator(".chat-message.assistant").last).to_contain_text(
                "42 items", timeout=30000
            )
            expect(
                page.get_by_role("button", name="Packages", exact=False)
            ).to_be_enabled()

        send("List the available source capabilities", 1)
        page.wait_for_url("**/chat/*")
        saved_url = page.url
        chat_id = saved_url.rsplit("/", 1)[1]
        source_ids = [catalog["source_id"] for _, catalog in connections]
        assert {entry["source_id"] for entry in outputs[-1][0]["entries"]} == set(
            source_ids
        )
        assert all(not ledger.exists() for ledger in ledgers)
        calls[:] = [
            {
                "action": "invoke",
                "source_id": catalog["source_id"],
                "item_id": catalog["workflows"][0]["id"],
                "inputs": {"request": {"text": "chat " + str(index)}},
            }
            for index, (_, catalog) in enumerate(connections)
        ]
        send("Run both checked native workflows", 2)
        assert [result["state"] for result in outputs[-1]] == ["completed", "completed"]
        assert [
            [json.loads(line) for line in ledger.read_text().splitlines()]
            for ledger in ledgers
        ] == [[{"text": "chat 0"}], [{"text": "chat 1"}]]

        # Workspace changes and a browser reload preserve the chat's own binding.
        page.get_by_label("Package version", exact=True).select_option("")
        assert page.url == saved_url
        page.reload()
        expect(page.get_by_label("Package version", exact=True)).to_have_value("")
        dialog = packages()
        for name in ("Research alpha", "Research beta"):
            expect(
                dialog.get_by_role("checkbox", name=name, exact=False)
            ).to_be_checked()
        expect(
            dialog.get_by_role("checkbox", name="Warehouse", exact=False)
        ).not_to_be_checked()
        dialog.get_by_role("checkbox", name="Research beta", exact=False).uncheck()
        dialog.get_by_role("button", name="Save packages", exact=True).click()
        expect(dialog).not_to_be_visible()
        send("Try both native identities again, including the unchecked source", 3)
        assert outputs[-1][0]["state"] == "completed"
        assert "not enabled" in (outputs[-1][1].get("error") or ""), outputs[-1]
        assert [len(ledger.read_text().splitlines()) for ledger in ledgers] == [2, 1]
        history = page.request.get(
            "/api/chats/" + chat_id, headers={"X-Lunar-Package-Version": version}
        ).json()
        assert history["package_sources"] == source_ids[:1]
        page.reload()
        dialog = packages()
        expect(
            dialog.get_by_role("checkbox", name="Research alpha", exact=False)
        ).to_be_checked()
        expect(
            dialog.get_by_role("checkbox", name="Research beta", exact=False)
        ).not_to_be_checked()
        dialog.get_by_role("checkbox", name="Research alpha", exact=False).uncheck()
        dialog.get_by_role("button", name="Save packages", exact=True).click()
        expect(dialog).not_to_be_visible()
        send("Try the native workflow with every package unchecked", 4)
        assert all("not enabled" in result["error"] for result in outputs[-1])
        assert [len(ledger.read_text().splitlines()) for ledger in ledgers] == [2, 1]

        # Deleting the imported package leaves both MCP groups available.
        page.get_by_role("link", name="Packages", exact=True).click()
        page.get_by_role(
            "button", name="Delete Warehouse operations v1", exact=True
        ).click()
        page.get_by_role("alertdialog").get_by_role(
            "button", name="Delete", exact=True
        ).click()
        expect(
            page.get_by_role(
                "button", name="Delete Warehouse operations v1", exact=True
            )
        ).to_have_count(0)
        for connection_id, _ in connections:
            assert (
                page.request.get("/api/mcp-connections/" + connection_id).status == 200
            )
        page.get_by_role("link", name="Skills", exact=True).click()
        expect(page.get_by_role("link").filter(has_text="analyze")).to_have_count(2)
        assert requests and not errors, errors
