#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Configure and start Lunar with Docker Compose: uv run start.py."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

from scripts.configure_local_env import configure_local_env


def main() -> int:
    root = Path(__file__).resolve().parent
    if shutil.which("docker") is None:
        print(
            "Docker is required. Install and start Docker, then retry.", file=sys.stderr
        )
        return 1

    for command, message in (
        (
            ["docker", "compose", "version"],
            "Docker Compose is required. Install the Compose plugin, then retry.",
        ),
        (
            ["docker", "info"],
            "Docker is not running or is inaccessible. Start Docker, then retry.",
        ),
    ):
        result = subprocess.run(
            command, cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        if result.returncode:
            print(message, file=sys.stderr)
            return 1

    try:
        configure_local_env(root)
        compose = [
            "docker",
            "compose",
            "--env-file",
            "app/.env",
            "-f",
            "app/docker-compose.yml",
        ]
        subprocess.run([*compose, "config", "--quiet"], cwd=root, check=True)
        # Build from committed Git objects when a local locked PRISM revision is used.
        prism_repository = os.environ.get("LUNAR_PRISM_REPOSITORY", "")
        if not prism_repository and (root.parent / "prism/.git").is_dir():
            prism_repository = str((root.parent / "prism").resolve())
        if prism_repository:
            print(
                f"Building with the locked PRISM revision from {prism_repository}",
                flush=True,
            )
            for target in ("backend", "worker"):
                subprocess.run(
                    [
                        sys.executable,
                        "scripts/build_local_prism_images.py",
                        "--target",
                        target,
                        "--prism-repository",
                        prism_repository,
                        "--compose-env-file",
                        "app/.env",
                    ],
                    cwd=root,
                    check=True,
                )
            subprocess.run([*compose, "build", "frontend"], cwd=root, check=True)
            subprocess.run(
                [*compose, "up", "-d", "--no-build", "--wait"], cwd=root, check=True
            )
        else:
            subprocess.run(
                [*compose, "up", "-d", "--build", "--wait"], cwd=root, check=True
            )
        subprocess.run([*compose, "ps"], cwd=root, check=True)
    except subprocess.CalledProcessError as error:
        return error.returncode
    except OSError as error:
        print(f"Unable to start Lunar: {error}", file=sys.stderr)
        return 1
    print(
        "\nLunar started. Default URL: http://localhost:8080 (unless PORT is configured)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
