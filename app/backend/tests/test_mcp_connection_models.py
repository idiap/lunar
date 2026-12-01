# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Configuration rejects malformed transports and preserves source identities."""

import pytest
from pydantic import ValidationError
from mcp_connections.models import ConnectionCreate, StdioConfig, item_id, source_id


def definition(**changes):
    return {
        "name": "Research",
        "adapter": "bioagents",
        "config": {"transport": "stdio", "command": "python", "args": ["server.py"]},
        **changes,
    }


def test_stdio_uses_argument_array_and_separate_credentials():
    value = ConnectionCreate.model_validate(
        definition(credentials={"TOKEN": "private"})
    )
    assert isinstance(value.config, StdioConfig)
    assert value.config.args == ["server.py"]
    assert "private" not in value.config.model_dump_json()
    assert value.credentials == {"TOKEN": "private"}


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "   "},
        {"adapter": "unknown"},
        {"config": {"transport": "stdio", "command": ""}},
        {"config": {"transport": "stdio", "command": "python", "args": "server.py"}},
        {
            "config": {
                "transport": "stdio",
                "command": "python",
                "env": {"SECRET": "value"},
            }
        },
        {"config": {"transport": "streamable-http", "url": "file:///tmp/server"}},
        {
            "config": {
                "transport": "streamable-http",
                "url": "http://user:secret@localhost/mcp",
            }
        },
        {
            "config": {
                "transport": "streamable-http",
                "url": "http://localhost/mcp?token=secret",
            }
        },
        {"credentials": {"Authorization": "Bearer secret\r\ninjected"}},
        {"user_id": "foreign-owner"},
    ],
)
def test_invalid_configuration_is_rejected(changes):
    with pytest.raises(ValidationError):
        ConnectionCreate.model_validate(definition(**changes))


def test_qualified_identity_does_not_collapse_native_names():
    first, second = source_id("mcp", "one"), source_id("package", "one")
    assert item_id(first, "same-name") != item_id(second, "same-name")
    assert item_id(first, "native-name") != item_id(first, "native_name")
    assert item_id(first, "a:b") != item_id(first + ":a", "b")
