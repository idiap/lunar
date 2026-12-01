# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-License-Identifier: Apache-2.0
"""Load source-owned PRISM from the same verified discovery snapshot."""

import hashlib
import re
from dataclasses import fields, is_dataclass

from prism.language.developer.syntax import ast


def walk(value):
    if is_dataclass(value):
        yield value
        for field in fields(value):
            if field.name != "span":
                yield from walk(getattr(value, field.name))
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from walk(child)


def executes_declaration(program, declaration):
    """The displayed declaration must be the workflow selected by main."""
    main = next((d for d in program.declarations
                 if isinstance(d, ast.FunctionDecl) and d.name == "main"), None)
    solves = [value for value in walk(main) if isinstance(value, ast.SolveExpr)]
    return len(solves) == 1 and isinstance(solves[0].workflow, ast.CallExpr) and (
        isinstance(solves[0].workflow.callee, ast.NameExpr)
        and solves[0].workflow.callee.name == declaration
    )


def retry_controls_match(declaration, flow):
    """Do not let a source-owned program silently drop or merge contract loops."""
    def prism_calls(node):
        if isinstance(node, ast.NodeOccurrence):
            return [node.component.callee.name]
        return [name for child in getattr(node, "children", ()) for name in prism_calls(child)]

    def contract_calls(node):
        if node["kind"] == "call":
            return [node["operation"]]
        children = node["steps"] if node["kind"] == "sequence" else [node["body"]]
        return [name for child in children for name in contract_calls(child)]

    source_controls, contract_controls = [], []

    def source_visit(node):
        if isinstance(node, ast.RepeatComposition):
            policy = node.policy
            if not (isinstance(policy, ast.CallExpr) and isinstance(policy.callee, ast.NameExpr)
                    and len(policy.arguments) == 1 and isinstance(policy.arguments[0].value, ast.LiteralExpr)):
                raise ValueError("Native PRISM retry controls require a named policy and literal bound")
            source_controls.append((policy.callee.name, policy.arguments[0].value.value, prism_calls(node)))
        for child in getattr(node, "children", ()):
            source_visit(child)

    def contract_visit(node):
        if node["kind"] == "loop":
            contract_controls.append((node.get("id"), node["max_iterations"], contract_calls(node)))
            contract_visit(node["body"])
        elif node["kind"] == "sequence":
            for child in node["steps"]:
                contract_visit(child)

    source_visit(declaration.composition)
    contract_visit(flow)
    return source_controls == contract_controls


def load_prism_source(document, payloads):
    config = document.get("extensions", {}).get("lunar.prism")
    if config is None:
        return None
    if not isinstance(config, dict) or set(config) != {
        "source", "declaration", "payload_projections"
    }:
        raise ValueError("lunar.prism requires source, declaration and payload_projections")
    path = config["source"]
    payload = payloads.get(path)
    if not isinstance(path, str) or not path.endswith(".prism") or payload is None:
        raise ValueError("PRISM source is missing from the received assets")
    digest = "sha256:" + hashlib.sha256(payload).hexdigest()
    if not any(s["path"] == path and s.get("digest") == digest
               for s in document["provenance"]["sources"]):
        raise ValueError("PRISM source must be digest-bound in provenance")
    if not re.fullmatch(r"[A-Za-z_]\w*", config["declaration"]):
        raise ValueError("Invalid PRISM workflow declaration")
    projections = config["payload_projections"]
    if not isinstance(projections, dict):
        raise ValueError("PRISM payload projections must be a mapping")
    for name, views in projections.items():
        if name not in document["types"] or not isinstance(views, dict):
            raise ValueError("Unknown PRISM payload projection type")
        for field, parts in views.items():
            if not re.fullmatch(r"view_\w+", field) or not isinstance(parts, list) or not parts:
                raise ValueError("Invalid PRISM payload projection")
            schema = document["types"][name]["schema"]
            for part in parts:
                if not isinstance(part, str) or not isinstance(schema, dict) or part not in schema.get("required", []):
                    raise ValueError("PRISM payload projection must reference required fields")
                schema = schema["properties"][part]
    return {**config, "content": payload.decode("utf-8")}
