# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Real local MCP protocol fixture; no scientific workflows or provider calls."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp import types
from starlette.responses import JSONResponse

parser = argparse.ArgumentParser()
parser.add_argument(
    "--transport", choices=["stdio", "streamable-http"], default="stdio"
)
parser.add_argument("--port", type=int, default=8765)
parser.add_argument("--catalog", action="store_true")
parser.add_argument("--executable", action="store_true")
parser.add_argument("--schema-files", action="store_true")
arguments = parser.parse_args()

server = FastMCP(
    "lunar-mcp-test",
    host="127.0.0.1",
    port=arguments.port,
    stateless_http=True,
    json_response=True,
)


class FixtureAuthMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        expected = os.environ.get("MCP_FIXTURE_AUTHORIZATION")
        headers = dict(scope.get("headers", []))
        if (
            scope["type"] == "http"
            and expected
            and headers.get(b"authorization") != expected.encode()
        ):
            return await JSONResponse(
                {"error": "Authentication required"}, status_code=401
            )(scope, receive, send)
        return await self.app(scope, receive, send)


@server.tool()
def echo(value: str) -> dict:
    return {"value": value, "pid": os.getpid()}


@server.tool()
async def wait_forever() -> dict:
    await asyncio.Event().wait()
    return {}


@server.tool()
def reject() -> dict:
    raise ValueError("fixture-private-secret")


@server.resource("test://catalog")
def catalog() -> str:
    return json.dumps({"skills": [{"id": "fixture-skill"}]})


@server.resource("test://items/{name}")
def item(name: str) -> str:
    return json.dumps({"name": name})


@server._mcp_server.list_tools()
async def paginated_tools(request: types.ListToolsRequest) -> types.ListToolsResult:
    tools = await server.list_tools()
    cursor = request.params.cursor if request and request.params else None
    return types.ListToolsResult(
        tools=tools[1:] if cursor else tools[:1],
        nextCursor=None if cursor else "second-page",
    )


if arguments.catalog or arguments.executable:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from mcp_catalog_fixture import SKILL_PATH, WORKFLOW_PATH, asset, contract, snapshot

    source_contract = contract()
    if arguments.executable:
        source_contract["lifecycle"] = "active"
        source_contract["operations"]["analyze"]["execution"] = {
            "mode": "deterministic",
            "binding": {
                "adapter": "mcp.tool",
                "kind": "tool",
                "target": "analyze_packet",
                "operation": "analyze_packet",
            },
        }

        @server.tool(
            annotations=types.ToolAnnotations(readOnlyHint=True, destructiveHint=False)
        )
        async def analyze_packet(request: dict) -> dict:
            ledger = os.environ.get("MCP_FIXTURE_CALL_LEDGER")
            if ledger:
                with open(ledger, "a") as stream:
                    stream.write(json.dumps(request) + "\n")
            if request["text"] == "native-failure":
                raise ValueError("fixture-private-secret")
            if request["text"] == "invalid-output":
                return {"candidate": {"text": 123}}
            if request["text"] == "wait":
                await asyncio.Event().wait()
            return {"candidate": {"text": request["text"] + " reviewed"}}

        @server.tool(
            annotations=types.ToolAnnotations(readOnlyHint=True, destructiveHint=False)
        )
        def optional_packet(request: dict, support: Any = "native-default") -> dict:
            ledger = os.environ.get("MCP_FIXTURE_CALL_LEDGER")
            if ledger:
                with open(ledger, "a") as stream:
                    stream.write(
                        json.dumps({"request": request, "support": support}) + "\n"
                    )
            text = (
                "null"
                if support is None
                else support if isinstance(support, str) else support["text"]
            )
            return {"candidate": {"text": text}}

        @server.tool(
            annotations=types.ToolAnnotations(readOnlyHint=True, destructiveHint=False)
        )
        def optional_result(request: dict) -> dict:
            if request["text"] == "missing":
                return {}
            return {
                "candidate": (
                    None if request["text"] == "null" else {"text": request["text"]}
                )
            }

        @server.tool(
            annotations=types.ToolAnnotations(readOnlyHint=True, destructiveHint=False)
        )
        def false_result(request: dict) -> dict:
            return {"ok": False}

        @server.tool(
            annotations=types.ToolAnnotations(readOnlyHint=True, destructiveHint=False)
        )
        def analyze_pair(request: dict, support: dict) -> dict:
            return {
                "candidate": {
                    "text": request["text"] + " checked against " + support["text"]
                },
                "support": support,
            }

    extra_assets = []
    if arguments.schema_files:
        packet = source_contract["types"]["Packet"]["schema"]
        packet["properties"]["text"] = {"$ref": "text.json"}
        packet["$anchor"] = "Packet"
        source_contract["types"]["Packet"]["schema"] = "schemas/packet.json#Packet"
        extra_assets = [
            asset("skills/analyze/schemas/packet.json", json.dumps(packet)),
            asset(
                "skills/analyze/schemas/text.json",
                json.dumps({"type": "string", "minLength": 2}),
            ),
        ]
    catalog_assets = {
        item["path"]: item for item in snapshot(source_contract) + extra_assets
    }

    @server.tool()
    def list_agent_assets(cursor: str | None = None) -> dict:
        failure_file = os.environ.get("MCP_FIXTURE_FAILURE_FILE")
        if failure_file and Path(failure_file).exists():
            raise ValueError("Fixture discovery is unavailable")
        paths = sorted(catalog_assets)
        index = int(cursor) if cursor else 0
        path = paths[index]
        return {
            "schema_version": "agent-skills.mcp-assets/v1",
            "entries": [
                {
                    "path": path,
                    "sha256": catalog_assets[path]["sha256"],
                    "kind": (
                        "skill"
                        if path == SKILL_PATH
                        else "workflow" if path == WORKFLOW_PATH else "asset"
                    ),
                }
            ],
            "next_cursor": str(index + 1) if index + 1 < len(paths) else None,
        }

    @server.tool()
    def read_agent_asset(path: str) -> dict:
        return catalog_assets[path]

    @server.tool()
    def list_workflow_contracts() -> dict:
        document = source_contract
        return {
            "schema_version": "bioagents.workflow-skill-projection/v1",
            "workflow_count": 1,
            "workflows": [
                {key: document[key] for key in ("namespace", "id", "version")}
            ],
            "execution_performed": False,
            "runtime_bindings_verified": False,
        }

    @server.tool()
    def get_workflow_contract(workflow: str, namespace: str, version: str) -> dict:
        document = source_contract
        if (namespace, workflow, version) != tuple(
            document[key] for key in ("namespace", "id", "version")
        ):
            raise ValueError("Unknown fixture workflow")
        return {
            "contract": document,
            "execution_performed": False,
            "runtime_bindings_verified": False,
        }

    @server.tool()
    def list_skills() -> dict:
        return {
            "skill_count": 1,
            "skills": [{"name": "analyze", "skill_md_path": SKILL_PATH}],
        }


if __name__ == "__main__":
    if arguments.transport == "streamable-http":
        import uvicorn

        app = server.streamable_http_app()
        app.add_middleware(FixtureAuthMiddleware)
        uvicorn.run(app, host="127.0.0.1", port=arguments.port)
    else:
        server.run(transport=arguments.transport)
