# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Select canonical Causal Agents definitions without importing their runtime."""

import hashlib
import json
from pathlib import Path
import re

NORMALIZED = Path("catalog/workflows/normalized/catalog.json")


def inventory(project):
    project = project.resolve()
    rows, ids, aliases, normalized_ids = [], set(), set(), set()
    for path in sorted((project / "workflows").glob("*.json")):
        if not path.resolve().is_relative_to(project):
            raise ValueError("workflow source escapes the project")
        data = json.loads(path.read_text())
        identifier = data["workflow_id"]
        if (
            not isinstance(identifier, str)
            or not re.fullmatch(r"[a-z][a-z0-9_-]*", identifier)
            or path.stem != identifier
            or identifier in ids
        ):
            raise ValueError(f"invalid or duplicate workflow identity: {identifier}")
        version = data["version"]
        names = data.get("aliases", [])
        if (
            not isinstance(version, str)
            or not re.fullmatch(r"\d+\.\d+\.\d+", version)
            or not isinstance(names, list)
            or any(not isinstance(alias, str) or not alias for alias in names)
            or len(names) != len(set(names))
            or aliases.intersection(names)
        ):
            raise ValueError(f"invalid version or aliases: {identifier}")
        ids.add(identifier)
        aliases.update(names)
        normalized_id = identifier.replace("-", "_") + "_workflow"
        if normalized_id in normalized_ids:
            raise ValueError("duplicate normalized workflow identity")
        normalized_ids.add(normalized_id)
        rows.append(
            {
                "namespace": "causal-agents",
                "id": normalized_id,
                "native_id": identifier,
                "version": version,
                "aliases": [identifier, *names],
                "path": path.relative_to(project).as_posix(),
                "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "status": "pending",
                "attempts": [],
            }
        )
    if (
        not rows
        or ids.intersection(aliases)
        or normalized_ids.intersection(ids | aliases)
    ):
        raise ValueError("missing workflows or ambiguous workflow aliases")
    return rows


def select(project, identifier):
    rows = inventory(project)
    matches = [
        row
        for row in rows
        if identifier in [row["id"], row["native_id"], row["path"], *row["aliases"]]
    ]
    if len(matches) != 1:
        raise ValueError(
            "supply a canonical Causal Agents workflow ID, alias or relative JSON path"
        )
    return matches[0]
