# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Explicitly accepted BioAgents CLI calls, with source-bound native receipts.

Only the source server observes its interpreter, validates plan acceptance and
starts native code. Lunar never provisions or imports that runtime.
"""

import hashlib
import json
import re
from pathlib import PurePosixPath

PROFILE_TOOL = "get_native_runtime_profile"
EXECUTE_TOOL = "execute_native_workflow"


def source_digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return "sha256:" + hashlib.sha256(encoded.encode()).hexdigest()


def profile_target(document):
    native = document.get("extensions", {}).get("bioagents.native", {})
    if native.get("environment_profile"):
        return (
            document["extensions"]
            .get("bioagents.local_mcp", {})
            .get("workflow_argument")
        )
    return None


def qualify_cli(document, operation, tools, observation):
    """Return a binding only for the complete currently supported source policy."""
    from .bindings import tool_interface

    binding = operation["execution"].get("binding", {})
    target = profile_target(document)
    profile_tool, execute_tool = tools.get(PROFILE_TOOL), tools.get(EXECUTE_TOOL)
    if (
        not target
        or not profile_tool
        or not execute_tool
        or not isinstance(observation, dict)
    ):
        raise ValueError("native profile and typed MCP interfaces are required")
    if not (profile_tool.get("annotations") or {}).get("readOnlyHint"):
        raise ValueError("runtime-profile inspection must be advertised read-only")
    if not profile_tool.get("outputSchema") or not execute_tool.get("outputSchema"):
        raise ValueError("typed native profile and receipt schemas are required")
    expected_identity = {key: document[key] for key in ("namespace", "id", "version")}
    if (
        observation.get("schema_version") != "bioagents.native-runtime-profile/v1"
        or observation.get("identity") != expected_identity
        or observation.get("workflow") != target
        or observation.get("definition_digest") != source_digest(document)
        or observation.get("lifecycle") != document["lifecycle"]
        or observation.get("execution_enabled") is not True
        or observation.get("sandbox_available") is not True
    ):
        raise ValueError(
            "native definition, lifecycle or execution authority does not match"
        )
    profile = observation.get("profile") or {}
    sources = {
        entry["path"]: entry["digest"] for entry in document["provenance"]["sources"]
    }
    hashes = {
        "profile_file_digest": "catalog/runtime_bindings/workflow-environment-profiles.json",
        "lock_digest": "uv.lock",
        "project_digest": "pyproject.toml",
        "observer_digest": "catalog/runtime/workflow_environment.py",
    }
    if (
        profile.get("schema_version") != "bioagents.workflow-environment-observation/v1"
        or profile.get("workflow") != target
        or profile.get("scope") != "framework_and_native_dependency_closure"
        or profile.get("profile_id") != binding.get("profile")
        or profile.get("verified") is not True
        or profile.get("errors") != []
        or profile.get("digest")
        != source_digest({k: v for k, v in profile.items() if k != "digest"})
        or any(
            not sources.get(path) or profile.get(key) != sources[path]
            for key, path in hashes.items()
        )
        or not profile.get("packages")
        or any(
            package.get("matches") is not True
            or package.get("expected_version") != package.get("observed_version")
            for package in profile["packages"].values()
        )
    ):
        raise ValueError(
            "the observed native environment does not verify the selected source profile"
        )
    scope = observation.get("host_scope") or {}
    limits = document["policy"]["limits"]
    if (
        scope.get("sandbox") != "macos-seatbelt-file-network/v1"
        or scope.get("network") != "denied"
        or type(scope.get("wall_time_seconds")) is not int
        or not 0 < scope["wall_time_seconds"] <= limits["wall_time_seconds"]
        or type(scope.get("max_output_bytes")) is not int
        or not 0 < scope["max_output_bytes"] <= 16_777_216
    ):
        raise ValueError("native host confinement or budgets are unsupported")
    for effects in (document["policy"]["effects"], operation["effects"]):
        fs = effects.get("filesystem", {})
        if (
            effects.get("network")
            or effects.get("external_write")
            or set(fs.get("read", []))
            - {"catalog", "runtime_support", "approved_inputs"}
            or set(fs.get("write", [])) - {"run_artifacts", "approved_staged_data"}
            or (fs.get("write") and not scope.get("write_roots"))
        ):
            raise ValueError("source effects exceed the confined native adapter")
    if (
        binding.get("kind") != "workflow"
        or binding.get("target") != target
        or not binding.get("operation")
        or binding.get("version")
        or operation.get("environment") != "uv.lock"
        or set(operation["inputs"]) != {"request", "accepted_plan_digest"}
        or set(operation["outputs"]) != {"result"}
        or document["types"][operation["inputs"]["request"]["type"]]["schema"]
        != {"type": "array", "items": {"type": "string"}}
        or document["types"][operation["inputs"]["accepted_plan_digest"]["type"]][
            "schema"
        ]
        != {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"}
        or document["types"][operation["outputs"]["result"]["type"]]["schema"]
        != {"type": "integer"}
        or document["policy"]["authority"]["allowed"]
        != ["invoke_accepted_native_operation"]
        or document["policy"]["failure"]["default"] not in {"fail", "blocked"}
    ):
        raise ValueError("unsupported native ports, authority or sub-operation binding")
    declared_runtime = document["extensions"].get("bioagents.native", {})
    for key, maximum in (("openmp_threads", 1), ("numpy_seed", 2**32 - 1)):
        declared = declared_runtime.get(key)
        observed = scope.get(key)
        if declared is not None and (
            type(declared) is not int
            or not 0 <= declared <= maximum
            or (key == "openmp_threads" and declared != 1)
        ):
            raise ValueError("unsupported source runtime setting")
        if observed != declared or (observed is not None and type(observed) is not int):
            raise ValueError(
                "native runtime setting differs from the source declaration"
            )
    paths = scope.get("metadata_read_paths", [])
    patterns = declared_runtime.get("metadata_read_globs", [])
    if not isinstance(patterns, list) or any(
        not isinstance(pattern, str) for pattern in patterns
    ):
        raise ValueError("unsupported source metadata read declaration")
    if (
        not isinstance(paths, list)
        or any(not isinstance(path, str) for path in paths)
        or len(paths) != len(set(paths))
        or any(
            PurePosixPath(path).is_absolute()
            or ".." in PurePosixPath(path).parts
            or not any(PurePosixPath(path).match(pattern) for pattern in patterns)
            for path in paths
        )
    ):
        raise ValueError(
            "native metadata read scope differs from the source declaration"
        )
    semaphores = scope.get("joblib_semaphores", False)
    declared_semaphores = (
        document["extensions"]
        .get("bioagents.native", {})
        .get("joblib_semaphores", False)
    )
    if type(semaphores) is not bool or semaphores != declared_semaphores:
        raise ValueError(
            "native Joblib semaphore scope differs from the source declaration"
        )
    provenance_operations = (
        document["extensions"]
        .get("bioagents.native", {})
        .get("source_provenance_operations", [])
    )
    provenance = scope.get("source_provenance")
    if provenance_operations:
        if (
            not isinstance(provenance, dict)
            or set(provenance) != {"git", "processor", "operations"}
            or provenance.get("operations") != provenance_operations
        ):
            raise ValueError("source provenance query scope is unqualified")
        for tool, query, name in (
            ("git", ["rev-parse", "HEAD"], "git"),
            ("processor", ["-p"], "uname"),
        ):
            observed = provenance.get(tool) or {}
            fields = {"executable", "executable_digest", "query"} | (
                {"head", "metadata_digests"} if tool == "git" else {"value"}
            )
            if set(observed) != fields:
                raise ValueError("unsupported source provenance tool fields")
            executable = observed.get("executable", "")
            if (
                observed.get("query") != query
                or not isinstance(executable, str)
                or not executable.startswith("/")
                or not executable.endswith("/" + name)
                or not re.fullmatch(
                    r"sha256:[0-9a-f]{64}", observed.get("executable_digest", "")
                )
            ):
                raise ValueError("unsupported source provenance executable or query")
        if not re.fullmatch(
            r"[0-9a-f]{40}|[0-9a-f]{64}", provenance["git"].get("head", "")
        ):
            raise ValueError("source Git revision is unqualified")
    elif provenance is not None:
        raise ValueError("undeclared source provenance executables")
    cache = scope.get("runtime_cache_root")
    if cache is not None and cache not in scope.get("write_roots", []):
        raise ValueError("runtime cache lacks an explicit host write mount")
    operation_scope = dict(scope)
    if (
        "source_provenance" in scope
        and binding["operation"] not in provenance_operations
    ):
        operation_scope["source_provenance"] = None
    if not operation["effects"].get("filesystem", {}).get("write"):
        operation_scope["write_roots"] = []
        if "joblib_semaphores" in scope:
            operation_scope["joblib_semaphores"] = False
        if "runtime_cache_root" in scope:
            operation_scope["runtime_cache_root"] = None
    return {
        "kind": "bioagents.controlled_cli",
        "tool": EXECUTE_TOOL,
        "workflow": target,
        "operation": binding["operation"],
        "input_schema": execute_tool["inputSchema"],
        "output_schema": execute_tool["outputSchema"],
        "interface": tool_interface(execute_tool),
        "profile_interface": tool_interface(profile_tool),
        "native_environment": observation,
        "operation_scope": operation_scope,
        "source_digests": sources,
    }


def arguments(binding, values):
    # Acceptance is a workflow input supplied by its caller. Neither discovery nor
    # execution prepares or accepts a replacement plan on the caller's behalf.
    return {
        "request": {
            "workflow": binding["workflow"],
            "operation": binding["operation"],
            "argv": values["request"],
            "accepted_plan_digest": values["accepted_plan_digest"],
        }
    }


def verify_receipt(binding, arguments, response):
    """Validate source correspondence; process success grants no scientific claim."""
    request = arguments["request"]
    receipt = response.get("receipt", {})
    environment = binding["native_environment"]
    status = receipt.get("status")
    started = receipt.get("process_started")
    result = response.get("result")
    if (
        receipt.get("schema_version") != "bioagents.controlled-cli-receipt/v3"
        or receipt.get("scope") != "registered_native_operation"
        or receipt.get("workflow") != environment["identity"]
        or receipt.get("operation") != binding["operation"]
        or receipt.get("accepted_plan_digest") != request["accepted_plan_digest"]
        or receipt.get("definition_digest") != environment["definition_digest"]
        or receipt.get("input_digest") != source_digest(request["argv"])
        or receipt.get("output_digest") != source_digest(response.get("result"))
        or receipt.get("source_digests") != binding["source_digests"]
        or receipt.get("host_scope") != environment["host_scope"]
        or receipt.get("operation_scope") != binding["operation_scope"]
        or receipt.get("environment", {}).get("profile") != environment["profile"]
        or receipt.get("environment", {}).get("python")
        != environment["profile"]["python"]
        or receipt.get("environment", {}).get("executable")
        != environment["profile"]["executable"]
        or status
        not in {
            "completed",
            "failed",
            "blocked",
            "cancelled",
            "timed_out",
            "output_limit",
        }
        or type(result) is not int
        or type(started) is not bool
        or (
            started is False
            and (
                status != "blocked"
                or result == 0
                or receipt.get("output_artifact_digests") != {}
                or receipt.get("deleted_artifacts") != []
            )
        )
        or receipt.get("scientific_conclusion_verified") is not False
        or receipt.get("network_access_authorized") is not False
        or (receipt.get("status") == "completed" and response.get("result") != 0)
    ):
        raise ValueError(
            "native receipt does not match the selected definition and accepted inputs"
        )
    return receipt
