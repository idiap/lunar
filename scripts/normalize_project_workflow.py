#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Discover source, normalize YAML, implement bindings, and verify with fixtures."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import yaml
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app/backend"))
from mcp_connections.workflow_contract.validator import (  # noqa: E402
    SCHEMA_PATH,
    Semantics,
    load_yaml,
    local_path,
)


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def sha(payload):
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def response_schema(*fields):
    return {
        "type": "object",
        "properties": {key: {"type": "string"} for key in fields},
        "required": list(fields),
        "additionalProperties": False,
    }


def find_workflow(project, identifier):
    direct = (project / identifier).resolve()
    if direct.is_file():
        if not direct.is_relative_to(project):
            raise ValueError("workflow must be inside the project")
        for parent in direct.parents:
            if not parent.is_relative_to(project):
                break
            catalog = parent / "catalog.json"
            if catalog.is_file() and any(
                (parent / row.get("path", "")).resolve() == direct
                for row in json.loads(catalog.read_text()).get("workflows", [])
            ):
                return direct, catalog
        return direct, None
    files = subprocess.run(
        [
            "rg",
            "--files",
            "-g",
            "catalog.json",
            "-g",
            "!.venv/**",
            "-g",
            "!node_modules/**",
        ],
        cwd=project,
        capture_output=True,
        text=True,
        check=False,
    )
    if files.returncode not in (0, 1):
        raise ValueError(files.stderr)
    matches = set()
    for relative in files.stdout.splitlines():
        catalog = project / relative
        data = json.loads(catalog.read_text())
        for row in data.get("workflows", []) if isinstance(data, dict) else []:
            if identifier in [row.get("id"), *row.get("aliases", [])]:
                target = (catalog.parent / row["path"]).resolve()
                if not target.is_relative_to(project) or not target.is_file():
                    raise ValueError("invalid catalog workflow path")
                matches.add((target, catalog))
    if len(matches) != 1:
        raise ValueError(
            f"found {len(matches)} matches; supply an exact workflow YAML path"
        )
    return matches.pop()


def codex(args, name, prompt, schema, *, writable=False):
    prefix = args.run_dir / name
    schema_path, output = prefix.with_suffix(".schema.json"), prefix.with_suffix(
        ".json"
    )
    save_json(schema_path, schema)
    prefix.with_suffix(".prompt.txt").write_text(prompt)
    command = [
        args.codex,
        "exec",
        "--cd",
        str(args.project),
        "--sandbox",
        "workspace-write" if writable else "read-only",
        "--ephemeral",
        "--skip-git-repo-check",
        "--json",
        "--color",
        "never",
        "-c",
        'approval_policy="never"',
        "--output-schema",
        str(schema_path),
        "--output-last-message",
        str(output),
        "-",
    ]
    if writable:
        command[2:2] = ["--add-dir", str(args.run_dir)]
    if args.ignore_user_config:
        command.insert(2, "--ignore-user-config")
    if args.model:
        command[2:2] = ["--model", args.model]
    print(name, flush=True)
    with prefix.with_suffix(".log").open("w") as log:
        result = subprocess.run(
            command,
            input=prompt,
            text=True,
            stdout=log,
            stderr=log,
            timeout=args.timeout,
            check=False,
        )
    if result.returncode:
        raise RuntimeError(f"Codex failed; see {prefix}.log")
    response = json.loads(output.read_text())
    Draft202012Validator(schema).validate(response)
    return response


def validate_candidate(path, project, target, original):
    try:
        data = load_yaml(path)
        errors = [
            f"{list(e.absolute_path)}: {e.message}"
            for e in Draft202012Validator(
                json.loads(SCHEMA_PATH.read_text())
            ).iter_errors(data)
        ]
        if errors:
            return errors
        errors.extend(Semantics(data, target.parent, project).validate())
        for key in ("namespace", "id", "version", "aliases"):
            if data[key] != original[key]:
                errors.append("workflow identity changed: " + key)
        for source in data["provenance"]["sources"]:
            source_path, fragment = local_path(project, source["path"], project)
            if fragment or not source_path.is_file():
                errors.append("invalid source path: " + source["path"])
            elif source.get("digest", sha(source_path.read_bytes())) != sha(
                source_path.read_bytes()
            ):
                errors.append("source changed: " + source["path"])
        return errors
    except Exception as exc:
        return [f"{type(exc).__name__}: {exc}"]


def atomic_write(path, content):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        temporary.chmod(path.stat().st_mode & 0o777 if path.exists() else 0o644)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def read_optional(path):
    return path.read_bytes() if path.is_file() else None


def restore(path, content):
    if content is None:
        path.unlink(missing_ok=True)
    else:
        atomic_write(path, content)


def install(
    target, before, candidate, catalog, catalog_before, run_dir, *, catalog_seed=None
):
    writes = [(target, before, candidate.read_bytes())]
    if catalog:
        data = json.loads(catalog_before) if catalog_seed is None else catalog_seed
        document = load_yaml(candidate)
        bioagents = (
            data.get("schema_version") == "bioagents.workflow-skill-projection/v1"
        )
        keys = ("namespace", "id", "version") if bioagents else ("id",)
        rows = [
            row
            for row in data["workflows"]
            if all(row[key] == document[key] for key in keys)
        ]
        path_key = "descriptor" if bioagents else "path"
        if len(rows) != 1 or (catalog.parent / rows[0][path_key]).resolve() != target:
            raise ValueError("catalog identity does not match the selected workflow")
        if bioagents:
            rows[0].update(
                sha256=hashlib.sha256(candidate.read_bytes()).hexdigest(),
                description=document["description"],
                coverage=document["provenance"]["coverage"],
                lifecycle=document["lifecycle"],
            )
        else:
            rows[0].update(
                descriptor_digest=sha(candidate.read_bytes()),
                description=document["description"],
                coverage=document["provenance"]["coverage"],
                source_selectors=document["provenance"]["sources"],
                runtime_qualified=False,
                binding_declared=any(
                    "binding" in op["execution"]
                    for op in document["operations"].values()
                ),
            )
        writes.append(
            (
                catalog,
                catalog_before,
                (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode(),
            )
        )
    for index, (path, old, _) in enumerate(writes):
        if read_optional(path) != old:
            raise ValueError("concurrent edit; original not overwritten: " + str(path))
        if old is not None:
            (run_dir / f"backup-{index}-{path.name}").write_bytes(old)
    changed = []
    try:
        for path, old, new in writes:
            if read_optional(path) != old:
                raise ValueError("concurrent edit: " + str(path))
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(path, new)
            changed.append((path, old, new))
    except BaseException:
        for path, old, new in reversed(changed):
            if path.read_bytes() == new:
                restore(path, old)
        raise
    return [str(path) for path, _, _ in writes]


def implement_tools(args, candidate, target, catalog, original, discovery):
    schema = response_schema("contract_json", "summary")
    schema["properties"]["test_command"] = {
        "type": "array",
        "items": {"type": "string", "minLength": 1},
        "minItems": 1,
    }
    schema["required"].append("test_command")
    response = codex(
        args,
        "03-tools",
        f"""
Implement runnable tools and bindings for the validated workflow representation.
Project: {args.project}
{getattr(args, "source_context", "")}
Candidate representation: {candidate}
Selected source: {json.dumps(discovery)}
Original execution source backup: {args.run_dir / ('source-original' + Path(discovery['source_file']).suffix)}
Contract schema: {SCHEMA_PATH}; validator: {SCHEMA_PATH.with_name('validator.py')}
Lunar compiler/executor and test examples: {ROOT / 'app/backend/mcp_connections'},
{ROOT / 'app/backend/tests/test_workflow_normalization_harness.py'} and
{ROOT / 'app/backend/tests/test_mcp_workflow_execution.py'}.

Edit project implementation, MCP registration, and tests as needed. Do not spawn
agents. Reuse native source functions; when step boundaries need extraction,
share their implementation with the original entrypoint rather than copying its
algorithm. Preserve native workflows/*.json definitions; publish normalized YAML separately.
Preserve native calls, ordering, arguments, state, histories, early
stop, bound/exhaustion behavior, and source-owned observability. Add context ports needed
by the real source. Expose real callable tools and bind every operation to its
advertised interface. Never substitute simulated production implementations.
Retain the workflow's identity and policies. Update provenance digests for source
files you change and include the selected source. Use active lifecycle only when
the tools actually exist. Preserve authored contracts in their native generator
where needed, but DO NOT edit these host-owned files: {target}, {catalog}.
Return the final complete contract in contract_json instead of writing them.

Add meaningful deterministic provider/compiler fixtures and runnable tests.
Substitute only external model/provider and compiler boundaries in test code;
exercise the actual source steps, registered MCP tools, bindings, and Lunar
compile/execute path. Assert data/state and output outcomes, relevant branch
and stopping paths, bound/exhaustion behavior, and failure propagation. Compare the original
entrypoint's behavior where practical. Production code must have no mock-mode
switch. No live provider/model calls, external compiler or theorem-prover
processes, production workflow runs, credential reads, deployment, or artifact
promotion during testing. Run the real PRISM parser/checker/compiler and runtime.
Do not add credentials or choose a production model.

Run the tests with the candidate contract supplied explicitly where necessary.
The host will then install your returned contract provisionally, rerun the same
tests, and roll back YAML/catalog on failure. Return ONE test_command as an argv
array (not shell text), runnable from the project with the installed contract.
Use a real test entrypoint and assert that Lunar marks the bound workflow runnable.
LUNAR_PLATFORM_ROOT and WORKFLOW_CONTRACT_PATH will be set by the host. A failing
or skipped-only test run must fail. Keep this one practical implementation pass;
no review-loop framework. Return a concise implementation summary as well.
""",
        schema,
        writable=True,
    )
    implemented = args.run_dir / "implemented.yaml"
    implemented.write_text(response["contract_json"])
    errors = validate_candidate(implemented, args.project, target, original)
    if not errors:
        document = load_yaml(implemented)
        if not any(
            source["path"] == discovery["source_file"]
            for source in document["provenance"]["sources"]
        ):
            errors.append("implemented contract must cite the selected source")
        if document["lifecycle"] != "active" or any(
            op["execution"]["mode"] in {"specification_only", "human"}
            or "binding" not in op["execution"]
            for op in document["operations"].values()
        ):
            errors.append("implementation must provide active callable bindings")
    save_json(
        args.run_dir / "implementation-validation.json",
        {"valid": not errors, "errors": errors},
    )
    if errors:
        raise ValueError(
            "tool implementation contract is invalid: " + "; ".join(errors)
        )
    return implemented, response


def verify_fixtures(args, command, target):
    log_path = args.run_dir / "03-tools-tests.log"
    environment = {
        **os.environ,
        "LUNAR_PLATFORM_ROOT": str(ROOT),
        "WORKFLOW_CONTRACT_PATH": str(target),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    print("04-fixtures", flush=True)
    returncode, error = None, None
    with log_path.open("w") as log:
        try:
            result = subprocess.run(
                command,
                cwd=args.project,
                env=environment,
                stdout=log,
                stderr=log,
                timeout=args.timeout,
                check=False,
            )
            returncode = result.returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            error = str(exc)
    verification = {
        "scope": "deterministic provider/compiler fixtures",
        "command": command,
        "returncode": returncode,
        "log": str(log_path),
        "passed": returncode == 0,
        "error": error,
    }
    save_json(args.run_dir / "fixture-verification.json", verification)
    if not verification["passed"]:
        raise ValueError("fixture verification failed; see " + str(log_path))
    return verification


def causal_target(project, identifier):
    from scripts.causal_agents_workflow_inventory import NORMALIZED, select

    row = select(project, identifier)
    catalog = (project / NORMALIZED).resolve()
    target = catalog.parent / (row["native_id"] + ".yaml")
    if not catalog.is_relative_to(project) or not target.resolve().is_relative_to(
        project
    ):
        raise ValueError("normalized workflow output escapes the project")
    original = {key: row[key] for key in ("namespace", "id", "version", "aliases")}
    if target.is_file():
        document = load_yaml(target)
        if any(document.get(key) != value for key, value in original.items()):
            raise ValueError(
                "normalized workflow identity differs from native definition"
            )
    seed = json.loads(catalog.read_text()) if catalog.is_file() else {"workflows": []}
    matches = [entry for entry in seed["workflows"] if entry["id"] == row["id"]]
    native_metadata = {
        "native_id": row["native_id"],
        "native_source": row["path"],
        "native_source_digest": sha((project / row["path"]).read_bytes()),
    }
    if not matches:
        seed["workflows"].append({**original, **native_metadata, "path": target.name})
    elif len(matches) != 1 or matches[0]["path"] != target.name:
        raise ValueError("normalized catalog identity or path conflict")
    else:
        matches[0].update(native_metadata)
    return target, catalog, original, seed, project / row["path"]


def run(args):
    args.project, args.run_dir = args.project.resolve(), args.run_dir.resolve()
    # Direct-script invocation also needs the local scripts package for Causal Agents.
    sys.path.insert(0, str(ROOT))
    causal = getattr(args, "causal_agents", False)
    mechformer = getattr(args, "mechformer", False)
    seed, native = None, None
    if mechformer:
        from scripts.normalize_mechformer_workflows import architecture_target

        manifest = (args.project / args.workflow).resolve()
        if not manifest.is_relative_to(args.project):
            raise ValueError("architecture must be inside the project")
        target, catalog, original, seed, native = architecture_target(
            args.project, manifest
        )
    elif causal:
        target, catalog, original, seed, native = causal_target(
            args.project, args.workflow
        )
    else:
        target, catalog = find_workflow(args.project, args.workflow)
    if args.registry:
        registry = (args.project / args.registry).resolve()
        if not registry.is_relative_to(args.project):
            raise ValueError("registry must be inside the project")
        if catalog and catalog != registry:
            raise ValueError("workflow already belongs to a different catalog")
        if (
            json.loads(registry.read_text()).get("schema_version")
            != "bioagents.workflow-skill-projection/v1"
        ):
            raise ValueError("unsupported BioAgents workflow registry")
        catalog = registry
    args.run_dir.mkdir(parents=True, exist_ok=False)
    before = read_optional(target)
    if not (causal or mechformer):
        original = load_yaml(target)
    catalog_before = read_optional(catalog) if catalog else None
    if before is not None:
        (args.run_dir / "original.yaml").write_bytes(before)
    native_before = native.read_bytes() if native else None
    if native_before is not None:
        (args.run_dir / "native-original.json").write_bytes(native_before)
    context = ""
    if mechformer:
        context = f"""
This is ONE eight-stage workflow. Read {args.project / '.architecture/README.md'},
{native}, its graphs/stage-flow.svg and the actual run_pipeline connector.
Represent all eight stages in order with distinct source-backed operations:
problem_framing, mechanism_proposing, assembly_compilation, structure_validation,
simulation_optimization, interpretation, feasibility_assessment, reporting.
Retain six gates, recursive child runs, LLM advice, changed versus unchanged
geometry repair, rejected topology search, strongest retained evidence, early
stops and three document attempts. Do not wrap run_pipeline in one opaque node.
Preserve existing uncommitted project changes. Keep LLM judgment enabled in
production; deterministic providers belong only in fixtures. Publish YAML and
MCP tools inside this project; do not overwrite architecture artifacts.
Publish catalog/workflows/prism/mechanism_design_workflow.prism as the actual
eight-stage executable workflow. Reference its digest-bound asset through
extensions.lunar.prism (source, declaration, payload_projections). Lunar must
derive its graph directly from that file, with the default PRISM renderer.
Never substitute an SVG, a hand-authored graph, or a collapsed dispatcher view.
Verify that main solves the displayed declaration and the runtime/source graph
projections agree. Preserve PRISM repeat and failure controls in the graph.
Represent the five architecture retry paths as five distinct bounded PRISM loops:
proposal rejection, structural rejection, changed geometry/topology repair,
unchanged valid geometry repair, and document retry (three attempts). Do not
collapse them into a dispatcher repeat. Match their policy names, bounds and
enclosed stages to the YAML loops; retain optional recursive PRISM component runs.
"""
    args.source_context = context
    rules = (
        context
        + "Read-only: do not modify files, spawn agents, or execute scientific workflows. "
    )
    discovery = codex(
        args,
        "01-source",
        rules + f"""
Find the authoritative execution source for {original['id']} in {args.project}.
Start from {native or target}. Inspect implementation and callers. Return source_file
(project-relative), symbol, and a concise summary of main steps, branches,
loop-carried state, bounds, and stopping behavior. Prefer actual implementation
over generated contracts. Keep this under 350 words; no exhaustive hook inventory.
""",
        response_schema("source_file", "symbol", "summary"),
    )
    source, fragment = local_path(args.project, discovery["source_file"], args.project)
    if fragment or not source.is_file() or source == target or source == native:
        raise ValueError("discovery must identify a real execution source")
    source_before = source.read_bytes()
    (args.run_dir / ("source-original" + source.suffix)).write_bytes(source_before)
    errors, previous = [], None
    for attempt in range(1, args.retries + 2):
        response = codex(
            args,
            f"02-contract-{attempt}",
            rules + f"""
Generate a SMALL workflow-skill/v1 contract for {original['id']}.
Native definition: {native or target}; existing/output YAML: {target}
Required identity: {json.dumps({key: original[key] for key in ("namespace", "id", "version", "aliases")})}
Execution source: {source}; symbol: {discovery['symbol']}
Source summary: {discovery['summary']}
Schema: {SCHEMA_PATH}
Dataflow validator: {SCHEMA_PATH.with_name('validator.py')}
Previous candidate: {previous}; validation errors: {json.dumps(errors)}

Represent the selected source's main control flow with a small set of
source-backed operations. Preserve call ordering, data dependencies, branch
conditions, carried state, iteration bounds, stopping/failure behavior and outputs.
Use loops only where the source repeats; do not assume a refinement algorithm,
particular branches, or a fixed number of loops. Keep callbacks, logs, timing,
and helper internals inside their owning operations. Do not make them separate
graph nodes or try to prove full Python equivalence. Do not copy a hook inventory.
Use compact named types, typed ports, sequence/switch/loop nodes and explicit
exports. Read the schema and validator. Loop bodies see loop.state; transition
and exit expressions see body.outputs. Sequence children need unique ids.
Use explicit source-backed operations for state packing and guard computation;
the expression language cannot construct records or perform arithmetic.
Keep namespace/id/version/aliases unchanged. Unavailable block adapters must be
specification_only with source references, lifecycle draft, coverage partial,
and clear gaps. Never invent callable runtime bindings.
Preserve the existing retry and resume policies; do not invent checkpoint support.
Loop bounds must be positive literals: a default-cap specialization is acceptable
if constrained in inputs and disclosed. Preserve the source's behavior at the
bound, including whether it returns normally or signals exhaustion.
Retain source-owned identity and ownership extension metadata when present,
without large embedded registry/hook inventories. Include this provenance source:
{json.dumps({'path': discovery['source_file'], 'selector': discovery['symbol'], 'digest': sha(source_before)})}
Return contract_json with the COMPLETE contract encoded as JSON text (valid YAML).
Aim for 150-250 YAML lines. On retry fix validation errors without redesigning
correct control flow. No evidence-mapping framework, review loop, custom schema,
or generated tests. Only represent behavior found in the selected source.
""",
            response_schema("contract_json"),
        )
        candidate = args.run_dir / f"candidate-{attempt}.yaml"
        candidate.write_text(response["contract_json"])
        errors = validate_candidate(candidate, args.project, target, original)
        if not errors:
            document = load_yaml(candidate)
            if not any(
                s["path"] == discovery["source_file"]
                for s in document["provenance"]["sources"]
            ):
                errors = ["contract must cite the selected execution source"]
        save_json(
            args.run_dir / f"validation-{attempt}.json",
            {"valid": not errors, "errors": errors},
        )
        previous = candidate
        if errors:
            print(
                f"Validation failed; {args.retries + 1 - attempt} retries left",
                flush=True,
            )
            continue
        if source.read_bytes() != source_before:
            raise ValueError(
                "execution source changed during conversion; original unchanged"
            )
        implementation, verification = None, None
        if not args.dry_run:
            candidate, implementation = implement_tools(
                args, candidate, target, catalog, original, discovery
            )
            document = load_yaml(candidate)
        header = "\n".join(
            line
            for line in (before or b"").decode().splitlines()
            if line.startswith("# SPDX-")
        )
        candidate.write_text(
            (header + "\n" if header else "")
            + yaml.safe_dump(document, sort_keys=False, allow_unicode=True)
        )
        if native and native.read_bytes() != native_before:
            raise ValueError("native workflow definition changed during normalization")
        replaced = (
            []
            if args.dry_run
            else install(
                target,
                before,
                candidate,
                catalog,
                catalog_before,
                args.run_dir,
                catalog_seed=seed,
            )
        )
        if implementation:
            expected_candidate = candidate.read_bytes()
            installed = {Path(path): Path(path).read_bytes() for path in replaced}
            try:
                verification = verify_fixtures(
                    args, implementation["test_command"], target
                )
                if native and native.read_bytes() != native_before:
                    raise ValueError(
                        "native workflow definition changed during fixtures"
                    )
                errors = validate_candidate(candidate, args.project, target, original)
                if errors:
                    raise ValueError(
                        "source changed during fixture verification: "
                        + "; ".join(errors)
                    )
                if candidate.read_bytes() != expected_candidate:
                    raise ValueError("candidate changed during fixture verification")
                if any(
                    path.read_bytes() != expected
                    for path, expected in installed.items()
                ):
                    raise ValueError(
                        "workflow/catalog changed during fixture verification"
                    )
            except BaseException:
                # Implementation files remain reviewable. Restore only our own
                # descriptor/catalog writes; never overwrite a concurrent edit.
                for path, old in reversed(
                    [(target, before)]
                    + ([(catalog, catalog_before)] if catalog else [])
                ):
                    if path.is_file() and path.read_bytes() == installed[path]:
                        restore(path, old)
                raise
        result = {
            "status": "validated" if args.dry_run else "replaced",
            "workflow": original["id"],
            "source": discovery,
            "candidate": str(candidate),
            "attempts": attempt,
            "replaced": replaced,
            "runtime_bindings_verified": False,
            "implementation": implementation["summary"] if implementation else None,
            "fixture_verification": verification,
            "fidelity": "Main control-flow normalization; not full Python equivalence.",
            "gaps": document["provenance"]["gaps"],
        }
        save_json(args.run_dir / "result.json", result)
        return result
    raise ValueError(
        f"validation failed after {args.retries + 1} attempts; original unchanged"
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument(
        "--mechformer",
        action="store_true",
        help="normalize the native eight-stage architecture as one workflow",
    )
    parser.add_argument(
        "--causal-agents",
        action="store_true",
        help="read a native Causal Agents JSON definition; publish separate normalized YAML",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        help="BioAgents registry to install and roll back alongside the workflow",
    )
    parser.add_argument(
        "--workflow",
        required=True,
        help="catalog ID/alias or project-relative YAML path",
    )
    parser.add_argument(
        "--run-dir",
        type=Path,
        default=ROOT
        / "artifacts/workflow-normalization"
        / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"),
    )
    parser.add_argument("--codex", default="codex")
    parser.add_argument("--model")
    parser.add_argument("--ignore-user-config", action="store_true")
    parser.add_argument(
        "--retries",
        type=int,
        default=2,
        help="validation correction attempts (default 2)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=600,
        help="seconds per Codex call or fixture test run",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="generate/validate only; skip tool implementation and replacement",
    )
    args = parser.parse_args(argv)
    if sum((args.causal_agents, args.mechformer, bool(args.registry))) > 1:
        parser.error(
            "--causal-agents, --mechformer and --registry are mutually exclusive"
        )
    if not 0 <= args.retries <= 2 or args.timeout < 1:
        parser.error("retries must be 0..2 and timeout must be positive")
    try:
        print(json.dumps(run(args), indent=2))
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
