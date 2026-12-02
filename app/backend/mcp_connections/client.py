# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Task-owned, bounded outbound MCP sessions with explicit cancellation."""

import json
import os
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import timedelta

import anyio
import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from .models import StdioConfig, HttpConfig


class MCPConnectionError(ValueError):
    """A public, credential-free connection failure."""


class MCPSessionCancelled(MCPConnectionError):
    """A managed session was deliberately stopped, rather than failing natively."""


def json_content(result):
    """Accept structured results or one JSON value spread over text blocks."""
    if getattr(result, "isError", False):
        raise MCPConnectionError("The MCP server rejected the operation")
    structured = getattr(result, "structuredContent", None)
    if structured is not None and not (
        isinstance(structured, dict) and set(structured) == {"result"}
    ):
        return structured
    blocks = getattr(result, "content", None)
    if blocks is None:
        blocks = getattr(result, "contents", [])
    parts = []
    for block in blocks:
        if hasattr(block, "text"):
            parts.append(block.text)
        else:
            if structured is not None:
                return structured
            raise MCPConnectionError(
                "Expected a JSON text response from the MCP server"
            )
    try:
        legacy = json.loads("".join(parts))
    except ValueError:
        if structured is not None:
            return structured
        raise MCPConnectionError("The MCP server returned invalid JSON") from None
    if structured is not None:
        # Older FastMCP versions wrap annotated Dict/List results in a synthetic
        # `result` property while their legacy text contains the actual value.
        # Compare both representations so a genuine domain `result` field is
        # preserved rather than indiscriminately unwrapped.
        if (
            isinstance(structured, dict)
            and set(structured) == {"result"}
            and structured["result"] == legacy
        ):
            return legacy
        return structured
    return legacy


class RemoteSession:
    def __init__(self, session, initialized):
        self.session = session
        self.initialized = initialized

    async def _list(self, method, field):
        entries, cursor, seen = [], None, set()
        while True:
            result = await method(cursor=cursor)
            entries.extend(getattr(result, field))
            cursor = result.nextCursor
            if not cursor:
                return entries
            if cursor in seen:
                raise MCPConnectionError("The MCP server repeated a pagination cursor")
            seen.add(cursor)

    async def tools(self):
        if self.initialized.capabilities.tools is None:
            return []
        return await self._list(self.session.list_tools, "tools")

    async def resources(self):
        if self.initialized.capabilities.resources is None:
            return []
        return await self._list(self.session.list_resources, "resources")

    async def templates(self):
        if self.initialized.capabilities.resources is None:
            return []
        return await self._list(
            self.session.list_resource_templates, "resourceTemplates"
        )

    async def read(self, uri):
        return json_content(await self.session.read_resource(uri))

    async def call(self, name, arguments=None):
        try:
            # The SDK validates structuredContent against the advertised output
            # schema before json_content removes a synthetic FastMCP envelope.
            result = await self.session.call_tool(name, arguments or {})
        except Exception:
            # SDK validation errors include the rejected instance. Keep private
            # native values out of diagnostics and retain a rejected run receipt.
            raise MCPConnectionError(
                "The MCP tool call failed or returned an invalid result"
            ) from None
        return json_content(result)


class SessionManager:
    """Scopes stay in their creating task; deletion cancels and awaits cleanup."""

    def __init__(self):
        self.active = {}

    @asynccontextmanager
    async def open(self, key, config, credentials, *, request_timeout_seconds=None):
        finished = anyio.Event()
        body_error = None
        with anyio.CancelScope() as scope:
            scopes = self.active.setdefault(key, {})
            scopes[scope] = finished
            try:
                with anyio.fail_after(config.timeout_seconds) as initialization_timeout:
                    async with AsyncExitStack() as stack:
                        if isinstance(config, StdioConfig):
                            # Protocol diagnostics can contain server secrets. They are
                            # not forwarded to the web process's logs or HTTP responses.
                            errlog = stack.enter_context(open(os.devnull, "w"))
                            streams = await stack.enter_async_context(
                                stdio_client(
                                    StdioServerParameters(
                                        command=config.command,
                                        args=config.args,
                                        cwd=config.cwd,
                                        env=credentials,
                                    ),
                                    errlog=errlog,
                                )
                            )
                        elif isinstance(config, HttpConfig):
                            http = await stack.enter_async_context(
                                httpx.AsyncClient(
                                    headers=credentials,
                                    timeout=httpx.Timeout(
                                        config.timeout_seconds,
                                        read=request_timeout_seconds
                                        or config.timeout_seconds,
                                    ),
                                    follow_redirects=False,
                                )
                            )
                            streams = await stack.enter_async_context(
                                streamable_http_client(config.url, http_client=http)
                            )
                        else:
                            raise MCPConnectionError("Unsupported MCP transport")
                        session = await stack.enter_async_context(
                            ClientSession(
                                streams[0],
                                streams[1],
                                read_timeout_seconds=timedelta(
                                    seconds=request_timeout_seconds
                                    or config.timeout_seconds
                                ),
                            )
                        )
                        initialized = await session.initialize()
                        # Individual requests keep their SDK/read timeout. A
                        # healthy paginated catalog may take longer in total.
                        initialization_timeout.deadline = float("inf")
                        try:
                            yield RemoteSession(session, initialized)
                        except MCPConnectionError as error:
                            body_error = error
                            raise
            except MCPConnectionError:
                raise
            except Exception:
                if body_error is not None:
                    raise body_error from None
                # Do not reflect remote exceptions, headers, or process arguments.
                raise MCPConnectionError(
                    "MCP session failed or exceeded its timeout"
                ) from None
            finally:
                scopes.pop(scope, None)
                if not scopes:
                    self.active.pop(key, None)
                finished.set()
        if scope.cancel_called:
            raise MCPSessionCancelled("MCP session was cancelled")

    async def close(self, key):
        scopes = list(self.active.get(key, {}).items())
        for scope, _ in scopes:
            scope.cancel()
        for _, finished in scopes:
            await finished.wait()

    async def shutdown(self):
        for key in list(self.active):
            await self.close(key)


sessions = SessionManager()
