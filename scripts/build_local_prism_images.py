# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Build local Lunar images with the declared PRISM Git dependency available.

With a local repository, Docker receives a bare clone and Git rewrites the
declared URL to that clone. uv still installs uv.lock's exact revision. Without
an override, remote URLs are fetched normally.
"""

import argparse
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import tomllib
from urllib.parse import unquote, urlparse


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=["worker", "backend"], required=True)
    parser.add_argument("--prism-repository", type=Path)
    parser.add_argument("--compose-env-file", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    sources = tomllib.loads((root / "pyproject.toml").read_text())["tool"]["uv"][
        "sources"
    ]
    source = sources["prism-runtime"]
    uri = urlparse(source["git"])
    repository = Path(unquote(uri.path)) if uri.scheme == "file" else None
    if args.prism_repository is not None:
        repository = args.prism_repository.resolve()
    tag = f"lunar-{args.target}:local"
    if args.compose_env_file is not None:
        config = json.loads(
            subprocess.check_output(
                [
                    "docker",
                    "compose",
                    "--env-file",
                    str(args.compose_env_file),
                    "-f",
                    str(root / "app/docker-compose.yml"),
                    "config",
                    "--format",
                    "json",
                ],
                text=True,
            )
        )
        backend = config["services"]["backend"]
        tag = (
            backend["image"]
            if args.target == "backend"
            else backend["environment"]["LUNAR_WORKER_IMAGE"]
        )
    worker = root / "app/backend/domain_packages/worker"
    with tempfile.TemporaryDirectory(prefix="lunar-local-prism-") as raw:
        context = Path(raw)
        if repository is not None:
            # Resolve only the declared revision; never build uncommitted changes.
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repository),
                    "cat-file",
                    "-e",
                    f"{source['rev']}^{{commit}}",
                ],
                check=True,
            )
            subprocess.run(
                [
                    "git",
                    "clone",
                    "--bare",
                    "--no-hardlinks",
                    str(repository),
                    str(context / "local-prism.git"),
                ],
                check=True,
            )
        for name in ("pyproject.toml", "uv.lock"):
            shutil.copyfile(root / name, context / name)
        dockerfile = (
            worker / "Dockerfile.base"
            if args.target == "worker"
            else root / "app/backend/Dockerfile"
        ).read_text()
        if repository is not None:
            container_repository = (
                str(repository) if uri.scheme == "file" else "/opt/lunar-prism.git"
            )
            dockerfile = dockerfile.replace(
                "COPY pyproject.toml uv.lock",
                f"COPY local-prism.git {container_repository}\nCOPY pyproject.toml uv.lock",
                1,
            )
            # Rewrite transport only: uv still verifies the locked commit.
            transport = (
                "RUN git config --global protocol.file.allow always && "
                f"git config --global {shlex.quote('url.file://' + container_repository + '.insteadOf')} "
                f"{shlex.quote(source['git'])}\n"
            )
            dockerfile = dockerfile.replace(
                "COPY pyproject.toml uv.lock",
                transport + "COPY pyproject.toml uv.lock",
                1,
            )
        if args.target == "worker":
            dockerfile += "\nCOPY main.py prism_engine.py /opt/lunar-worker/\n"
            shutil.copyfile(worker / "main.py", context / "main.py")
            shutil.copyfile(worker / "prism.py", context / "prism_engine.py")
            dockerfile += 'LABEL org.lunar.role="worker-runtime"\n'
        else:
            shutil.copytree(
                root / "app/backend",
                context / "app/backend",
                ignore=shutil.ignore_patterns("__pycache__"),
            )
        (context / "Dockerfile").write_text(dockerfile)
        subprocess.run(
            ["docker", "build", "--tag", tag, str(context)],
            check=True,
        )


if __name__ == "__main__":
    main()
