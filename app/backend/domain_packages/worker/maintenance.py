# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Collect this installation's orphaned runtimes without pruning other projects."""

import asyncio
from contextlib import suppress
from datetime import datetime, timedelta, timezone
import json
import logging
import os
import re
import subprocess
import time
from uuid import UUID

from .preparation import runtime_lock_key, runtime_storage_scope

LOGGER = logging.getLogger(__name__)
RUNTIME_TAG = re.compile(r"lunar-runtime-([0-9a-f]{32}):latest")


def build_cache_command(budget):
    """Opt-in trimming of the selected builder's shared cache, retaining recent use."""
    if not re.fullmatch(
        r"[1-9][0-9]*(?:\.[0-9]+)?(?:[kmgt]b|b)", budget, re.IGNORECASE
    ):
        raise ValueError("build cache budget requires a positive size such as 10GB")
    return [
        "docker",
        "buildx",
        "prune",
        "--all",
        "--force",
        "--max-used-space",
        budget,
        "--filter",
        "until=24h",
    ]


def runtime_images(storage):
    """List only images labelled for this package root; legacy images stay put."""
    scope = runtime_storage_scope(storage)
    references = subprocess.check_output(
        [
            "docker",
            "image",
            "ls",
            "--filter",
            "label=org.lunar.storage=" + scope,
            "--format",
            "{{.Repository}}:{{.Tag}}",
        ],
        text=True,
        timeout=30,
    ).splitlines()
    images = []
    for reference in sorted(set(references)):
        match = RUNTIME_TAG.fullmatch(reference)
        if match is None:
            continue
        details = json.loads(
            subprocess.check_output(
                ["docker", "image", "inspect", reference], text=True, timeout=15
            )
        )[0]
        labels = details["Config"].get("Labels") or {}
        version = UUID(hex=match[1])
        if (
            labels.get("org.lunar.storage") != scope
            or labels.get("org.lunar.role") != "package-runtime"
            or labels.get("org.lunar.version") != str(version)
        ):
            continue
        images.append(
            {
                "reference": reference,
                "id": details["Id"],
                "version": version,
                "created": datetime.fromisoformat(
                    details["Created"].replace("Z", "+00:00")
                ),
            }
        )
    return images


async def collect_runtime_images(connection, storage, *, apply=False, grace_hours=24):
    """Recheck database ownership under the preparation lock before any removal."""
    if grace_hours < 0:
        raise ValueError("runtime grace period must be nonnegative")
    cutoff = datetime.now(timezone.utc) - timedelta(hours=grace_hours)
    result = {"candidates": [], "removed": [], "failed": []}
    for image in await asyncio.to_thread(runtime_images, storage):
        if image["created"] > cutoff:
            continue
        key = runtime_lock_key(image["version"])
        if not await connection.fetchval("SELECT pg_try_advisory_lock($1)", key):
            continue
        try:
            retained = await connection.fetchval(
                """SELECT EXISTS(SELECT 1 FROM package_versions
                WHERE id=$1 OR runtime_image=$2) OR EXISTS(SELECT 1 FROM prism_runs
                WHERE version_id=$1 AND state IN ('queued','running'))""",
                image["version"],
                image["id"],
            )
            if retained:
                continue
            result["candidates"].append(image["reference"])
            if apply:
                # Remove the inspected immutable identity, never a tag that may
                # have moved. Without --force Docker also protects containers
                # and images carrying additional tags belonging to another user.
                removal = asyncio.create_task(
                    asyncio.to_thread(
                        subprocess.run,
                        ["docker", "image", "rm", image["id"]],
                        check=True,
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                )
                try:
                    await asyncio.shield(removal)
                except asyncio.CancelledError:
                    # Keep the preparation lock until the Docker call finishes.
                    with suppress(Exception):
                        await removal
                    raise
                result["removed"].append(image["reference"])
        except (subprocess.SubprocessError, OSError):
            LOGGER.exception("Runtime image cleanup failed for %s", image["reference"])
            result["failed"].append(image["reference"])
        finally:
            await connection.execute("SELECT pg_advisory_unlock($1)", key)
    return result


async def runtime_maintenance():
    """Retry durable deletions and collect scoped orphans every five minutes."""
    from ..routes import configured_storage, connect, recover_package_deletions

    next_cache_prune = 0
    while True:
        try:
            await recover_package_deletions()
            connection = await connect()
            try:
                await collect_runtime_images(
                    connection, configured_storage(), apply=True
                )
            finally:
                await connection.close()
            budget = os.getenv("LUNAR_BUILD_CACHE_BUDGET", "")
            if budget and time.monotonic() >= next_cache_prune:
                await asyncio.to_thread(
                    subprocess.run,
                    build_cache_command(budget),
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=300,
                )
                next_cache_prune = time.monotonic() + 3600
        except Exception:
            # Docker can be temporarily offline; retry without stopping the API.
            LOGGER.exception("Runtime maintenance failed; will retry in five minutes")
        await asyncio.sleep(300)
