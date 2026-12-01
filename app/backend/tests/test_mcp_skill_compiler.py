# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Actual PRISM skill compilation and runtime preserve source-bound content."""

import json

from prism.language import parse_source, check, elaborate, compile as compile_program
from prism.runtime import FakeEffectHandler, run

from mcp_connections.skill_compiler import compile_skill
from mcp_catalog_fixture import SKILL, SKILL_PATH, asset


def test_skill_artifact_compiles_and_returns_exact_instructions_and_resources():
    instructions = asset(SKILL_PATH, SKILL)
    reference = asset(
        "skills/analyze/references/guide.md",
        "Interpret candidates with their source status.",
    )
    script = asset(
        "skills/analyze/scripts/native.py",
        "raise RuntimeError('must never execute during import')",
    )
    result = compile_skill("mcp:first", instructions, [instructions, reference, script])
    executable = compile_program(elaborate(check(parse_source(result["prism_source"]))))
    output = run(executable, handler=FakeEffectHandler())
    assert output.status == "accepted"
    assert output.result.skill_id == result["id"]
    assert output.result.instructions == result["instructions"]
    resources = json.loads(output.result.resources)
    assert [item["path"] for item in resources] == [
        "references/guide.md",
        "scripts/native.py",
    ]
    assert all(item["posture"] == "reference_only" for item in resources)
    assert result["source_mapping"]["script_execution_authorized"] is False
    assert not output.effect_records.get("records")


def test_conversion_is_deterministic_and_same_named_skills_remain_distinct():
    instructions = asset(SKILL_PATH, SKILL)
    first = compile_skill("mcp:first", instructions, [instructions])
    repeat = compile_skill("mcp:first", instructions, [instructions])
    other = compile_skill("mcp:second", instructions, [instructions])
    assert first == repeat
    assert first["id"] != other["id"]
    assert first["prism_declaration"] != other["prism_declaration"]
    assert first["frontmatter"] == other["frontmatter"]
