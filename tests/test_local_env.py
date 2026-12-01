# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""First-run setup preserves persistent credentials across subsequent starts."""

import base64
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

import start
from scripts.configure_local_env import configure_local_env

ROOT = Path(__file__).resolve().parents[1]


def test_start_creates_private_settings_and_preserves_them(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "scripts").mkdir()
    for name in ("start.py", "app/.env.example", "scripts/configure_local_env.py"):
        shutil.copyfile(ROOT / name, tmp_path / name)
    # Exercise startup without building images or launching real services.
    commands = tmp_path / "commands"
    docker = tmp_path / "docker"
    docker.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$COMMAND_LOG"\n')
    docker.chmod(0o755)
    environment = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "COMMAND_LOG": str(commands),
        "LUNAR_PRISM_REPOSITORY": "",
        "UV_CACHE_DIR": str(tmp_path / "uv-cache"),
        "UV_PYTHON": sys.executable,
        "UV_PYTHON_DOWNLOADS": "never",
    }
    subprocess.run(
        [shutil.which("uv"), "run", "--offline", "start.py"],
        cwd=tmp_path,
        env=environment,
        check=True,
    )

    config = tmp_path / "app/.env"
    original = config.read_bytes()
    values = dict(
        line.split("=", 1)
        for line in original.decode().splitlines()
        if line and not line.startswith("#")
    )
    assert config.stat().st_mode & 0o777 == 0o600
    assert len(base64.urlsafe_b64decode(values["ENCRYPTION_KEY"])) == 32
    assert len(bytes.fromhex(values["AUTH_SECRET"])) == 32
    assert len(bytes.fromhex(values["POSTGRES_PASSWORD"])) == 24
    assert values["DATABASE_URL"] == (
        f"postgresql://reports:{values['POSTGRES_PASSWORD']}@db:5432/reports"
    )
    assert values["BYPASS_VERIFICATION"] == "true"
    assert values["LUNAR_PACKAGE_STORAGE_ROOT"] == str(tmp_path / "var/packages")
    assert (tmp_path / "var/packages").is_dir()
    assert "compose --env-file app/.env -f app/docker-compose.yml up" in (
        commands.read_text()
    )

    subprocess.run(
        [shutil.which("uv"), "run", "--offline", "start.py"],
        cwd=tmp_path,
        env=environment,
        check=True,
    )
    assert config.read_bytes() == original


def test_existing_custom_configuration_needs_no_template(tmp_path):
    (tmp_path / "app").mkdir()
    config = tmp_path / "app/.env"
    original = "AUTH_SECRET=custom\nBYPASS_VERIFICATION=false\n"
    config.write_text(original)
    assert configure_local_env(tmp_path) is False
    assert config.read_text() == original
    assert not (tmp_path / "var").exists()


@pytest.mark.parametrize("failed_command", ["version", "info", "config"])
def test_start_stops_on_docker_failure(tmp_path, monkeypatch, failed_command):
    monkeypatch.setattr(start, "__file__", str(tmp_path / "start.py"))
    monkeypatch.setattr(start.shutil, "which", lambda _: "/fake/docker")
    (tmp_path / "app").mkdir()
    config = tmp_path / "app/.env"
    config.write_text("AUTH_SECRET=existing\n")
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        status = 1 if failed_command in command else 0
        if status and kwargs.get("check"):
            raise subprocess.CalledProcessError(status, command)
        return subprocess.CompletedProcess(command, status)

    monkeypatch.setattr(start.subprocess, "run", run)
    assert start.main() == 1
    assert not any("up" in command for command in commands)
    assert config.read_text() == "AUTH_SECRET=existing\n"


@pytest.mark.parametrize("explicit", [False, True])
def test_start_builds_local_prism_with_uv_interpreter(tmp_path, monkeypatch, explicit):
    root = tmp_path / "lunar"
    (root / "app").mkdir(parents=True)
    (root / "app/.env").write_text("AUTH_SECRET=existing\n")
    prism = tmp_path / ("custom-prism" if explicit else "prism")
    (prism / ".git").mkdir(parents=True)
    monkeypatch.setenv("LUNAR_PRISM_REPOSITORY", str(prism) if explicit else "")
    monkeypatch.setattr(start, "__file__", str(root / "start.py"))
    monkeypatch.setattr(start.shutil, "which", lambda _: "/fake/docker")
    commands = []

    def run(command, **kwargs):
        assert kwargs["cwd"] == root
        commands.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(start.subprocess, "run", run)
    assert start.main() == 0
    builds = [command for command in commands if command[0] == sys.executable]
    assert [command[3] for command in builds] == ["backend", "worker"]
    assert all(command[5] == str(prism) for command in builds)
    up = next(command for command in commands if "up" in command)
    assert up[-4:] == ["up", "-d", "--no-build", "--wait"]
