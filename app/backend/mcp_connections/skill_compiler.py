# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Compile instruction skills into checked PRISM Skill[String] artifacts.

The task is the conversational request. A skill artifact supplies instructions,
not authority to execute bundled scripts. Workflow bindings are compiled and
authorized separately using their declared typed interfaces.
"""

import hashlib
import json
from pathlib import PurePosixPath

from prism.language import parse_source, check, elaborate, compile as compile_program

from .contracts import asset_bytes, skill_document, CatalogError
from .models import item_id
from .repository import canonical_json


def compile_skill(source_id, instruction_asset, assets):
    payload = asset_bytes(instruction_asset)
    skill = skill_document(instruction_asset["path"], payload)
    if not skill["instructions"].strip():
        raise CatalogError(
            "A skill must contain instructions: " + instruction_asset["path"]
        )
    qualified = item_id(source_id, skill["native_id"])
    declaration = "skill_" + hashlib.sha256(qualified.encode()).hexdigest()[:24]
    resources = []
    directory = PurePosixPath(skill["source_path"]).parent
    for asset in sorted(assets, key=lambda item: item["path"]):
        path = PurePosixPath(asset["path"])
        if path == PurePosixPath(skill["source_path"]) or not path.is_relative_to(
            directory
        ):
            continue
        asset_bytes(asset)
        resources.append(
            {
                **asset,
                "path": str(path.relative_to(directory)),
                "posture": "reference_only",
            }
        )
    arguments = [
        qualified,
        skill["frontmatter"].get("metadata", {}).get("version", "unversioned"),
        skill["name"],
        skill["description"],
        skill["instructions"],
        canonical_json(resources),
    ]
    text = (
        "# Generated from an owned MCP Agent Skills snapshot.\n"
        "# Source metadata: "
        + canonical_json(skill["frontmatter"])
        + "\n"
        + declaration
        + ": Skill[String] = skill_artifact[String]("
        + ", ".join(json.dumps(value, ensure_ascii=True) for value in arguments)
        + ")\n\ndef main() -> Skill[String]:\n    return "
        + declaration
        + "\n"
    )
    program = compile_program(
        elaborate(check(parse_source(text, path=declaration + ".prism")))
    )
    return {
        **skill,
        "id": qualified,
        "source_id": source_id,
        "prism_source": text,
        "prism_declaration": declaration,
        "prism_source_hash": program.source_hash,
        "conversion_status": "converted",
        "invocation_posture": "instructions",
        "source_sha256": instruction_asset["sha256"],
        "source_mapping": {
            "path": skill["source_path"],
            "declaration": declaration,
            "preserved": ["metadata", "instructions", "resources"],
            "script_execution_authorized": False,
        },
    }
