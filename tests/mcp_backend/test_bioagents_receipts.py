# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Native receipt correspondence and effective operation authority."""

from copy import deepcopy

import pytest

from mcp_connections.bioagents import qualify_cli, source_digest, verify_receipt


@pytest.fixture
def accepted_call():
    scope = {"network": "denied", "write_roots": ["/runs/approved"]}
    profile = {"python": "3.12", "executable": "/runtime/python"}
    environment = {
        "identity": {"namespace": "test", "id": "native", "version": "1.0.0"},
        "definition_digest": "sha256:definition",
        "host_scope": scope,
        "profile": profile,
    }
    binding = {
        "operation": "inspect",
        "native_environment": environment,
        "source_digests": {"cli.py": "sha256:source"},
        "operation_scope": {**scope, "write_roots": []},
    }
    arguments = {
        "request": {"argv": ["input.json"], "accepted_plan_digest": "sha256:accepted"}
    }
    receipt = {
        "schema_version": "bioagents.controlled-cli-receipt/v3",
        "scope": "registered_native_operation",
        "workflow": environment["identity"],
        "operation": "inspect",
        "accepted_plan_digest": "sha256:accepted",
        "definition_digest": environment["definition_digest"],
        "input_digest": source_digest(["input.json"]),
        "output_digest": source_digest(0),
        "source_digests": binding["source_digests"],
        "host_scope": scope,
        "operation_scope": binding["operation_scope"],
        "environment": {**profile, "profile": profile},
        "status": "completed",
        "process_started": True,
        "network_access_authorized": False,
        "scientific_conclusion_verified": False,
        "output_artifact_digests": {},
        "deleted_artifacts": [],
    }
    return binding, arguments, {"result": 0, "receipt": deepcopy(receipt)}


def test_read_only_receipt_matches_narrowed_operation_scope(accepted_call):
    binding, arguments, response = accepted_call
    assert verify_receipt(binding, arguments, response) == response["receipt"]


@pytest.mark.parametrize("field", ["write_roots", "network"])
def test_receipt_cannot_widen_operation_authority(accepted_call, field):
    binding, arguments, response = accepted_call
    response["receipt"]["operation_scope"][field] = (
        ["/runs/approved"] if field == "write_roots" else "allowed"
    )
    with pytest.raises(ValueError, match="native receipt"):
        verify_receipt(binding, arguments, response)


def test_blocked_before_native_start_is_valid_evidence(accepted_call):
    binding, arguments, response = accepted_call
    response["result"] = 1
    response["receipt"].update(
        status="blocked", process_started=False, output_digest=source_digest(1)
    )
    assert verify_receipt(binding, arguments, response)["process_started"] is False


@pytest.mark.parametrize("change", ["completed", "zero_exit", "writes", "deletes"])
def test_false_start_cannot_claim_execution_or_artifact_changes(accepted_call, change):
    binding, arguments, response = accepted_call
    response["result"] = 1
    receipt = response["receipt"]
    receipt.update(
        status="blocked", process_started=False, output_digest=source_digest(1)
    )
    if change == "completed":
        receipt["status"] = "completed"
    elif change == "zero_exit":
        response["result"] = 0
        receipt["output_digest"] = source_digest(0)
    elif change == "writes":
        receipt["output_artifact_digests"] = {"output.json": "sha256:output"}
    else:
        receipt["deleted_artifacts"] = ["output.json"]
    with pytest.raises(ValueError, match="native receipt"):
        verify_receipt(binding, arguments, response)


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "invented"),
        ("scientific_conclusion_verified", True),
        ("process_started", 1),
    ],
)
def test_receipt_cannot_invent_status_or_scientific_acceptance(
    accepted_call, field, value
):
    binding, arguments, response = accepted_call
    response["receipt"][field] = value
    with pytest.raises(ValueError, match="native receipt"):
        verify_receipt(binding, arguments, response)


@pytest.fixture
def qualified_cache_call():
    """A complete typed protocol fixture; no native computation is simulated."""
    hashes = {
        "profile_file_digest": "catalog/runtime_bindings/workflow-environment-profiles.json",
        "lock_digest": "uv.lock",
        "project_digest": "pyproject.toml",
        "observer_digest": "catalog/runtime/workflow_environment.py",
    }
    identity = {"namespace": "test", "id": "native", "version": "1.0.0"}
    document = {
        **identity,
        "lifecycle": "active",
        "extensions": {
            "bioagents.native": {"environment_profile": "profile"},
            "bioagents.local_mcp": {"workflow_argument": "native"},
        },
        "provenance": {
            "sources": [
                {"path": path, "digest": "sha256:source"} for path in hashes.values()
            ]
        },
        "policy": {
            "limits": {"wall_time_seconds": 300},
            "effects": {},
            "authority": {"allowed": ["invoke_accepted_native_operation"]},
            "failure": {"default": "fail"},
        },
        "types": {
            "Args": {"schema": {"type": "array", "items": {"type": "string"}}},
            "Digest": {
                "schema": {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"}
            },
            "Result": {"schema": {"type": "integer"}},
        },
    }
    operation = {
        "execution": {
            "binding": {
                "kind": "workflow",
                "target": "native",
                "operation": "plan",
                "profile": "profile",
            }
        },
        "environment": "uv.lock",
        "effects": {},
        "inputs": {
            "request": {"type": "Args"},
            "accepted_plan_digest": {"type": "Digest"},
        },
        "outputs": {"result": {"type": "Result"}},
    }
    profile = {
        "schema_version": "bioagents.workflow-environment-observation/v1",
        "workflow": "native",
        "scope": "framework_and_native_dependency_closure",
        "profile_id": "profile",
        "verified": True,
        "errors": [],
        "packages": {
            "test": {"matches": True, "expected_version": "1", "observed_version": "1"}
        },
        **{key: "sha256:source" for key in hashes},
    }
    profile["digest"] = source_digest(profile)
    observation = {
        "schema_version": "bioagents.native-runtime-profile/v1",
        "identity": identity,
        "workflow": "native",
        "definition_digest": source_digest(document),
        "lifecycle": "active",
        "execution_enabled": True,
        "sandbox_available": True,
        "profile": profile,
        "host_scope": {
            "sandbox": "macos-seatbelt-file-network/v1",
            "network": "denied",
            "wall_time_seconds": 300,
            "max_output_bytes": 1024,
            "write_roots": ["/runs/cache"],
            "runtime_cache_root": "/runs/cache",
        },
    }
    tool = {
        "inputSchema": {"type": "object"},
        "outputSchema": {"type": "object"},
        "annotations": {"readOnlyHint": True},
    }
    tools = {"get_native_runtime_profile": tool, "execute_native_workflow": tool}
    return document, operation, tools, observation


def test_qualification_strips_cache_write_authority_from_readonly_operations(
    qualified_cache_call,
):
    binding = qualify_cli(*qualified_cache_call)
    assert binding["operation_scope"]["write_roots"] == []
    assert binding["operation_scope"]["runtime_cache_root"] is None
    assert (
        binding["native_environment"]["host_scope"]["runtime_cache_root"]
        == "/runs/cache"
    )


def test_qualification_rejects_unmounted_runtime_cache(qualified_cache_call):
    qualified_cache_call[3]["host_scope"]["runtime_cache_root"] = "/unapproved"
    with pytest.raises(ValueError, match="explicit host write mount"):
        qualify_cli(*qualified_cache_call)


def test_qualification_preserves_explicit_cache_for_writing_operations(
    qualified_cache_call,
):
    qualified_cache_call[1]["effects"] = {"filesystem": {"write": ["run_artifacts"]}}
    binding = qualify_cli(*qualified_cache_call)
    assert binding["operation_scope"]["runtime_cache_root"] == "/runs/cache"
    assert binding["operation_scope"]["write_roots"] == ["/runs/cache"]


@pytest.mark.parametrize("writes", [False, True])
def test_declared_joblib_scope_is_narrowed_to_writing_operations(
    qualified_cache_call, writes
):
    document, operation, tools, observation = qualified_cache_call
    document["extensions"]["bioagents.native"]["joblib_semaphores"] = True
    observation["host_scope"]["joblib_semaphores"] = True
    observation["definition_digest"] = source_digest(document)
    if writes:
        operation["effects"] = {"filesystem": {"write": ["run_artifacts"]}}
    binding = qualify_cli(document, operation, tools, observation)
    assert binding["operation_scope"]["joblib_semaphores"] is writes


@pytest.mark.parametrize("value", [True, 1, "true"])
def test_host_cannot_add_undeclared_semaphore_authority(qualified_cache_call, value):
    qualified_cache_call[3]["host_scope"]["joblib_semaphores"] = value
    with pytest.raises(ValueError, match="semaphore scope"):
        qualify_cli(*qualified_cache_call)


@pytest.mark.parametrize("key,value", [("numpy_seed", 13), ("openmp_threads", 1)])
def test_qualification_binds_declared_numeric_runtime_settings(
    qualified_cache_call, key, value
):
    document, operation, tools, observation = qualified_cache_call
    document["extensions"]["bioagents.native"][key] = value
    observation["host_scope"][key] = value
    observation["definition_digest"] = source_digest(document)
    binding = qualify_cli(document, operation, tools, observation)
    assert binding["operation_scope"][key] == value
    observation["host_scope"][key] = value + 1
    with pytest.raises(ValueError, match="runtime setting differs"):
        qualify_cli(document, operation, tools, observation)


@pytest.mark.parametrize(
    "path", ["other/secret.json", "/absolute/secret.json", "prism_flows/../secret.json"]
)
def test_qualification_rejects_undeclared_metadata_reads(qualified_cache_call, path):
    document, operation, tools, observation = qualified_cache_call
    document["extensions"]["bioagents.native"]["metadata_read_globs"] = [
        "prism_flows/*/annotations.json"
    ]
    observation["host_scope"]["metadata_read_paths"] = [path]
    observation["definition_digest"] = source_digest(document)
    with pytest.raises(ValueError, match="metadata read scope"):
        qualify_cli(document, operation, tools, observation)


def test_qualification_keeps_only_declared_readonly_metadata(qualified_cache_call):
    document, operation, tools, observation = qualified_cache_call
    document["extensions"]["bioagents.native"]["metadata_read_globs"] = [
        "prism_flows/*/annotations.json"
    ]
    observation["host_scope"]["metadata_read_paths"] = [
        "prism_flows/example/annotations.json"
    ]
    observation["definition_digest"] = source_digest(document)
    binding = qualify_cli(document, operation, tools, observation)
    assert binding["operation_scope"]["metadata_read_paths"] == [
        "prism_flows/example/annotations.json"
    ]
    assert binding["operation_scope"]["write_roots"] == []


def test_metadata_path_order_does_not_change_read_authority(qualified_cache_call):
    document, operation, tools, observation = qualified_cache_call
    document["extensions"]["bioagents.native"]["metadata_read_globs"] = [
        "prism_flows/*/annotations.json"
    ]
    paths = [
        "prism_flows/serial-ctdna/annotations.json",
        "prism_flows/serial-ctdna-causal/annotations.json",
    ]
    observation["host_scope"]["metadata_read_paths"] = paths
    observation["definition_digest"] = source_digest(document)
    assert (
        qualify_cli(document, operation, tools, observation)["operation_scope"][
            "metadata_read_paths"
        ]
        == paths
    )
    observation["host_scope"]["metadata_read_paths"] = paths + paths
    with pytest.raises(ValueError, match="metadata read scope"):
        qualify_cli(document, operation, tools, observation)
