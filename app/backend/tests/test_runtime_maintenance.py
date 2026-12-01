# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Disk cleanup protects retained runtimes, other installations, and active work."""

import asyncio
from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
from uuid import uuid4

import pytest

from domain_packages.storage import VersionStorage
from domain_packages.worker import maintenance, preparation
from domain_packages.worker.sandbox import WorkerUnavailable


@pytest.mark.parametrize("remaining", ["image-id", ""])
def test_runtime_removal_distinguishes_conflict_from_absent(monkeypatch, remaining):
    monkeypatch.setattr(
        preparation.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(
            returncode=1, stderr="image is referenced by a stopped container"
        ),
    )
    monkeypatch.setattr(
        preparation.subprocess, "check_output", lambda *a, **k: remaining
    )
    if remaining:
        with pytest.raises(WorkerUnavailable, match="stopped container"):
            preparation.remove_runtime_image(uuid4())
    else:
        preparation.remove_runtime_image(uuid4())


def test_unavailable_docker_is_not_reported_as_success(monkeypatch):
    monkeypatch.setattr(
        preparation.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(
            returncode=1, stderr="Cannot connect to the Docker daemon"
        ),
    )

    def offline(*args, **kwargs):
        raise subprocess.CalledProcessError(1, args[0])

    monkeypatch.setattr(preparation.subprocess, "check_output", offline)
    with pytest.raises(subprocess.CalledProcessError):
        preparation.remove_runtime_image(uuid4())


def test_image_inventory_rejects_foreign_legacy_and_mismatched_labels(
    tmp_path, monkeypatch
):
    storage = VersionStorage(tmp_path)
    scope = preparation.runtime_storage_scope(storage)
    versions = [uuid4() for _ in range(4)]
    tags = ["lunar-runtime-" + identity.hex + ":latest" for identity in versions]
    labels = [
        {
            "org.lunar.storage": scope,
            "org.lunar.role": "package-runtime",
            "org.lunar.version": str(identity),
        }
        for identity in versions
    ]
    labels[1]["org.lunar.storage"] = "another-installation"
    labels[2] = {}
    labels[3]["org.lunar.version"] = str(uuid4())

    def output(args, **kwargs):
        if args[2] == "ls":
            assert "label=org.lunar.storage=" + scope in args
            return "\n".join(tags + ["postgres:latest"])
        index = tags.index(args[-1])
        return json.dumps(
            [
                {
                    "Id": "sha256:" + "1" * 64,
                    "Config": {"Labels": labels[index]},
                    "Created": "2026-01-01T00:00:00.000000000Z",
                }
            ]
        )

    monkeypatch.setattr(maintenance.subprocess, "check_output", output)
    images = maintenance.runtime_images(storage)
    assert [image["version"] for image in images] == [versions[0]]


class Connection:
    def __init__(self, *, retained=(), locked=()):
        self.retained = set(retained)
        self.locked = set(locked)
        self.current = None
        self.unlocked = []

    async def fetchval(self, query, *args):
        if "pg_try_advisory_lock" in query:
            self.current = args[0]
            return args[0] not in self.locked
        assert "runtime_image=$2" in query and "state IN ('queued','running')" in query
        return args[0] in self.retained

    async def execute(self, query, key):
        assert "pg_advisory_unlock" in query
        self.unlocked.append(key)


@pytest.mark.parametrize("apply", [False, True])
def test_collection_protects_retained_busy_recent_and_container_images(
    monkeypatch, apply
):
    identities = [uuid4() for _ in range(6)]
    now = datetime.now(timezone.utc)
    images = [
        {
            "reference": "lunar-runtime-" + identity.hex + ":latest",
            "id": "sha256:" + str(index) * 64,
            "version": identity,
            "created": now - timedelta(days=2),
        }
        for index, identity in enumerate(identities)
    ]
    images[3]["created"] = now
    connection = Connection(
        retained=identities[:2], locked=[preparation.runtime_lock_key(identities[2])]
    )
    monkeypatch.setattr(maintenance, "runtime_images", lambda storage: images)
    removed = []

    def remove(args, **kwargs):
        assert "--force" not in args
        assert kwargs["check"] is True
        removed.append(args[-1])
        if args[-1] == images[4]["id"]:
            raise subprocess.CalledProcessError(1, args, stderr="container uses image")

    monkeypatch.setattr(maintenance.subprocess, "run", remove)
    result = asyncio.run(
        maintenance.collect_runtime_images(connection, None, apply=apply)
    )
    assert result["candidates"] == [images[4]["reference"], images[5]["reference"]]
    assert result["removed"] == ([images[5]["reference"]] if apply else [])
    assert result["failed"] == ([images[4]["reference"]] if apply else [])
    assert removed == ([images[4]["id"], images[5]["id"]] if apply else [])
    assert len(connection.unlocked) == 4


def test_runtime_build_labels_storage_ownership(tmp_path, monkeypatch):
    identity = uuid4()
    scope = preparation.runtime_storage_scope(VersionStorage(tmp_path))
    monkeypatch.setattr(preparation, "_image_id", lambda image: "sha256:" + "1" * 64)
    dockerfiles = []

    def run(args, **kwargs):
        if args[1] == "build":
            dockerfiles.append((Path(args[-1]) / "Dockerfile").read_text())
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(preparation.subprocess, "run", run)
    preparation.build_runtime(
        version_id=identity, base_image="base", requirements="", storage_scope=scope
    )
    assert f'org.lunar.storage="{scope}"' in dockerfiles[0]
    assert f'org.lunar.version="{identity}"' in dockerfiles[0]


def load_file(name, relative):
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).resolve().parents[3] / relative
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_e2e_cleanup_tries_every_version_and_surfaces_failure(monkeypatch):
    fixture = load_file("runtime_e2e_fixture", "tests/e2e/conftest.py")
    identities = [uuid4(), uuid4()]

    class Database:
        async def fetchval(self, query):
            return "package_versions"

        async def fetch(self, query):
            return [{"id": identity} for identity in identities]

    attempted = []

    def remove(identity):
        attempted.append(identity)
        if identity == identities[0]:
            raise WorkerUnavailable("engine offline")

    monkeypatch.setattr(preparation, "remove_runtime_image", remove)
    with pytest.raises(RuntimeError, match="engine offline"):
        asyncio.run(fixture.remove_database_runtime_images(Database()))
    assert attempted == identities


def test_operator_preview_does_not_remove_images_or_prune_cache(
    monkeypatch, tmp_path, capsys
):
    operator = load_file("runtime_cleanup_cli", "scripts/cleanup_runtime_images.py")
    connection = SimpleNamespace()

    async def close():
        pass

    connection.close = close

    async def connect(url):
        return connection

    async def collect(db, storage, *, apply):
        assert db is connection and storage.root == tmp_path
        assert apply is False
        return {"candidates": ["orphan"], "removed": [], "failed": []}

    def forbidden(*args, **kwargs):
        raise AssertionError("preview attempted a mutation")

    import asyncpg

    monkeypatch.setenv("DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(asyncpg, "connect", connect)
    monkeypatch.setattr(maintenance, "collect_runtime_images", collect)
    monkeypatch.setattr(operator.subprocess, "run", forbidden)
    assert operator.main(["--storage-root", str(tmp_path), "--prune-build-cache"]) == 0
    assert "--max-used-space 10GB" in capsys.readouterr().out


@pytest.mark.parametrize("budget", ["", "10GB"])
def test_recurring_cache_trim_requires_opt_in_and_runs_hourly(monkeypatch, budget):
    from domain_packages import routes

    clock = [0]
    ticks = []
    pruned = []

    async def recover():
        pass

    class Database:
        async def close(self):
            pass

    async def connect():
        return Database()

    async def collect(*args, **kwargs):
        ticks.append(clock[0])

    async def sleep(seconds):
        assert seconds == 300
        if len(ticks) == 3:
            raise asyncio.CancelledError
        clock[0] = [0, 300, 3601][len(ticks)]

    def prune(command, **kwargs):
        assert command == maintenance.build_cache_command("10GB")
        assert kwargs["check"] is True
        pruned.append(clock[0])

    monkeypatch.setenv("LUNAR_BUILD_CACHE_BUDGET", budget)
    monkeypatch.setattr(routes, "recover_package_deletions", recover)
    monkeypatch.setattr(routes, "connect", connect)
    monkeypatch.setattr(routes, "configured_storage", lambda: None)
    monkeypatch.setattr(maintenance, "collect_runtime_images", collect)
    monkeypatch.setattr(
        maintenance, "time", SimpleNamespace(monotonic=lambda: clock[0])
    )
    monkeypatch.setattr(maintenance.subprocess, "run", prune)
    monkeypatch.setattr(maintenance.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(maintenance.runtime_maintenance())
    assert ticks == [0, 300, 3601]
    assert pruned == ([0, 3601] if budget else [])


@pytest.mark.parametrize("budget", ["0", "0GB", "-5GB", "unlimited"])
def test_cache_budget_rejects_unbounded_values(budget):
    with pytest.raises(ValueError, match="positive size"):
        maintenance.build_cache_command(budget)
