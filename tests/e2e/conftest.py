# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Explicit disposable PostgreSQL and real worker prerequisites for E0/E1."""

import asyncio
import os
from pathlib import Path
from urllib.parse import urlparse

import pytest


async def remove_database_runtime_images(connection):
    """Clean known test versions before their identities disappear in a reset."""
    from domain_packages.worker.preparation import remove_runtime_image

    if not await connection.fetchval("SELECT to_regclass('public.package_versions')"):
        return
    versions = await connection.fetch("""SELECT id FROM package_versions
        WHERE runtime_state <> 'unprepared' OR runtime_image IS NOT NULL""")
    failures = []
    for row in versions:
        try:
            await asyncio.to_thread(remove_runtime_image, row["id"])
        except Exception as exc:
            failures.append(f"{row['id']}: {exc}")
    if failures:
        # Preserve the database's IDs so a later test run can retry the cleanup.
        raise RuntimeError("Test runtime cleanup failed: " + "; ".join(failures))


@pytest.fixture
def e2e_database_url(monkeypatch):
    url = os.getenv("LUNAR_E2E_DATABASE_URL", "")
    if not url or not urlparse(url).path.lower().endswith("_e2e_test"):
        pytest.fail(
            "E2E requires an explicit disposable LUNAR_E2E_DATABASE_URL ending in _e2e_test"
        )
    monkeypatch.setenv("DATABASE_URL", url)
    import asyncpg
    from alembic import command
    from alembic.config import Config
    import schema

    monkeypatch.setattr(schema, "DATABASE_URL", url)

    async def reset():
        connection = await asyncpg.connect(url)
        try:
            await remove_database_runtime_images(connection)
            await connection.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
        finally:
            await connection.close()

    asyncio.run(reset())
    backend = Path(__file__).resolve().parents[2] / "app/backend"
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "migrations"))
    command.upgrade(config, "head")
    asyncio.run(schema.ensure_schema())
    try:
        yield url
    finally:

        async def cleanup():
            connection = await asyncpg.connect(url)
            try:
                await remove_database_runtime_images(connection)
            finally:
                await connection.close()

        asyncio.run(cleanup())


@pytest.fixture(scope="session")
def worker_image():
    reference = os.environ.get("LUNAR_WORKER_IMAGE", "")
    if not reference:
        pytest.fail(
            "E0 requires LUNAR_WORKER_IMAGE naming the built host-owned runner image"
        )
    from domain_packages.worker.preparation import _image_id

    return _image_id(reference)
