# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""The real chat HTTP boundary enforces checkboxes and persists turn revisions."""

import asyncio
import json
import sys
from uuid import UUID, uuid4

import asyncpg
import auth
import litellm
import pytest
from starlette.testclient import TestClient

from modules.ai_models import encrypt_api_key
from test_mcp_connection_api import application, setup_owners, wait_for_sync, SERVER


def saved_chat_id(response):
    assert response.status_code == 200, response.text
    events = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]
    return next(
        event["value"]["id"] for event in events if event.get("name") == "chat_saved"
    )


def body(model_id, text, *, chat_id=None, sources=None):
    config = {
        "aiModelId": str(model_id),
        "enabledTools": ["planner", "package_capability"],
    }
    if chat_id:
        config["chatId"] = chat_id
    if sources is not None:
        config["packageSources"] = sources
    return {
        "threadId": str(uuid4()),
        "runId": str(uuid4()),
        "messages": [{"id": str(uuid4()), "role": "user", "content": text}],
        "state": {},
        "tools": [],
        "context": [],
        "forwardedProps": config,
    }


@pytest.mark.parametrize("executable", [False, True])
def test_chat_checkboxes_gate_model_calls_and_restore_saved_availability(
    postgres_url, monkeypatch, executable, tmp_path
):
    tokens = setup_owners(postgres_url, monkeypatch)
    model_id = uuid4()

    async def setup():
        connection = await asyncpg.connect(postgres_url)
        try:
            owner = await connection.fetchval(
                "SELECT id FROM users ORDER BY created_at LIMIT 1"
            )
            await connection.execute(
                """INSERT INTO ai_models(id,user_id,name,provider,model_id,encrypted_api_key)
                VALUES($1,$2,'Fixture','openai','fixture',$3)""",
                model_id,
                owner,
                encrypt_api_key("fixture-key"),
            )
        finally:
            await connection.close()

    asyncio.run(setup())
    forced = {
        "name": "planner",
        "arguments": {"command_text": "Use an unchecked package"},
    }
    tool_outputs = []

    async def completion(**arguments):
        if not arguments.get("stream"):
            return {"choices": [{"message": {"content": "Package availability"}}]}

        async def stream():
            if arguments["messages"][-1]["role"] == "tool":
                tool_outputs.append(json.loads(arguments["messages"][-1]["content"]))
                yield {"choices": [{"delta": {"content": "Finished."}}]}
            else:
                yield {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call-fixture",
                                        "function": {
                                            "name": forced["name"],
                                            "arguments": json.dumps(
                                                forced["arguments"]
                                            ),
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                }

        return stream()

    monkeypatch.setattr(litellm, "acompletion", completion)
    with TestClient(application()) as client:
        client.cookies.set(auth.SESSION_COOKIE, tokens[0])
        response = client.post(
            "/api/chat", json=body(model_id, "Ordinary chat", sources=[])
        )
        chat_id = saved_chat_id(response)
        assert "Tool is not enabled" in tool_outputs[-1]["error"]
        chat_url = "/api/chats/" + chat_id
        assert client.get(chat_url).json()["package_sources"] == []
        assert client.get(chat_url + "/packages").json() == {"sources": []}

        created = client.post(
            "/api/mcp-connections",
            json={
                "name": "Research",
                "adapter": "bioagents",
                "config": {
                    "transport": "stdio",
                    "command": sys.executable,
                    "args": [
                        str(SERVER),
                        "--executable" if executable else "--catalog",
                    ],
                },
                "credentials": {
                    "MCP_FIXTURE_CALL_LEDGER": str(tmp_path / "calls.jsonl")
                },
            },
        )
        connection_url = "/api/mcp-connections/" + created.json()["id"]
        ready = wait_for_sync(client, connection_url)
        assert ready["sync_state"] == "ready", ready
        catalog = client.get(connection_url + "/catalog").json()["inventory"]
        source = catalog["source_id"]
        skill = catalog["skills"][0]
        forced.update(
            name="package_capability",
            arguments={
                "action": "activate",
                "source_id": source,
                "item_id": skill["id"],
            },
        )
        # A forged model tool call still cannot activate an unchecked source.
        assert (
            client.post(
                "/api/chat",
                json=body(model_id, "Try unchecked capability", chat_id=chat_id),
            ).status_code
            == 200
        )
        assert "not enabled" in tool_outputs[-1]["error"]
        assert "instructions" not in tool_outputs[-1]

        assert client.put(
            chat_url + "/packages", json={"sources": [source]}
        ).json() == {"sources": [source]}
        assert client.get(chat_url).json()["package_sources"] == [source]
        response = client.post(
            "/api/chat",
            json=body(model_id, "Activate checked capability", chat_id=chat_id),
        )
        assert saved_chat_id(response) == chat_id
        assert tool_outputs[-1]["instructions"] == skill["instructions"]
        assert tool_outputs[-1]["execution_performed"] is False

        async def turns():
            connection = await asyncpg.connect(postgres_url)
            try:
                return [
                    json.loads(row["sources"])
                    for row in await connection.fetch(
                        "SELECT sources FROM chat_source_turns WHERE chat_id=$1 ORDER BY created_at",
                        UUID(chat_id),
                    )
                ]
            finally:
                await connection.close()

        history = asyncio.run(turns())
        assert len(history) == 3
        assert history[:2] == [[], []]
        assert history[-1][0]["revision_id"] == ready["revision_id"]
        if executable:
            workflow = catalog["workflows"][0]
            forced.update(
                arguments={
                    "action": "invoke",
                    "source_id": source,
                    "item_id": workflow["id"],
                    "inputs": {"request": {"text": "chat request"}},
                }
            )
            response = client.post(
                "/api/chat",
                json=body(model_id, "Run the checked workflow", chat_id=chat_id),
            )
            assert saved_chat_id(response) == chat_id
            assert tool_outputs[-1]["state"] == "completed", tool_outputs[-1]
            assert tool_outputs[-1]["result"]["outputs"] == {
                "candidate": {"text": "chat request reviewed"}
            }
            assert len((tmp_path / "calls.jsonl").read_text().splitlines()) == 1
            history = asyncio.run(turns())
        assert client.put(chat_url + "/packages", json={"sources": []}).json() == {
            "sources": []
        }
        assert asyncio.run(turns()) == history
        if executable:
            response = client.post(
                "/api/chat",
                json=body(model_id, "Try invoking after unchecking", chat_id=chat_id),
            )
            assert saved_chat_id(response) == chat_id
            assert "not enabled" in tool_outputs[-1]["error"]
            assert len((tmp_path / "calls.jsonl").read_text().splitlines()) == 1
        assert (
            client.put(
                chat_url + "/packages", json={"sources": ["mcp:" + str(uuid4())]}
            ).status_code
            == 409
        )
        client.cookies.set(auth.SESSION_COOKIE, tokens[1])
        assert client.get(chat_url + "/packages").status_code == 404
        assert (
            client.put(chat_url + "/packages", json={"sources": []}).status_code == 404
        )
