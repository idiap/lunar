# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Architecture inventory and separate publication for the eight-stage pipeline."""

import json

import pytest

from scripts import normalize_mechformer_workflows as runner
from scripts import normalize_project_workflow as harness


@pytest.fixture
def architecture(tmp_path):
    project = tmp_path / "mechformer"
    manifest = project / runner.CATALOG
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        json.dumps(
            {
                "composition_root": "mechformer.entrypoint.run_pipeline",
                "stages": [{"name": name} for name in runner.STAGES],
            }
        )
    )
    source = project / "src/mechformer/entrypoint.py"
    source.parent.mkdir(parents=True)
    source.write_text("def run_pipeline(): pass\n")
    graph = manifest.parent / "graphs/stage-flow.svg"
    graph.parent.mkdir()
    graph.write_text("<svg/>")
    return project.resolve(), manifest


def test_inventory_is_one_pipeline_and_does_not_write_native_files(architecture):
    project, manifest = architecture
    before = manifest.read_bytes()
    rows = runner.inventory(project, manifest)
    assert len(rows) == 1
    assert rows[0]["id"] == runner.WORKFLOW_ID
    assert rows[0]["stages"] == list(runner.STAGES)
    target, catalog, identity, seed, native = runner.architecture_target(
        project, manifest
    )
    assert native == manifest
    assert target.parent == project / "catalog/workflows/normalized"
    assert seed["workflows"][0]["id"] == identity["id"]
    assert not target.exists() and not catalog.exists()
    assert manifest.read_bytes() == before


def test_reordered_or_missing_stages_are_rejected(architecture):
    project, manifest = architecture
    data = json.loads(manifest.read_text())
    data["stages"] = list(reversed(data["stages"]))
    manifest.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="eight expected stages"):
        runner.inventory(project, manifest)


def test_output_symlink_cannot_escape_project(architecture, tmp_path):
    project, manifest = architecture
    outside = tmp_path / "outside"
    outside.mkdir()
    (project / "catalog").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="escapes project"):
        runner.architecture_target(project, manifest)


def test_catalog_conflict_does_not_replace_existing_workflow(architecture):
    project, manifest = architecture
    _, catalog, _, _, _ = runner.architecture_target(project, manifest)
    catalog.parent.mkdir(parents=True)
    payload = json.dumps(
        {"workflows": [{"id": runner.WORKFLOW_ID, "path": "other.yaml"}]}
    )
    catalog.write_text(payload)
    with pytest.raises(ValueError, match="catalog conflicts"):
        runner.architecture_target(project, manifest)
    assert catalog.read_text() == payload


def test_new_descriptor_install_and_rollback_leave_architecture_intact(
    architecture, tmp_path
):
    project, manifest = architecture
    before = manifest.read_bytes()
    target, catalog, identity, seed, _ = runner.architecture_target(project, manifest)
    candidate = tmp_path / "candidate.yaml"
    candidate.write_text(
        json.dumps(
            {
                **identity,
                "description": "Eight-stage design pipeline",
                "provenance": {"coverage": "partial", "sources": []},
                "operations": {},
            }
        )
    )
    backups = tmp_path / "backups"
    backups.mkdir()
    harness.install(target, None, candidate, catalog, None, backups, catalog_seed=seed)
    assert json.loads(catalog.read_text())["workflows"][0][
        "descriptor_digest"
    ] == harness.sha(candidate.read_bytes())
    harness.restore(target, None)
    harness.restore(catalog, None)
    assert not target.exists() and not catalog.exists()
    assert manifest.read_bytes() == before
