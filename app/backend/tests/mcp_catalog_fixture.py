# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Small workflow-skill/v1 source snapshot shared by MCP ingestion tests."""

import hashlib
import json
from copy import deepcopy

SKILL = """---
name: analyze
description: Analyze a supplied text request.
metadata:
  domain: fixture
---
Read the request and return a candidate. Preserve its validation status.
"""
SKILL_PATH = "skills/analyze/SKILL.md"
WORKFLOW_PATH = "skills/analyze/workflow.yaml"


def switch_contract(document=None, *, reference="inputs.request.text"):
    document = deepcopy(contract() if document is None else document)

    def body(text):
        return {
            "kind": "sequence",
            "steps": [
                {
                    "id": "analyze",
                    "kind": "call",
                    "operation": "analyze",
                    "arguments": {"request": {"literal": {"text": text}}},
                }
            ],
            "outputs": {
                "candidate": {
                    "type": "Packet",
                    "value": {"ref": "steps.analyze.outputs.candidate"},
                }
            },
        }

    first = {"eq": [{"ref": reference}, {"literal": "first"}]}
    document["flow"] = {
        "kind": "switch",
        "cases": [
            {"id": "first", "when": first, "body": body("first")},
            {
                "id": "second",
                "when": {
                    "any": [first, {"eq": [{"ref": reference}, {"literal": "second"}]}]
                },
                "body": body("second"),
            },
        ],
        "default": body("fallback"),
        "outputs": {
            "candidate": {
                "type": "Packet",
                "value": {"ref": "selected.outputs.candidate"},
            }
        },
    }
    document["outputs"]["candidate"]["value"] = {"ref": "flow.outputs.candidate"}
    return document


def asset(path, text):
    return {
        "path": path,
        "content": text,
        "sha256": hashlib.sha256(text.encode()).hexdigest(),
        "encoding": "text",
    }


def contract():
    return {
        "schema_version": "workflow-skill/v1",
        "namespace": "fixture",
        "id": "analyze_workflow",
        "version": "1.0.0",
        "kind": "workflow",
        "description": "Analyze a request through its source-bound operation.",
        "aliases": ["native-analyze"],
        "lifecycle": "draft",
        "activation": {"mode": "explicit", "prerequisites": []},
        "types": {
            "Packet": {
                "schema": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                    "additionalProperties": False,
                }
            }
        },
        "inputs": {"request": {"type": "Packet", "required": True}},
        "outputs": {
            "candidate": {
                "type": "Packet",
                "value": {"ref": "steps.analyze.outputs.candidate"},
            }
        },
        "operations": {
            "analyze": {
                "inputs": {"request": {"type": "Packet"}},
                "outputs": {"candidate": {"type": "Packet"}},
                "execution": {
                    "mode": "specification_only",
                    "reason": "No runtime binding supplied.",
                },
            }
        },
        "flow": {
            "kind": "sequence",
            "steps": [
                {
                    "id": "analyze",
                    "kind": "call",
                    "operation": "analyze",
                    "arguments": {"request": {"ref": "inputs.request"}},
                }
            ],
        },
        "policy": {
            "effects": {
                "filesystem": {"read": [], "write": []},
                "network": [],
                "external_write": [],
            },
            "authority": {"allowed": ["produce_candidate"], "forbidden": ["approve"]},
            "limits": {"wall_time_seconds": 30, "max_operation_calls": 2},
            "failure": {
                "default": "fail",
                "retry": {"max_attempts": 1, "retryable_codes": []},
            },
            "resume": {"mode": "none", "require_matching_definition_and_inputs": True},
        },
        "observability": {
            "receipts": "required",
            "artifact_digests": "sha256",
            "provenance": "required",
            "events": [],
        },
        "provenance": {
            "coverage": "interface_only",
            "sources": [
                {
                    "path": SKILL_PATH,
                    "digest": "sha256:" + hashlib.sha256(SKILL.encode()).hexdigest(),
                }
            ],
            "gaps": ["Fixture does not supply a runtime binding."],
        },
        "extensions": {},
    }


def snapshot(document=None):
    return [
        asset(SKILL_PATH, SKILL),
        asset(WORKFLOW_PATH, json.dumps(document or contract())),
    ]
