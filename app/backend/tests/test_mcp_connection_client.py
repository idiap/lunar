# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Exercise real MCP transports, timeout, and child-process cancellation."""

import asyncio
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import httpx
import anyio
import pytest
from mcp import types

from mcp_connections.client import (
    MCPConnectionError,
    RemoteSession,
    SessionManager,
    json_content,
)
from mcp_connections.models import StdioConfig, HttpConfig

SERVER = Path(__file__).parent / "fixtures/mcp_connection_server.py"


def test_sdk_output_validation_errors_do_not_expose_private_native_instances():
    class InvalidOutput:
        async def call_tool(self, name, arguments):
            raise RuntimeError("Invalid structured content: private-native-payload")

    with pytest.raises(MCPConnectionError, match="invalid result") as failure:
        asyncio.run(RemoteSession(InvalidOutput(), None).call("private_tool"))
    assert "private-native-payload" not in str(failure.value)


def stdio(**changes):
    return StdioConfig(command=sys.executable, args=[str(SERVER)], **changes)


def assert_process_gone(pid):
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_stdio_pagination_resources_and_error_redaction():
    async def scenario():
        manager = SessionManager()
        async with manager.open("fixture", stdio(), {}) as remote:
            assert {tool.name for tool in await remote.tools()} == {
                "echo",
                "wait_forever",
                "reject",
            }
            assert [str(item.uri) for item in await remote.resources()] == [
                "test://catalog"
            ]
            assert len(await remote.templates()) == 1
            assert await remote.read("test://items/example") == {"name": "example"}
            assert await remote.read("test://catalog") == {
                "skills": [{"id": "fixture-skill"}]
            }
            result = await remote.call("echo", {"value": "actual transport"})
            assert result["value"] == "actual transport"
            with pytest.raises(MCPConnectionError) as failure:
                await remote.call("reject")
            assert "fixture-private-secret" not in str(failure.value)
            pid = result["pid"]
        assert not manager.active
        assert_process_gone(pid)

    asyncio.run(scenario())


def test_cancellation_waits_for_process_cleanup():
    async def scenario():
        manager = SessionManager()
        entered = asyncio.Event()
        pids = []

        async def run():
            async with manager.open("fixture", stdio(), {}) as remote:
                pids.append((await remote.call("echo", {"value": "started"}))["pid"])
                entered.set()
                await remote.call("wait_forever")

        task = asyncio.create_task(run())
        ready = asyncio.create_task(entered.wait())
        done, _ = await asyncio.wait(
            [task, ready], timeout=10, return_when=asyncio.FIRST_COMPLETED
        )
        if task in done:
            ready.cancel()
            await task
        assert ready in done, "MCP fixture did not initialize"
        await manager.close("fixture")
        with pytest.raises(MCPConnectionError, match="cancelled"):
            await task
        assert not manager.active
        assert_process_gone(pids[0])

    asyncio.run(scenario())


def test_timeout_and_bad_launch_do_not_leave_sessions():
    async def scenario():
        manager = SessionManager()
        with pytest.raises(MCPConnectionError, match="failed|timeout"):
            async with manager.open(
                "missing", StdioConfig(command="/nonexistent-mcp-executable"), {}
            ):
                pytest.fail("Missing executable initialized")
        with pytest.raises(MCPConnectionError, match="failed|timeout"):
            async with manager.open("timeout", stdio(timeout_seconds=1), {}) as remote:
                await remote.call("wait_forever")
        assert not manager.active

    asyncio.run(scenario())


def test_request_timeout_does_not_expire_a_healthy_catalog_session():
    async def scenario():
        manager = SessionManager()
        async with manager.open(
            "multiple-reads", stdio(timeout_seconds=1), {}
        ) as remote:
            first = await remote.call("echo", {"value": "first page"})
            await anyio.sleep(1.1)
            second = await remote.call("echo", {"value": "later page"})
            assert first["value"] == "first page" and second["value"] == "later page"
            assert first["pid"] == second["pid"]
        assert not manager.active
        assert_process_gone(first["pid"])

    asyncio.run(scenario())


def test_scientific_request_timeout_can_exceed_short_connection_timeout():
    async def scenario():
        manager = SessionManager()
        async with manager.open(
            "scientific", stdio(timeout_seconds=1), {}, request_timeout_seconds=3
        ) as remote:
            pid = (await remote.call("echo", {"value": "started"}))["pid"]
            # The one-second connection setting must not abort a scientific call.
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(remote.call("wait_forever"), timeout=1.2)
        assert not manager.active
        assert_process_gone(pid)

    asyncio.run(scenario())


def test_catalog_diagnostics_survive_session_cleanup_and_private_errors_do_not():
    from mcp_connections.contracts import CatalogError

    async def scenario():
        manager = SessionManager()
        with pytest.raises(CatalogError, match="Missing required source schema"):
            async with manager.open("catalog", stdio(), {}):
                raise CatalogError("Missing required source schema")
        with pytest.raises(MCPConnectionError) as failure:
            async with manager.open("private", stdio(), {}):
                raise ValueError("fixture-private-token")
        assert "fixture-private-token" not in str(failure.value)
        assert not manager.active

    asyncio.run(scenario())


def test_full_catalog_discovery_reads_real_paginated_stdio_server():
    from mcp_connections.discovery import discover
    from mcp_catalog_fixture import contract

    async def scenario():
        manager = SessionManager()
        config = StdioConfig(command=sys.executable, args=[str(SERVER), "--catalog"])
        async with manager.open("catalog", config, {}) as remote:
            result = await discover(remote, "bioagents")
        assert result["workflows"][0]["contract"] == contract()
        assert result["skills"][0]["name"] == "analyze"
        assert len(result["assets"]) == 2
        assert (
            result["workflows"][0]["validation"]["runtime_bindings_verified"] is False
        )
        assert not manager.active

    asyncio.run(scenario())


@pytest.mark.parametrize("authorization", [None, "Bearer fixture-private-token"])
def test_streamable_http_real_session(authorization):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    process = subprocess.Popen(
        [
            sys.executable,
            str(SERVER),
            "--transport",
            "streamable-http",
            "--port",
            str(port),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={
            **os.environ,
            **({"MCP_FIXTURE_AUTHORIZATION": authorization} if authorization else {}),
        },
    )
    try:
        deadline = time.monotonic() + 10
        while True:
            try:
                httpx.get(f"http://127.0.0.1:{port}/mcp", timeout=0.2)
                break
            except httpx.TransportError:
                if process.poll() is not None or time.monotonic() >= deadline:
                    pytest.fail("HTTP fixture did not start")
                time.sleep(0.05)

        async def scenario():
            manager = SessionManager()
            config = HttpConfig(url=f"http://127.0.0.1:{port}/mcp")
            if authorization:
                with pytest.raises(MCPConnectionError) as failure:
                    async with manager.open("unauthenticated", config, {}):
                        pytest.fail("Unauthenticated session initialized")
                assert authorization not in str(failure.value)
                assert not manager.active
            async with manager.open(
                "http",
                config,
                {"Authorization": authorization} if authorization else {},
            ) as remote:
                assert len(await remote.tools()) == 3
                assert (await remote.call("echo", {"value": "http"}))["value"] == "http"
            assert not manager.active

        asyncio.run(scenario())
    finally:
        process.terminate()
        process.wait(timeout=10)


def test_content_decode_uses_structured_values_or_multiple_text_blocks():
    def text(value):
        return types.TextContent(type="text", text=value)

    assert json_content(
        types.CallToolResult(content=[text('{"answer":'), text("42}")])
    ) == {"answer": 42}
    assert json_content(
        types.CallToolResult(
            content=[text("fallback")], structuredContent={"value": True}
        )
    ) == {"value": True}
    with pytest.raises(MCPConnectionError, match="invalid JSON"):
        json_content(types.CallToolResult(content=[text("invalid")]))
    native = {"ok": True, "workflows": []}
    import json

    assert (
        json_content(
            types.CallToolResult(
                content=[text(json.dumps(native))], structuredContent={"result": native}
            )
        )
        == native
    )
    domain = {"result": {"value": 42}}
    assert (
        json_content(
            types.CallToolResult(
                content=[text(json.dumps(domain))], structuredContent=domain
            )
        )
        == domain
    )
    assert (
        json_content(
            types.CallToolResult(
                content=[text(json.dumps(domain))], structuredContent={"result": domain}
            )
        )
        == domain
    )
