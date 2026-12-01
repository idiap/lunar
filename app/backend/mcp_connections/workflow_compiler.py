# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Source-bound PRISM reasoning topology for validated workflow contracts.

Native payloads cross the boundary in distinct nominal JSON envelopes. Their
original JSON Schemas remain authoritative at invocation; an envelope does not
claim stronger assurance. Abstract operation declarations describe interfaces,
never generated implementations or runtime authority.
"""

from dataclasses import dataclass
import hashlib
import json

from prism.language import parse_source, check, elaborate, compile as compile_program
from prism.language.developer.syntax import ast

from domain_packages.format.source_workflows import SourceProject
from .models import item_id
from .repository import canonical_json
from .bindings import qualify
from .payload_views import view_values
from .prism_source import executes_declaration, retry_controls_match


class UnsupportedConversion(ValueError):
    pass


def nominal(name):
    return "Payload_" + name


def payload_type(port):
    prefix = "Payload_" if port.get("required", True) else "OptionalPayload_"
    return prefix + port["type"]


@dataclass(frozen=True)
class PortValue:
    expression: str
    optional: bool = False
    type_name: str = ""


def port_name(name):
    return "port_" + name


class TopologyCompiler:
    def __init__(self, document, condition_fields=None):
        self.document = document
        self.condition_fields = condition_fields or {}
        self.declarations = []
        self.lines = []
        self.mappings = []
        self.projections = {}
        self.exits = []

    def envelope(self, type_name, value, *, optional=False, present=True, views=None):
        fields = ["present=" + str(present)] if optional else []
        fields.append("payload_json=" + value)
        fields.extend(
            name + "=" + (views[name] if views is not None else '"null"')
            for name in self.projections.get(type_name, {})
        )
        return (
            ("OptionalPayload_" if optional else "Payload_")
            + type_name
            + "("
            + ", ".join(fields)
            + ")"
        )

    def expression(self, expression, scope, type_name, location, *, optional=False):
        if "ref" in expression and expression["ref"] in scope:
            value = scope[expression["ref"]]
            if value.optional and not optional:
                raise UnsupportedConversion(
                    location + ": optional value requires an explicit presence guard"
                )
            if optional and not value.optional:
                return self.envelope(
                    type_name,
                    value.expression + ".payload_json",
                    optional=True,
                    views={
                        field: value.expression + "." + field
                        for field in self.projections.get(type_name, {})
                    },
                )
            return value.expression
        if "ref" in expression:
            value, path, _schema = self.reference(expression["ref"], scope, location)
            if path:
                views = {
                    field: self.project(value, path + suffix)
                    for field, suffix in self.projections.get(type_name, {}).items()
                }
                return self.envelope(
                    type_name, self.project(value, path), optional=optional, views=views
                )
        if "literal" in expression:
            value = json.dumps(canonical_json(expression["literal"]), ensure_ascii=True)
            views = {
                field: json.dumps(payload, ensure_ascii=True)
                for field, payload in view_values(
                    self.projections, type_name, expression["literal"]
                ).items()
            }
            return self.envelope(type_name, value, optional=optional, views=views)
        raise UnsupportedConversion(
            location + ": expression requires an unsupported typed adapter"
        )

    def reference(self, reference, scope, location):
        prefixes = [
            key for key in scope if reference == key or reference.startswith(key + ".")
        ]
        if not prefixes:
            raise UnsupportedConversion(location + ": reference is unavailable")
        prefix = max(prefixes, key=len)
        value = scope[prefix]
        if value.optional:
            raise UnsupportedConversion(
                location + ": optional value requires a presence guard"
            )
        schema = self.document["types"][value.type_name]["schema"]
        suffix = reference[len(prefix) :].lstrip(".")
        path = suffix.split(".") if suffix else []
        if isinstance(schema, str):
            guaranteed = self.condition_fields.get(value.type_name, {}).get(suffix)
            if guaranteed is None:
                raise UnsupportedConversion(
                    location + ": condition field needs a guaranteed received schema"
                )
            schema = {"type": guaranteed}
        else:
            for part in path:
                if (
                    not isinstance(schema, dict)
                    or schema.get("type") != "object"
                    or part not in schema.get("required", [])
                    or part not in schema.get("properties", {})
                ):
                    raise UnsupportedConversion(
                        location + ": condition field needs a guaranteed inline schema"
                    )
                schema = schema["properties"][part]
        return value, path, schema

    def project(self, value, path):
        field = "payload_json"
        if path:
            field = (
                "view_" + hashlib.sha256(canonical_json(path).encode()).hexdigest()[:16]
            )
            self.projections.setdefault(value.type_name, {})[field] = path
        return value.expression + "." + field

    def scalar_reference(self, reference, scope, location, expected="string"):
        value, path, schema = self.reference(reference, scope, location)
        actual = schema.get("type") if isinstance(schema, dict) else None
        # JSON Schema permits an enum without a redundant type declaration.
        if actual is None and isinstance(schema, dict) and schema.get("enum"):
            if all(isinstance(item, str) for item in schema["enum"]):
                actual = "string"
        if actual != expected:
            raise UnsupportedConversion(
                location + ": comparison needs a typed scalar adapter for this schema"
            )
        return self.project(value, path)

    def condition(self, expression, scope, location, inputs):
        if "literal" in expression and type(expression["literal"]) is bool:
            return str(expression["literal"])
        if "ref" in expression:
            reference = expression["ref"]
            value = self.scalar_reference(reference, scope, location, "boolean")
            if reference not in inputs:
                inputs[reference] = ("value_" + str(len(inputs)), value)
            return "(request." + inputs[reference][0] + ' == "true")'
        if "eq" in expression:
            operands = []
            for item in expression["eq"]:
                if "literal" in item and isinstance(item["literal"], str):
                    operands.append(
                        json.dumps(canonical_json(item["literal"]), ensure_ascii=True)
                    )
                elif "ref" in item:
                    reference = item["ref"]
                    value = self.scalar_reference(reference, scope, location)
                    if reference not in inputs:
                        inputs[reference] = ("value_" + str(len(inputs)), value)
                    operands.append("request." + inputs[reference][0])
                else:
                    raise UnsupportedConversion(
                        location + ": comparison requires typed string operands"
                    )
            return "(" + " == ".join(operands) + ")"
        if "not" in expression:
            return (
                "(not "
                + self.condition(expression["not"], scope, location, inputs)
                + ")"
            )
        for key, operator, empty in (
            ("all", " and ", "True"),
            ("any", " or ", "False"),
        ):
            if key in expression:
                values = [
                    self.condition(item, scope, location, inputs)
                    for item in expression[key]
                ]
                return "(" + operator.join(values) + ")" if values else empty
        raise UnsupportedConversion(
            location + ": condition requires an unsupported typed adapter"
        )

    def switch(self, node, scope, location, indent):
        identity = hashlib.sha256(location.encode()).hexdigest()[:16]
        request_type, route_type, output_type = (
            prefix + identity
            for prefix in ("SwitchInput_", "SwitchRoute_", "SwitchOutput_")
        )
        inputs = {}
        conditions = [
            self.condition(
                case["when"],
                scope,
                location + ".cases[" + str(index) + "].when",
                inputs,
            )
            for index, case in enumerate(node["cases"])
        ]
        if "default" not in node:
            raise UnsupportedConversion(
                location
                + ": a switch without a default needs an explicit failure adapter"
            )
        labels = [
            "SwitchCase_" + identity + "_" + str(index)
            for index in range(len(conditions) + 1)
        ]
        self.declarations.append(
            "type "
            + request_type
            + ":\n"
            + (
                "\n".join(
                    "    " + name + ": String" for name, _value in inputs.values()
                )
                or "    no_input: Unit"
            )
        )
        self.declarations.extend(
            "type " + label + ":\n    unit: Unit" for label in labels
        )
        self.declarations.append(
            "type "
            + route_type
            + ":\n"
            + "\n".join("    | " + label for label in labels)
        )
        router = "route_" + identity
        route = "selected_" + str(len(conditions))
        for index in reversed(range(len(conditions))):
            route = (
                "(selected_"
                + str(index)
                + " if "
                + conditions[index]
                + " else "
                + route
                + ")"
            )
        self.declarations.append(
            "def "
            + router
            + "(request: "
            + request_type
            + ") -> "
            + route_type
            + ":\n"
            + "\n".join(
                "    selected_"
                + str(index)
                + ": "
                + route_type
                + " = "
                + label
                + "(unit=None)"
                for index, label in enumerate(labels)
            )
            + "\n    return "
            + route
        )
        self.declarations.append(
            self.output_record(output_type, node.get("outputs", {}))
        )
        exporter = "export_" + identity
        self.declarations.append(
            "def "
            + exporter
            + "(outputs: "
            + output_type
            + ") -> "
            + output_type
            + ":\n    return outputs"
        )
        router_alias, merged_alias = (
            "switch_route_" + identity,
            "switch_outputs_" + identity,
        )
        packed = (
            ", ".join(name + "=" + value for name, value in inputs.values())
            or "no_input=None"
        )
        self.lines.append(
            " " * indent
            + "choice ["
            + router_alias
            + ": "
            + router
            + "("
            + request_type
            + "("
            + packed
            + "))]:"
        )
        self.mappings.append(
            {
                "source": location,
                "occurrence": router_alias,
                "role": "control_router",
                "conditions": [case["when"] for case in node["cases"]],
            }
        )
        for index, label in enumerate(labels):
            branch_location = location + (
                ".cases[" + str(index) + "].body"
                if index < len(conditions)
                else ".default"
            )
            body = (
                node["cases"][index]["body"]
                if index < len(conditions)
                else node["default"]
            )
            self.lines.append(" " * (indent + 4) + "case " + label + ":")
            exit_count = len(self.exits)
            outputs, _ = self.node(body, scope, branch_location, indent + 8)
            if len(self.exits) != exit_count:
                raise UnsupportedConversion(
                    branch_location
                    + ": branch-local loop exhaustion requires a scoped exit adapter"
                )
            selected = {
                **scope,
                **{
                    "selected.outputs." + name: value for name, value in outputs.items()
                },
            }
            exports = [
                port_name(name)
                + "="
                + self.expression(
                    port["value"], selected, port["type"], location + ".outputs." + name
                )
                for name, port in node.get("outputs", {}).items()
            ]
            self.lines.append(
                " " * (indent + 8)
                + "["
                + merged_alias
                + ": "
                + exporter
                + "("
                + output_type
                + "("
                + (", ".join(exports) or "no_output=None")
                + "))]"
            )
        return {
            name: PortValue(
                merged_alias + "." + port_name(name), type_name=port["type"]
            )
            for name, port in node.get("outputs", {}).items()
        }, scope

    def output_record(self, name, ports):
        if not ports:
            return "type " + name + ":\n    no_output: Unit"
        return (
            "type "
            + name
            + ":\n"
            + "\n".join(
                "    " + port_name(key) + ": " + payload_type(value)
                for key, value in ports.items()
            )
        )

    def loop(self, node, scope, location, indent):
        identity = hashlib.sha256(location.encode()).hexdigest()[:16]
        frame_type = "LoopFrame_" + identity
        frame = "loop_frame_" + identity
        carry = "carry_" + identity
        stop_type = "LoopStopInput_" + identity
        stop = "stop_" + identity
        completion_type = "LoopCompletion_" + identity
        completion = "loop_completion_" + identity
        assess = "check_" + node["on_exhausted"] + "_" + identity
        self.declarations.extend(
            [
                "type "
                + frame_type
                + ":\n    state: "
                + nominal(node["state_type"])
                + "\n    stopped: Bool",
                "def "
                + carry
                + "(frame: "
                + frame_type
                + ") -> "
                + frame_type
                + ":\n    return frame",
                "type "
                + completion_type
                + ":\n    exhausted: Bool\n    disposition: String",
                "def "
                + assess
                + "(frame: "
                + frame_type
                + ") -> "
                + completion_type
                + ":\n    return "
                + completion_type
                + "(exhausted=not frame.stopped, disposition="
                + json.dumps(node["on_exhausted"])
                + ")",
            ]
        )
        initial = self.expression(
            node["initial"], scope, node["state_type"], location + ".initial"
        )
        self.lines.append(
            " " * indent
            + "["
            + frame
            + ": "
            + carry
            + "("
            + frame_type
            + "(state="
            + initial
            + ", stopped=False))]"
        )
        self.lines.append(
            " " * indent
            + "repeat refinement_policy("
            + str(node["max_iterations"])
            + ", until = "
            + frame
            + ".stopped):"
        )
        loop_scope = {
            **scope,
            "loop.state": PortValue(frame + ".state", type_name=node["state_type"]),
        }
        outputs, _ = self.node(node["body"], loop_scope, location + ".body", indent + 4)
        body_scope = {
            **loop_scope,
            **{"body.outputs." + name: value for name, value in outputs.items()},
        }
        next_state = self.expression(
            node["next_state"], body_scope, node["state_type"], location + ".next_state"
        )
        inputs = {}
        condition = self.condition(
            node["until"], body_scope, location + ".until", inputs
        )
        self.declarations.extend(
            [
                "type "
                + stop_type
                + ":\n"
                + (
                    "\n".join("    " + name + ": String" for name, _ in inputs.values())
                    or "    no_input: Unit"
                ),
                "def "
                + stop
                + "(request: "
                + stop_type
                + ") -> Bool:\n    return "
                + condition,
            ]
        )
        packed = (
            ", ".join(name + "=" + value for name, value in inputs.values())
            or "no_input=None"
        )
        self.lines.append(
            " " * (indent + 4)
            + "["
            + frame
            + ": "
            + carry
            + "("
            + frame_type
            + "(state="
            + next_state
            + ", stopped="
            + stop
            + "("
            + stop_type
            + "("
            + packed
            + "))))]"
        )
        self.lines.append(
            " " * indent + "[" + completion + ": " + assess + "(" + frame + ")]"
        )
        self.exits.append("    on " + completion + ".exhausted => stop")
        self.mappings.append(
            {
                "source": location,
                "source_step_id": node.get("id"),
                "occurrence": frame,
                "role": "loop",
                **{
                    key: node[key]
                    for key in (
                        "state_type",
                        "initial",
                        "next_state",
                        "until",
                        "max_iterations",
                        "on_exhausted",
                    )
                },
                "completion_occurrence": completion,
            }
        )
        return {
            name: PortValue(
                self.expression(
                    port["value"],
                    body_scope,
                    port["type"],
                    location + ".outputs." + name,
                ),
                type_name=port["type"],
            )
            for name, port in node.get("outputs", {}).items()
        }, scope

    def node(self, node, inherited, location, indent):
        scope = dict(inherited)
        kind = node["kind"]
        if kind == "call":
            operation_name = node["operation"]
            operation = self.document["operations"][operation_name]
            arguments = []
            for name, port in operation["inputs"].items():
                if name in node["arguments"]:
                    value = self.expression(
                        node["arguments"][name],
                        scope,
                        port["type"],
                        location,
                        optional=not port.get("required", True),
                    )
                else:
                    # The validated source permits omission only for optional ports.
                    value = self.envelope(
                        port["type"], '"null"', optional=True, present=False
                    )
                arguments.append(port_name(name) + "=" + value)
            packed = (
                "OperationInput_"
                + operation_name
                + "("
                + (", ".join(arguments) or "no_output=None")
                + ")"
            )
            alias = "step_" + hashlib.sha256(location.encode()).hexdigest()[:16]
            self.lines.append(" " * indent + "# Source step: " + location)
            self.lines.append(
                " " * indent
                + "["
                + alias
                + ": Operation_"
                + operation_name
                + "("
                + packed
                + ")]"
            )
            self.mappings.append(
                {
                    "source": location,
                    "source_step_id": node.get("id"),
                    "operation": operation_name,
                    "occurrence": alias,
                    "role": "source_call",
                }
            )
            return {
                name: PortValue(
                    alias + "." + port_name(name),
                    not port.get("required", True),
                    port["type"],
                )
                for name, port in operation["outputs"].items()
            }, scope
        if kind == "switch":
            return self.switch(node, scope, location, indent)
        if kind == "loop":
            return self.loop(node, scope, location, indent)
        if kind == "sequence":
            self.lines.append(" " * indent + "sequence:")
            for index, child in enumerate(node["steps"]):
                outputs, _ = self.node(
                    child, scope, location + ".steps[" + str(index) + "]", indent + 4
                )
                scope.update(
                    {
                        "steps." + child["id"] + ".outputs." + name: value
                        for name, value in outputs.items()
                    }
                )
        elif kind == "parallel":
            self.lines.append(" " * indent + "parallel:")
            for name, child in node["branches"].items():
                outputs, _ = self.node(
                    child, inherited, location + ".branches." + name, indent + 4
                )
                scope.update(
                    {
                        "branches." + name + ".outputs." + port: value
                        for port, value in outputs.items()
                    }
                )
        else:
            raise UnsupportedConversion(location + ": unsupported control node " + kind)
        outputs = {
            name: PortValue(
                self.expression(
                    port["value"], scope, port["type"], location + ".outputs." + name
                ),
                type_name=port["type"],
            )
            for name, port in node.get("outputs", {}).items()
        }
        return outputs, scope

    def source(self):
        # Discover required field views before rendering constructors and records.
        # This pass performs no parsing, effects, remote reads, or evaluation.
        while True:
            previous = canonical_json(self.projections)
            self.declarations, self.lines, self.mappings, self.exits = [], [], [], []
            source = self.render_source()
            if previous == canonical_json(self.projections):
                return source

    def render_source(self):
        document = self.document
        port_groups = [document["inputs"], document["outputs"]]
        for operation in document["operations"].values():
            port_groups.extend((operation["inputs"], operation["outputs"]))
        optional_types = {
            port["type"]
            for ports in port_groups
            for port in ports.values()
            if not port.get("required", True)
        }
        for name, definition in document["types"].items():
            self.declarations.append(
                "# Source payload contract " + name + ": " + canonical_json(definition)
            )
            self.declarations.append(
                "type "
                + nominal(name)
                + ":\n    payload_json: String"
                + "".join(
                    "\n    " + field + ": String"
                    for field in self.projections.get(name, {})
                )
            )
            if name in optional_types:
                self.declarations.append(
                    "type OptionalPayload_"
                    + name
                    + ":\n    present: Bool\n    payload_json: String"
                    + "".join(
                        "\n    " + field + ": String"
                        for field in self.projections.get(name, {})
                    )
                )
        for name, operation in document["operations"].items():
            # PRISM reasoning methods take one logical input. Preserve all named
            # source ports in a nominal record, including zero-port operations.
            self.declarations.append(
                self.output_record("OperationInput_" + name, operation["inputs"])
            )
            self.declarations.append(
                self.output_record("OperationOutput_" + name, operation["outputs"])
            )
            self.declarations.append(
                "type Operation_"
                + name
                + " = ("
                + "request: OperationInput_"
                + name
                + ") -> OperationOutput_"
                + name
            )
        self.declarations.append(
            self.output_record("WorkflowOutputs", document["outputs"])
        )
        self.declarations.append(
            "def assemble_outputs(outputs: WorkflowOutputs) -> WorkflowOutputs:\n    return outputs"
        )
        parameters = ", ".join(
            port_name(name) + ": " + payload_type(port)
            for name, port in document["inputs"].items()
        )
        scope = {
            "inputs."
            + name: PortValue(
                port_name(name), not port.get("required", True), port["type"]
            )
            for name, port in document["inputs"].items()
        }
        self.lines = [
            "reasoning " + document["id"] + "(" + parameters + ") -> WorkflowOutputs:",
            "    sequence:",
        ]
        outputs, final_scope = self.node(document["flow"], scope, "flow", 8)
        final_scope.update(
            {"flow.outputs." + name: value for name, value in outputs.items()}
        )
        arguments = [
            port_name(name)
            + "="
            + self.expression(
                port["value"], final_scope, port["type"], "outputs." + name
            )
            for name, port in document["outputs"].items()
        ]
        self.lines.append(
            "        [workflow_outputs: assemble_outputs(WorkflowOutputs("
            + (", ".join(arguments) or "no_output=None")
            + "))]"
        )
        self.lines.extend(self.exits)
        self.lines.append("    return workflow_outputs")
        self.mappings.append(
            {
                "source": "outputs",
                "occurrence": "workflow_outputs",
                "role": "output_adapter",
            }
        )
        return (
            "# Source contract: "
            + canonical_json(document)
            + "\n\n"
            + "\n\n".join(self.declarations)
            + "\n\n"
            + "\n".join(self.lines)
            + "\n"
        )


def executable_source(source_id, compiler, source):
    document = compiler.document
    definitions = []
    loops = [row for row in compiler.mappings if row["role"] == "loop"]
    failure = "WorkflowFailure" if loops else "ToolError"
    if loops:
        definitions.extend(
            [
                "type LoopExhausted:\n    disposition: String",
                "type WorkflowFailure:\n    | ToolError\n    | LoopExhausted",
            ]
        )
        for loop in loops:
            identity = loop["occurrence"].removeprefix("loop_frame_")
            definitions.append(
                f"def require_loop_{identity}(completion: LoopCompletion_{identity}) -> Result[Unit, LoopExhausted]:\n"
                "    accepted: Result[Unit, LoopExhausted] = Ok(None)\n"
                "    exhausted: Result[Unit, LoopExhausted] = Err(LoopExhausted(disposition=completion.disposition))\n"
                "    return exhausted if completion.exhausted else accepted"
            )
    for name in document["operations"]:
        definitions.append(
            "def invoke_"
            + name
            + "("
            + "request: OperationInput_"
            + name
            + ", access: ToolCall"
            + ") -> Result[OperationOutput_"
            + name
            + ", ToolError] ! {Tool.Call}:\n"
            + "    return tool_call[OperationOutput_"
            + name
            + "]("
            + json.dumps(name)
            + ", request, connect[WorkflowOutputs]("
            + json.dumps(source_id)
            + "), access)"
        )
    parameters = [
        port_name(name) + ": " + payload_type(port)
        for name, port in document["inputs"].items()
    ]
    # Operational workflows propagate typed failures at the exact occurrence;
    # reasoning-only guarded exits cannot be copied into a workflow declaration.
    lines = [line for line in compiler.lines if line not in compiler.exits]
    lines[0] = (
        "workflow execute_contract("
        + ", ".join(parameters + ["access: ToolCall"])
        + ") -> WorkflowOutputs\n    fails "
        + failure
        + "\n    ! {Tool.Call}:"
    )
    for loop in loops:
        completion = loop["completion_occurrence"]
        identity = loop["occurrence"].removeprefix("loop_frame_")
        index = next(
            index
            for index, line in enumerate(lines)
            if line.lstrip().startswith("[" + completion + ":")
        )
        indentation = lines[index][: len(lines[index]) - len(lines[index].lstrip())]
        lines.insert(
            index + 1,
            indentation
            + f"[checked_loop_{identity}: require_loop_{identity}({completion})]",
        )
    for mapping in compiler.mappings:
        if mapping["role"] != "source_call":
            continue
        for index, line in enumerate(lines):
            if line.lstrip().startswith("[" + mapping["occurrence"] + ":"):
                line = line.replace(": Operation_", ": invoke_", 1)
                closing = line.rfind(")]")
                opening = line.find("(")
                lines[index] = (
                    line[:closing]
                    + (", " if closing > opening + 1 else "")
                    + "access"
                    + line[closing:]
                )
    args = [port_name(name) for name in document["inputs"]] + ["access"]
    definitions.append("\n".join(lines))
    definitions.append(
        "def main("
        + ", ".join(parameters + ["access: ToolCall"])
        + ") -> Result[WorkflowOutputs, "
        + failure
        + "] ! {Tool.Call}:\n    return solve execute_contract("
        + ", ".join(args)
        + ")"
    )
    return source + "\n\n" + "\n\n".join(definitions) + "\n"


def compile_workflow(source_id, workflow, tools=()):
    document = workflow["contract"]
    native = "/".join(document[key] for key in ("namespace", "id", "version"))
    result = {
        **workflow,
        "id": item_id(source_id, native),
        "source_id": source_id,
        "native_id": native,
        "name": document["id"],
        "description": document["description"],
        "runtime_status": "inspection_only",
        "runnable": False,
    }
    compiler = TopologyCompiler(document, workflow.get("condition_field_types"))
    native_source = workflow.get("native_prism")
    try:
        source = native_source["content"] if native_source else compiler.source()
        path = (
            native_source["source"] if native_source
            else "workflow_" + hashlib.sha256(native.encode()).hexdigest()[:24] + ".prism"
        )
        program = compile_program(elaborate(check(parse_source(source, path=path))))
        projection = SourceProject({path: source})
        declarations = projection.programs[path].declarations
        if native_source:
            declaration = next((value for value in declarations
                if isinstance(value, ast.WorkflowDecl)
                and value.name == native_source["declaration"]), None)
            if declaration is None:
                raise UnsupportedConversion("Declared native PRISM workflow is missing")
            if not executes_declaration(projection.programs[path], declaration.name):
                raise UnsupportedConversion("Native PRISM main must solve the displayed workflow")
        else:
            declaration = next(value for value in declarations if isinstance(value, ast.ReasoningDecl))
        graph = projection.graph(path, declaration)
        if native_source:
            calls = [node for node in graph["nodes"] if node["kind"] == "occurrence"]
            def source_calls(node):
                if node["kind"] == "call":
                    return [node["operation"]]
                if node["kind"] == "sequence":
                    return [op for child in node["steps"] for op in source_calls(child)]
                if node["kind"] == "loop":
                    return source_calls(node["body"])
                raise UnsupportedConversion("Native PRISM contract requires explicit ordered calls and loops")
            if [node["method"] for node in calls] != source_calls(document["flow"]):
                raise UnsupportedConversion("Native PRISM occurrences disagree with source contract calls")
            if not retry_controls_match(declaration, document["flow"]):
                raise UnsupportedConversion("Native PRISM retry controls disagree with source contract loops")
            compiler.mappings = [{"source": path, "source_step_id": node["alias"],
                "operation": node["method"], "occurrence": node["id"], "role": "source_call"} for node in calls]
            compiler.projections = native_source["payload_projections"]
    except UnsupportedConversion as error:
        return {
            **result,
            "conversion_status": "unsupported",
            "diagnostics": [str(error)],
        }
    bindings, gaps = qualify(
        document, tools, compiler.mappings, workflow.get("native_environment")
    )
    runtime_source = None
    if not gaps:
        runtime_source = source.replace('"__LUNAR_SOURCE_ID__"', json.dumps(source_id)) if native_source else executable_source(source_id, compiler, source)
        compile_program(elaborate(check(parse_source(runtime_source, path=path))))
    return {
        **result,
        "conversion_status": "converted",
        "prism_source": source,
        "prism_source_hash": program.source_hash,
        "prism_declaration": declaration.name,
        "graph": graph,
        "source_mapping": compiler.mappings,
        "payload_representation": "schema-validated nominal JSON envelopes",
        "payload_projections": compiler.projections,
        "runtime_source": runtime_source,
        "bindings": bindings,
        "runnable": not gaps,
        "runtime_status": "ready" if not gaps else "inspection_only",
        "diagnostics": gaps,
    }
