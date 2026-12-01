#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Normalize every indexed Ruler workflow and checkpoint each result."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import time

import yaml

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = Path(".ruler/workflow-contracts/registry.yaml")
DEFAULT_PROJECT = ROOT.parents[1] / "lunar/ruler"


def now():
    return datetime.now(timezone.utc).isoformat()


def checkpoint(path, results):
    results["updated_at"] = now()
    results["counts"] = dict(Counter(row["status"] for row in results["workflows"]))
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")
    temporary.replace(path)


def inventory(project, registry):
    """Freeze the canonical index, including native and procedural workflows."""
    index = yaml.safe_load(registry.read_text())
    if index.get("schema_version") != "ruler-workflow-contract-index/v1":
        raise ValueError("unsupported Ruler workflow index")
    rows = index.get("contracts")
    if not isinstance(rows, list) or not rows:
        raise ValueError("registry has no workflow contracts")
    workflows, identities, paths = [], set(), set()
    for row in rows:
        identity = {key: row[key] for key in ("namespace", "id", "version")}
        target = (project / row["descriptor"]).resolve()
        if not target.is_relative_to(project) or not target.is_file():
            raise ValueError(f"invalid workflow path for {identity['id']}: {target}")
        key = tuple(identity.values())
        if key in identities or target in paths:
            raise ValueError(f"duplicate workflow identity or path: {identity['id']}")
        document = yaml.safe_load(target.read_text())
        if any(document.get(key) != value for key, value in identity.items()):
            raise ValueError(f"workflow identity differs from registry: {target}")
        identities.add(key)
        paths.add(target)
        workflows.append(
            {
                **identity,
                "path": str(target.relative_to(project)),
                "owner": row.get("owner"),
                "status": "pending",
                "attempts": [],
            }
        )
    return workflows


def execute(args):
    project = args.project.resolve()
    registry = (project / args.registry).resolve()
    if not registry.is_relative_to(project):
        raise ValueError("registry must be inside the project")
    run_dir = args.run_dir.resolve()
    ledger = run_dir / "results.json"
    options = {
        "codex": args.codex,
        "model": args.model,
        "ignore_user_config": args.ignore_user_config,
        "retries": args.retries,
        "timeout": args.timeout,
        "dry_run": args.dry_run,
    }
    identity = {"project": str(project), "registry": str(registry), "options": options}
    if args.resume:
        results = json.loads(ledger.read_text())
        original_options = results.get("options", {})
        if any(
            results.get(key) != identity[key] for key in ("project", "registry")
        ) or {k: v for k, v in original_options.items() if k != "timeout"} != {
            k: v for k, v in options.items() if k != "timeout"
        }:
            raise ValueError(
                "resume requires the original project, registry, and options except timeout"
            )
        results.setdefault("resumptions", []).append(
            {
                "started_at": now(),
                "previous_options": original_options,
                "options": options,
                "skip_failed": args.skip_failed,
            }
        )
        results["options"] = options
    else:
        # Never overwrite an earlier batch or its child logs.
        workflows = inventory(project, registry)
        run_dir.mkdir(parents=True, exist_ok=False)
        results = {
            "schema_version": 1,
            **identity,
            "started_at": now(),
            "workflows": workflows,
        }
    results.pop("finished_at", None)
    checkpoint(ledger, results)
    total = len(results["workflows"])
    for index, row in enumerate(results["workflows"], start=1):
        if row["status"] == "succeeded":
            continue
        if args.skip_failed and row["status"] == "failed":
            continue
        if row["status"] == "running" and row["attempts"]:
            row["attempts"][-1].update(
                status="interrupted",
                error="Previous runner stopped before checkpointing",
            )
        attempt_dir = run_dir / f"{index:04d}" / f"attempt-{len(row['attempts']) + 1}"
        attempt_dir.mkdir(parents=True)
        child_dir = attempt_dir / "harness"
        command = [
            sys.executable,
            str(ROOT / "scripts/normalize_project_workflow.py"),
            "--project",
            str(project),
            "--workflow",
            row["path"],
            "--run-dir",
            str(child_dir),
            "--codex",
            args.codex,
            "--retries",
            str(args.retries),
            "--timeout",
            str(args.timeout),
        ]
        if args.model:
            command.extend(["--model", args.model])
        if args.ignore_user_config:
            command.append("--ignore-user-config")
        if args.dry_run:
            command.append("--dry-run")
        attempt = {
            "started_at": now(),
            "command": command,
            "log": str(attempt_dir / "harness.log"),
            "result_file": str(child_dir / "result.json"),
            "status": "running",
        }
        row["attempts"].append(attempt)
        row["status"] = "running"
        checkpoint(ledger, results)
        print(f"[{index}/{total}] {row['id']}", flush=True)
        started = time.monotonic()
        interrupted = False
        try:
            with Path(attempt["log"]).open("w") as log:
                process = subprocess.run(
                    command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=False
                )
            attempt["returncode"] = process.returncode
            result = (
                json.loads(Path(attempt["result_file"]).read_text())
                if Path(attempt["result_file"]).is_file()
                else None
            )
            attempt["result"] = result
            expected = "validated" if args.dry_run else "replaced"
            succeeded = (
                process.returncode == 0
                and isinstance(result, dict)
                and (
                    result.get("status") == expected
                    and result.get("workflow") == row["id"]
                    and (
                        args.dry_run
                        or (
                            isinstance(result.get("fixture_verification"), dict)
                            and result["fixture_verification"].get("passed") is True
                        )
                    )
                )
            )
            attempt["status"] = "succeeded" if succeeded else "failed"
            if not succeeded:
                attempt["error"] = (
                    "Harness failed or returned no matching successful result; see log"
                )
        except KeyboardInterrupt:
            attempt["status"] = "interrupted"
            interrupted = True
        except (OSError, ValueError) as exc:
            attempt["status"] = "failed"
            attempt["error"] = f"{type(exc).__name__}: {exc}"
        attempt["finished_at"] = now()
        attempt["duration_seconds"] = round(time.monotonic() - started, 3)
        row["status"] = attempt["status"]
        checkpoint(ledger, results)
        print(f"  {row['status']}: {attempt['log']}", flush=True)
        if interrupted:
            return 130
    results["finished_at"] = now()
    checkpoint(ledger, results)
    print(f"Results: {ledger}\n{json.dumps(results['counts'])}", flush=True)
    return 0 if all(row["status"] == "succeeded" for row in results["workflows"]) else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=DEFAULT_PROJECT)
    parser.add_argument("--registry", type=Path, default=REGISTRY)
    parser.add_argument(
        "--run-dir",
        type=Path,
        default=ROOT
        / "artifacts/ruler-normalization"
        / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"),
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="retry unfinished/failed entries in --run-dir",
    )
    parser.add_argument(
        "--skip-failed",
        action="store_true",
        help="with --resume, process only pending/interrupted entries",
    )
    parser.add_argument("--codex", default="codex")
    parser.add_argument("--model")
    parser.add_argument("--ignore-user-config", action="store_true")
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument(
        "--timeout", type=int, default=600, help="seconds per Codex call or fixture run"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="generate/validate only; still calls Codex",
    )
    args = parser.parse_args(argv)
    if args.skip_failed and not args.resume:
        parser.error("--skip-failed requires --resume")
    if not 0 <= args.retries <= 2 or args.timeout < 1:
        parser.error("retries must be 0..2 and timeout must be positive")
    try:
        return execute(args)
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
