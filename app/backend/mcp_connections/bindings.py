# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Qualify only native bindings represented by an advertised MCP operation."""


def tool_interface(tool):
    return {
        key: tool.get(key) for key in ("inputSchema", "outputSchema", "annotations")
    }


def qualify(document, tools, mappings, native_environment=None):
    advertised = {tool["name"]: tool for tool in tools}
    bindings, gaps = {}, []
    if document["lifecycle"] != "active":
        gaps.append("Only active workflow definitions may receive executable bindings")
    used = {entry["operation"] for entry in mappings if entry["role"] == "source_call"}
    for name in sorted(used):
        operation = document["operations"][name]
        execution = operation["execution"]
        binding = execution.get("binding", {})
        controlled_cli = binding.get("adapter") == "bioagents.controlled_cli"
        if not controlled_cli and (
            operation.get("environment")
            or binding.get("version")
            or binding.get("profile")
        ):
            gaps.append(
                name
                + ": the pinned native environment/profile needs a matching server receipt"
            )
        if binding.get("adapter") in {"mcp", "mcp.tool"} and binding.get(
            "operation"
        ) != binding.get("target"):
            gaps.append(
                name
                + ": the native sub-operation requires an explicit tool argument adapter"
            )
        if execution["mode"] in {"specification_only", "human"}:
            gaps.append(
                name
                + ": "
                + execution.get("reason", "A genuine human receipt is required")
            )
        elif controlled_cli:
            from .bioagents import qualify_cli

            try:
                bindings[name] = qualify_cli(
                    document, operation, advertised, native_environment
                )
            except (ValueError, KeyError, TypeError):
                gaps.append(
                    name
                    + ": native definition, profile, policy or typed interface is unqualified"
                )
        elif (
            binding.get("adapter") in {"mcp", "mcp.tool"}
            and binding.get("kind") == "tool"
            and binding.get("target") in advertised
        ):
            tool = advertised[binding["target"]]
            annotations = tool.get("annotations") or {}
            if annotations.get("destructiveHint"):
                gaps.append(
                    name
                    + ": destructive tool requires a separate source authorization interface"
                )
            else:
                bindings[name] = {
                    "kind": "tool",
                    "tool": binding["target"],
                    "input_schema": tool["inputSchema"],
                    "interface": tool_interface(tool),
                }
        elif (
            binding.get("adapter") == "mathformer.hub"
            and "mathformer_run_workflow" in advertised
        ):
            native = document.get("extensions", {}).get("mathformer.source", {})
            if (
                native.get("native_id") != binding.get("target")
                or native.get("contract", {}).get("safety") != "read_only"
            ):
                gaps.append(
                    name
                    + ": native action requires explicit source mutation authorization"
                )
            elif set(operation["inputs"]) != {"context"} or set(
                operation["outputs"]
            ) != {"result"}:
                gaps.append(name + ": unsupported native controller port mapping")
            else:
                bindings[name] = {
                    "kind": "mathformer.hub",
                    "tool": "mathformer_run_workflow",
                    "workflow_id": document["id"],
                    "input_schema": advertised["mathformer_run_workflow"][
                        "inputSchema"
                    ],
                    "interface": tool_interface(advertised["mathformer_run_workflow"]),
                }
        else:
            gaps.append(
                name
                + ": the source binding is not exposed through an executable MCP interface"
            )
    if document["activation"]["prerequisites"]:
        gaps.append(
            "Activation prerequisites require an explicit typed condition adapter"
        )
    # A resume or multi-attempt policy cannot be implied by a one-shot native call.
    if document["policy"]["failure"]["retry"]["max_attempts"] > 1:
        gaps.append(
            "Automatic retry requires a qualified replay-safe native error adapter"
        )
    if document["policy"]["resume"]["mode"] != "none":
        gaps.append(
            "Checkpoint continuation requires matching native checkpoint receipts"
        )
    if "max_cost" in document["policy"]["limits"]:
        gaps.append(
            "A cost ceiling requires a qualified native cost-reservation interface"
        )
    cli_failure_supported = bool(bindings) and all(
        binding["kind"] == "bioagents.controlled_cli" for binding in bindings.values()
    )
    if document["policy"]["failure"]["default"] != "fail" and not (
        cli_failure_supported and document["policy"]["failure"]["default"] == "blocked"
    ):
        gaps.append(
            "The declared failure disposition requires a matching runtime state adapter"
        )

    def inspect_failure(node):
        if node.get("on_failure", "fail") != "fail":
            gaps.append(
                "A source step declares a failure disposition without a qualified runtime state adapter"
            )
        if node["kind"] == "sequence":
            children = node["steps"]
        elif node["kind"] == "parallel":
            children = list(node["branches"].values())
        elif node["kind"] == "switch":
            children = [case["body"] for case in node["cases"]] + [node["default"]]
        elif node["kind"] == "loop":
            children = [node["body"]]
        else:
            children = []
        for child in children:
            inspect_failure(child)

    inspect_failure(document["flow"])
    return bindings, gaps
