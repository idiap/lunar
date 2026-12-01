# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""The companion reader exports only declared immutable bytes, never executes."""

import base64
import hashlib
import json

import pytest

from scripts.mcp_agent_assets import AssetCatalog


def test_snapshot_closes_resources_and_schemas_and_is_immutable(tmp_path):
    skill = tmp_path / "skills/example/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("Instructions")
    (skill.parent / "native.py").write_text(
        "raise RuntimeError('not executable during discovery')"
    )
    (skill.parent / "figure.bin").write_bytes(b"\x00\xff")
    schema = skill.parent / "request.json"
    schema.write_text(json.dumps({"$ref": "../../schemas/packet.json"}))
    (tmp_path / "schemas").mkdir()
    (tmp_path / "schemas/packet.json").write_text('{"type":"object"}')
    workflow = skill.parent / "workflow.yaml"
    workflow.write_text("schema_version: workflow-skill/v1")
    contract = {
        "types": {"Request": {"schema": "request.json"}},
        "provenance": {"sources": [{"path": "skills/example/native.py"}]},
    }
    reader = AssetCatalog(
        tmp_path, skills=[skill], workflows=[workflow], contracts=[(workflow, contract)]
    )
    entries = reader.list()["entries"]
    assert {item["path"] for item in entries} == {
        "skills/example/SKILL.md",
        "skills/example/native.py",
        "skills/example/figure.bin",
        "skills/example/request.json",
        "schemas/packet.json",
        "skills/example/workflow.yaml",
    }
    assert (
        next(item["kind"] for item in entries if item["path"].endswith("workflow.yaml"))
        == "workflow"
    )
    assert (
        reader.read("skills/example/native.py")["sha256"]
        == hashlib.sha256((skill.parent / "native.py").read_bytes()).hexdigest()
    )
    binary = reader.read("skills/example/figure.bin")
    assert (
        binary["encoding"] == "base64"
        and base64.b64decode(binary["content"]) == b"\x00\xff"
    )
    skill.write_text("Changed after snapshot")
    assert reader.read("skills/example/SKILL.md")["content"] == "Instructions"
    with pytest.raises(ValueError, match="not declared"):
        reader.read("unlisted.txt")


def test_manifest_paginates_every_asset_without_duplicates(tmp_path):
    skill = tmp_path / "example/SKILL.md"
    skill.parent.mkdir()
    skill.write_text("Instructions")
    for index in range(150):
        (skill.parent / (str(index) + ".txt")).write_text(str(index))
    reader = AssetCatalog(tmp_path, skills=[skill], workflows=[])
    first = reader.list()
    assert len(first["entries"]) == 100
    second = reader.list(first["next_cursor"])
    assert len(second["entries"]) == 51 and second["next_cursor"] is None
    assert len({item["path"] for item in first["entries"] + second["entries"]}) == 151
    with pytest.raises(ValueError):
        reader.list("not-a-cursor")


def test_reader_rejects_secret_files_schema_escape_and_symlink_escape(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".env").write_text("TOKEN=private")
    with pytest.raises(ValueError, match="Credential"):
        AssetCatalog(root, skills=[], workflows=[], source_files=[".env"])
    outside = tmp_path / "outside.txt"
    outside.write_text("private")
    (root / "escape.txt").symlink_to(outside)
    with pytest.raises(ValueError, match="symlink escapes"):
        AssetCatalog(root, skills=[], workflows=[], source_files=["escape.txt"])
    (root / "guide.md").symlink_to(root / ".env")
    with pytest.raises(ValueError, match="Credential"):
        AssetCatalog(root, skills=[], workflows=[], source_files=["guide.md"])
    (root / "schema.json").write_text('{"$ref":"../outside.json"}')
    with pytest.raises(ValueError, match="reference escapes"):
        AssetCatalog(root, skills=[], workflows=[], schema_files=["schema.json"])
    for path in ("../outside.txt", "./file", "a//file", ".git/config"):
        with pytest.raises(ValueError):
            AssetCatalog(root, skills=[], workflows=[], source_files=[path])
