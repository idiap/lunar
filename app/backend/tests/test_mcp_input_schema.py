# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Browser schemas retain exact local constraints and need no external retrieval."""

import json

import pytest
from jsonschema import Draft202012Validator

from mcp_connections.contracts import workflow_documents
from mcp_connections.input_schema import input_schema
from mcp_catalog_fixture import contract, snapshot, asset, WORKFLOW_PATH


def test_inline_inputs_keep_required_optional_and_literal_annotation_data():
    document = contract()
    document["inputs"]["extra"] = {
        "type": "Packet",
        "required": False,
    }
    document["types"]["Packet"]["schema"]["description"] = "Evidence input"
    document["types"]["Packet"]["schema"]["properties"]["$anchor"] = {"type": "string"}
    document["types"]["Packet"]["schema"]["default"] = {
        "text": "example",
        "$anchor": "literal data",
    }
    assets = snapshot(document)
    workflow = workflow_documents([WORKFLOW_PATH], assets)[0]
    bundled = input_schema(workflow, assets)
    assert bundled["required"] == ["request"]
    assert bundled["properties"]["extra"]["description"] == "Evidence input"
    assert "$anchor" in bundled["properties"]["request"]["properties"]
    assert bundled["properties"]["request"]["default"]["$anchor"] == "literal data"
    validate = Draft202012Validator(bundled)
    assert validate.is_valid({"request": {"text": "hello"}})
    assert not validate.is_valid({"request": {"text": 3}})
    assert not validate.is_valid({"request": {"text": "hello"}, "unknown": True})
    assert input_schema(workflow, assets) == bundled


def test_transitive_pointer_anchor_and_recursive_refs_remain_local_and_valid():
    document = contract()
    document["types"]["Packet"]["schema"] = "schemas/request.json#Packet"
    request = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://source.invalid/request.json",
        "$defs": {
            "packet": {
                "$anchor": "Packet",
                "type": "object",
                "properties": {
                    "text": {"$ref": "shared.json#/$defs/text"},
                    "next": {"$ref": "#Packet"},
                },
                "required": ["text"],
                "additionalProperties": False,
            },
        },
    }
    shared = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$defs": {"text": {"type": "string", "minLength": 2}},
    }
    assets = snapshot(document) + [
        asset("skills/analyze/schemas/request.json", json.dumps(request)),
        asset("skills/analyze/schemas/shared.json", json.dumps(shared)),
    ]
    workflow = workflow_documents([WORKFLOW_PATH], assets)[0]
    bundled = input_schema(workflow, assets)
    assert "file:" not in json.dumps(bundled)
    assert "source.invalid" not in json.dumps(bundled)
    assert "#Packet" not in json.dumps(bundled)
    assert len(bundled["$defs"]) == 2
    validate = Draft202012Validator(bundled)
    assert validate.is_valid({"request": {"text": "ok", "next": {"text": "child"}}})
    assert not validate.is_valid({"request": {"text": "x"}})
    assert not validate.is_valid({"request": {"text": "ok", "next": {"text": 1}}})
    assert input_schema(workflow, assets) == bundled


def test_missing_received_schema_has_a_safe_form_error():
    document = contract()
    document["types"]["Packet"]["schema"] = "schemas/missing.json"
    with pytest.raises(ValueError, match="could not be bundled") as error:
        input_schema(
            {"source_path": WORKFLOW_PATH, "contract": document}, snapshot(document)
        )
    assert "lunar-mcp-input-" not in str(error.value)
