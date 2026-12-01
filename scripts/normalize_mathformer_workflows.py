#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Normalize every Mathformer catalog workflow and checkpoint each result."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
CATALOG = Path(
    "skills/control/workflow-contract-validator/references/"
    "normalized-workflows/catalog.json"
)


def now():
    return datetime.now(timezone.utc).isoformat()


def checkpoint(path, results):
    results["updated_at"] = now()
    results["counts"] = dict(Counter(row["status"] for row in results["workflows"]))
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")
    temporary.replace(path)


def inventory(project, catalog):
    """Freeze the canonical catalog once; aliases are not separate workflows."""
    rows = json.loads(catalog.read_text())["workflows"]
    if not rows:
        raise ValueError("catalog has no workflows")
    workflows, ids, paths = [], set(), set()
    for row in rows:
        identifier = row["id"]
        target = (catalog.parent / row["path"]).resolve()
        if not target.is_relative_to(project) or not target.is_file():
            raise ValueError(f"invalid workflow path for {identifier}: {target}")
        if identifier in ids or target in paths:
            raise ValueError(f"duplicate workflow ID or path: {identifier}")
        ids.add(identifier)
        paths.add(target)
        workflows.append(
            {
                "id": identifier,
                "path": str(target.relative_to(project)),
                "category": row.get("category"),
                "status": "pending",
                "attempts": [],
            }
        )
    return workflows


def execute(args):
    project = args.project.resolve()
    catalog = (project / args.catalog).resolve()
    if not catalog.is_relative_to(project):
        raise ValueError("catalog must be inside the project")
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
    identity = {"project": str(project), "catalog": str(catalog), "options": options}
    if args.resume:
        results = json.loads(ledger.read_text())
        if any(results.get(key) != value for key, value in identity.items()):
            raise ValueError(
                "resume requires the original project, catalog, and options"
            )
    else:
        # Never overwrite an earlier batch or its child logs.
        run_dir.mkdir(parents=True, exist_ok=False)
        results = {
            "schema_version": 1,
            **identity,
            "started_at": now(),
            "workflows": inventory(project, catalog),
        }
    selected = None
    if args.workflow_list:
        identifiers = json.loads(args.workflow_list.read_text())
        if not isinstance(identifiers, list) or not all(
            isinstance(identifier, str) for identifier in identifiers
        ):
            raise ValueError("workflow-list must be a JSON array of workflow IDs")
        selected = set(identifiers)
        unknown = selected - {row["id"] for row in results["workflows"]}
        if unknown:
            raise ValueError(f"unknown workflow IDs: {sorted(unknown)}")
    results.pop("finished_at", None)
    checkpoint(ledger, results)
    total = len(results["workflows"])
    for index, row in enumerate(results["workflows"], start=1):
        if selected is not None and row["id"] not in selected:
            continue
        if args.unfinished_only and row["status"] not in ("running", "interrupted"):
            continue
        if args.pending_only and row["status"] != "pending":
            continue
        if row["status"] == "succeeded":
            continue
        if args.skip_failed and any(
            attempt["status"] == "failed" for attempt in row["attempts"]
        ):
            continue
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
                and result is not None
                and (
                    result.get("status") == expected
                    and result.get("workflow") == row["id"]
                    and (
                        args.dry_run
                        or (result.get("fixture_verification") or {}).get("passed")
                        is True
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
    parser.add_argument("--project", type=Path, default=ROOT.parent / "mathformer")
    parser.add_argument("--catalog", type=Path, default=CATALOG)
    parser.add_argument(
        "--run-dir",
        type=Path,
        default=ROOT
        / "artifacts/mathformer-normalization"
        / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"),
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="retry unfinished/failed entries in --run-dir",
    )
    parser.add_argument("--codex", default="codex")
    parser.add_argument(
        "--workflow-list", type=Path, help="JSON array of workflow IDs to include"
    )
    parser.add_argument(
        "--unfinished-only",
        action="store_true",
        help="retry only entries saved as running or interrupted",
    )
    parser.add_argument(
        "--pending-only",
        action="store_true",
        help="run only entries whose saved status is pending",
    )
    parser.add_argument(
        "--skip-failed",
        action="store_true",
        help="skip workflows with any recorded failed attempt when resuming",
    )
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
    if not 0 <= args.retries <= 2 or args.timeout < 1:
        parser.error("retries must be 0..2 and timeout must be positive")
    try:
        return execute(args)
    except (OSError, ValueError, KeyError) as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
