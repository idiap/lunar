# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Real authenticated lifecycle, MCP discovery, compilation, and atomic refresh."""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import sys
import time

import asyncpg
import auth
import modules.common as common
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from domain_packages.middleware import PackageSelectionMiddleware
from mcp_connections import service
from mcp_connections.routes import connections, connection_action, execution_runs
from mcp_connections.catalog_routes import source_catalog
from skills.routes import skill_detail
from modules.chat import get_chat, chat_package_selection, run_chat
from test_package_importer import user

SERVER = Path(__file__).parent / "fixtures/mcp_connection_server.py"


@asynccontextmanager
async def lifecycle(app):
    try:
        yield
    finally:
        await service.shutdown()


def application():
    async def chat_route(request):
        from server import mcp

        return await run_chat(request, mcp)

    app = Starlette(
        routes=[
            Route("/api/mcp-connections", connections, methods=["GET", "POST"]),
            Route(
                "/api/mcp-connections/{connection_id}",
                connection_action,
                methods=["GET", "DELETE"],
            ),
            Route(
                "/api/mcp-connections/{connection_id}/refresh",
                connection_action,
                methods=["POST"],
            ),
            Route("/api/mcp-connections/{connection_id}/catalog", connection_action),
            Route("/api/mcp-connections/{connection_id}/asset", connection_action),
            Route(
                "/api/mcp-connections/{connection_id}/input-schema", connection_action
            ),
            Route(
                "/api/mcp-connections/{connection_id}/runs/{run_id}/cancel",
                execution_runs,
                methods=["POST"],
            ),
            Route(
                "/api/mcp-connections/{connection_id}/runs",
                execution_runs,
                methods=["GET", "POST"],
            ),
            Route("/api/mcp-connections/{connection_id}/runs/{run_id}", execution_runs),
            Route("/api/package-sources", source_catalog),
            Route("/api/package-sources/skills", source_catalog),
            Route("/api/package-sources/workflows", source_catalog),
            Route("/api/skills/{skill_id}", skill_detail),
            Route("/api/chats/{chat_id}", get_chat),
            Route(
                "/api/chats/{chat_id}/packages",
                chat_package_selection,
                methods=["GET", "PUT"],
            ),
            Route("/api/chat", chat_route, methods=["POST"]),
        ],
        lifespan=lifecycle,
    )
    app.add_middleware(PackageSelectionMiddleware)
    return app


def setup_owners(postgres_url, monkeypatch):
    for module in (auth, common):
        monkeypatch.setattr(module, "DATABASE_URL", postgres_url)

    async def setup():
        connection = await asyncpg.connect(postgres_url)
        try:
            owners = [await user(connection), await user(connection)]
            await connection.execute("UPDATE users SET email_verified_at=NOW()")
            return [await auth.create_session(owner) for owner in owners]
        finally:
            await connection.close()

    return asyncio.run(setup())


def wait_for_sync(client, url):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        response = client.get(url)
        assert response.status_code == 200, response.text
        if response.json()["sync_state"] not in {"pending", "syncing"}:
            return response.json()
        time.sleep(0.02)
    raise AssertionError("MCP fixture sync did not terminate")


def test_api_lifecycle_and_failed_refresh_keep_last_valid_revision(
    postgres_url, tmp_path, monkeypatch
):
    tokens = setup_owners(postgres_url, monkeypatch)
    failure = tmp_path / "fixture-failure"
    definition = {
        "name": "Research",
        "adapter": "bioagents",
        "config": {
            "transport": "stdio",
            "command": sys.executable,
            "args": [str(SERVER), "--catalog"],
        },
        "credentials": {"MCP_FIXTURE_FAILURE_FILE": str(failure)},
    }
    with TestClient(application()) as client:
        assert client.get("/api/mcp-connections").status_code == 401
        client.cookies.set(auth.SESSION_COOKIE, tokens[0])
        created = client.post("/api/mcp-connections", json=definition)
        assert created.status_code == 202, created.text
        assert str(failure) not in created.text
        url = "/api/mcp-connections/" + created.json()["id"]
        ready = wait_for_sync(client, url)
        assert ready["sync_state"] == "ready", ready
        revision = ready["revision_id"]
        catalog = client.get(url + "/catalog").json()
        assert catalog["inventory"]["skills"][0]["conversion_status"] == "converted"
        workflow = catalog["inventory"]["workflows"][0]
        assert workflow["conversion_status"] == "converted"
        assert workflow["runnable"] is False
        assert workflow["graph"]["scope"] == "reasoning"
        assert "Skill[String]" in catalog["inventory"]["skills"][0]["prism_source"]

        client.cookies.set(auth.SESSION_COOKIE, tokens[1])
        assert client.get("/api/mcp-connections").json() == {"connections": []}
        for response in (
            client.get(url),
            client.get(url + "/catalog"),
            client.post(url + "/refresh"),
            client.delete(url),
        ):
            assert response.status_code == 404
        client.cookies.set(auth.SESSION_COOKIE, tokens[0])
        assert client.post(url + "/refresh").status_code == 202
        assert wait_for_sync(client, url)["revision_id"] == revision
        failure.write_text("unavailable")
        assert client.post(url + "/refresh").status_code == 202
        failed = wait_for_sync(client, url)
        assert failed["sync_state"] == "failed"
        assert failed["error"]
        assert failed["revision_id"] == revision
        assert client.get(url + "/catalog").json() == catalog
        assert client.delete(url).json() == {"deleted": True}
        assert client.get(url).status_code == 404
        assert client.get(url + "/catalog").status_code == 404
        assert not service.SYNC_TASKS
        assert not service.sessions.active


def test_malformed_configuration_does_not_expose_inputs_or_start_sync(
    postgres_url, monkeypatch
):
    token = setup_owners(postgres_url, monkeypatch)[0]
    with TestClient(application()) as client:
        client.cookies.set(auth.SESSION_COOKIE, token)
        result = client.post(
            "/api/mcp-connections",
            json={
                "name": "Research",
                "adapter": "bioagents",
                "config": {
                    "transport": "streamable-http",
                    "url": "https://private:do-not-expose@localhost/mcp",
                },
                "credentials": {"Authorization": "Bearer secret-do-not-expose"},
            },
        )
        assert result.status_code == 422
        assert "do-not-expose" not in result.text
        assert client.get("/api/mcp-connections").json() == {"connections": []}
        assert not service.SYNC_TASKS


def test_delete_during_sync_cannot_resurrect_connection(postgres_url, monkeypatch):
    token = setup_owners(postgres_url, monkeypatch)[0]
    with TestClient(application()) as client:
        client.cookies.set(auth.SESSION_COOKIE, token)
        created = client.post(
            "/api/mcp-connections",
            json={
                "name": "Delete in flight",
                "adapter": "bioagents",
                "config": {
                    "transport": "stdio",
                    "command": sys.executable,
                    "args": [str(SERVER), "--catalog"],
                },
            },
        )
        assert created.status_code == 202
        url = "/api/mcp-connections/" + created.json()["id"]
        assert client.delete(url).status_code == 200
        assert client.get(url).status_code == 404
        assert not service.SYNC_TASKS
        assert not service.sessions.active
