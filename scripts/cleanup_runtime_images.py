# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Preview orphaned runtime cleanup; optionally apply it and trim build cache."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/backend"))


async def cleanup(args):
    import asyncpg
    from domain_packages.storage import VersionStorage
    from domain_packages.worker.maintenance import (
        build_cache_command,
        collect_runtime_images,
    )

    connection = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        result = await collect_runtime_images(
            connection, VersionStorage(args.storage_root.resolve()), apply=args.apply
        )
    finally:
        await connection.close()
    print(json.dumps(result, indent=2))
    if args.prune_build_cache:
        command = build_cache_command(args.cache_budget)
        if args.apply:
            subprocess.run(command, check=True, timeout=600)
        else:
            print("Build cache cleanup (selected builder, shared across projects):")
            print(" ".join(command))
    return 1 if result["failed"] else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--storage-root",
        type=Path,
        default=os.getenv("LUNAR_PACKAGE_STORAGE_ROOT"),
        help="unique package root for the DATABASE_URL installation",
    )
    parser.add_argument(
        "--apply", action="store_true", help="perform the previewed cleanup"
    )
    parser.add_argument(
        "--prune-build-cache",
        action="store_true",
        help="also trim the selected Docker builder's cache (shared across projects)",
    )
    parser.add_argument("--cache-budget", default="10GB")
    args = parser.parse_args(argv)
    if not os.getenv("DATABASE_URL") or args.storage_root is None:
        parser.error(
            "set DATABASE_URL and LUNAR_PACKAGE_STORAGE_ROOT (or --storage-root)"
        )
    if args.prune_build_cache:
        from domain_packages.worker.maintenance import build_cache_command

        try:
            build_cache_command(args.cache_budget)
        except ValueError as exc:
            parser.error(str(exc))
    return asyncio.run(cleanup(args))


if __name__ == "__main__":
    raise SystemExit(main())
