# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Run a frozen converted program through typed, authorized native MCP calls."""

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import anyio
from jsonschema import Draft202012Validator
from prism.language import parse_source, check, elaborate, compile as compile_program
from prism.language.core import RecordValue, Ok, Err
from prism.runtime import EffectRecorder, EffectResult, run
from prism.runtime.replay import jsonable

from .client import MCPConnectionError
from .bindings import tool_interface
from . import bioagents
from .contracts import asset_bytes, asset_path
from .repository import canonical_json
from .workflow_compiler import payload_type, port_name
from .payload_views import view_values
from .workflow_contract.validator import Semantics


class ExecutionRejected(MCPConnectionError):
    pass


def digest(value):
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def validate_payload(schema, value, *, registry=None, location):
    # Do not include a validation error's instance: remote payloads may be private.
    canonical_json(value)
    options = {"registry": registry} if registry is not None else {}
    if next(Draft202012Validator(schema, **options).iter_errors(value), None):
        raise ExecutionRejected(
            location + ": payload does not satisfy its source schema"
        )


class PayloadCodec:
    def __init__(self, workflow, semantics):
        self.workflow = workflow
        self.document = workflow["contract"]
        self.semantics = semantics
        self.projections = workflow.get("payload_projections", {})

    def views(self, port, value, *, present=True):
        try:
            return view_values(self.projections, port["type"], value, present=present)
        except ValueError:
            raise ExecutionRejected(
                "Payload fields do not match the compiled source views"
            ) from None

    def validate(self, port, value, location):
        validate_payload(
            self.semantics.types[port["type"]],
            value,
            registry=self.semantics.schemas.registry,
            location=location,
        )

    def encode(self, record_name, ports, values, location):
        required = {name for name, port in ports.items() if port.get("required", True)}
        if (
            not isinstance(values, dict)
            or required - set(values)
            or set(values) - set(ports)
        ):
            raise ExecutionRejected(
                location + ": named ports do not match the source contract"
            )
        fields = {}
        for name, port in ports.items():
            present = name in values
            if present:
                self.validate(port, values[name], location + "." + name)
            payload: dict[str, str | bool] = {
                "payload_json": canonical_json(values[name]) if present else "null"
            }
            if not port.get("required", True):
                payload["present"] = present
            payload.update(self.views(port, values.get(name), present=present))
            fields[port_name(name)] = RecordValue(payload_type(port), payload)
        return RecordValue(record_name, fields or {"no_output": None})

    def decode(self, record_name, ports, record, location):
        if not isinstance(record, RecordValue) or record.type_name != record_name:
            raise ExecutionRejected(location + ": incorrect nominal record type")
        expected = {port_name(name) for name in ports} or {"no_output"}
        if set(record.fields) != expected:
            raise ExecutionRejected(location + ": incorrect named ports")
        values = {}
        for name, port in ports.items():
            payload = record.fields[port_name(name)]
            optional = not port.get("required", True)
            expected_fields = (
                {"payload_json", "present"} if optional else {"payload_json"}
            )
            expected_fields.update(self.projections.get(port["type"], {}))
            if (
                not isinstance(payload, RecordValue)
                or payload.type_name != payload_type(port)
                or set(payload.fields) != expected_fields
                or (optional and type(payload.fields["present"]) is not bool)
            ):
                raise ExecutionRejected(
                    location + "." + name + ": incorrect nominal payload type"
                )
            if optional and not payload.fields["present"]:
                if payload.fields["payload_json"] != "null" or any(
                    payload.fields[field] != "null"
                    for field in self.projections.get(port["type"], {})
                ):
                    raise ExecutionRejected(
                        location + "." + name + ": invalid absent payload"
                    )
                continue
            try:
                value = json.loads(payload.fields["payload_json"])
            except (ValueError, TypeError):
                raise ExecutionRejected(
                    location + "." + name + ": invalid JSON payload"
                ) from None
            self.validate(port, value, location + "." + name)
            if any(
                payload.fields[field] != expected
                for field, expected in self.views(port, value).items()
            ):
                raise ExecutionRejected(
                    location
                    + "."
                    + name
                    + ": payload view differs from its source value"
                )
            values[name] = value
        return values


def native_arguments(binding, values):
    if binding["kind"] == "tool":
        return values
    if binding["kind"] == "bioagents.controlled_cli":
        return bioagents.arguments(binding, values)
    if binding["kind"] == "mathformer.hub":
        context = values["context"]
        allowed = {"dry_run", "allow_mutating", "keep_going", "extra_args"}
        if context.get("allow_mutating") or any(
            value not in (False, None)
            for key, value in context.items()
            if key not in allowed
        ):
            raise ExecutionRejected(
                "Native context requires an unsupported mutation or output authorization"
            )
        return {
            "workflow_id": binding["workflow_id"],
            **{key: value for key, value in context.items() if key in allowed},
        }
    raise ExecutionRejected("The native binding adapter is unavailable")


def native_outputs(binding, response):
    if binding["kind"] != "mathformer.hub":
        return response
    # The public dispatcher adds the normalized identity to the controller's
    # HubResult. It is transport metadata, absent from the source payload type.
    if (
        not isinstance(response, dict)
        or response.get("workflow_id") != binding["workflow_id"]
    ):
        raise ExecutionRejected(
            "The native dispatcher returned a different workflow identity"
        )
    if response.get("ok") is False:
        raise ExecutionRejected("The native operation reported failure")
    return {
        "result": {
            key: value for key, value in response.items() if key != "workflow_id"
        }
    }


class NativeHandler:
    def __init__(self, workflow, codec, invoke):
        self.workflow = workflow
        self.codec = codec
        self.invoke = invoke
        self.calls = []

    def handles(self, symbol, effects):
        return symbol in self.workflow["bindings"] and effects == ("Tool.Call",)

    def execute(self, request):
        receipt = {
            "source_id": self.workflow["source_id"],
            "workflow_id": self.workflow["id"],
            "operation": request.symbol,
            "call_id": request.call_id,
            "execution_performed": False,
        }
        try:
            if not self.handles(
                request.symbol, request.effects
            ) or request.permissions != ("ToolCall",):
                raise ExecutionRejected(
                    "The PRISM effect is outside the qualified native binding"
                )
            record, connection, _access = request.arguments
            if connection.logical_name != self.workflow["source_id"]:
                raise ExecutionRejected("The PRISM effect targets a different source")
            operation = self.codec.document["operations"][request.symbol]
            values = self.codec.decode(
                "OperationInput_" + request.symbol,
                operation["inputs"],
                record,
                "operation inputs",
            )
            binding = self.workflow["bindings"][request.symbol]
            arguments = native_arguments(binding, values)
            validate_payload(
                binding["input_schema"], arguments, location="native tool inputs"
            )
            receipt.update(tool=binding["tool"], input_digest=digest(arguments))
            response = anyio.from_thread.run(self.invoke, binding, arguments, receipt)
            receipt["output_digest"] = digest(response)
            if binding["kind"] == "bioagents.controlled_cli":
                validate_payload(
                    binding["output_schema"], response, location="native CLI receipt"
                )
                try:
                    native_receipt = bioagents.verify_receipt(
                        binding, arguments, response
                    )
                except ValueError as error:
                    raise ExecutionRejected(str(error)) from None
                receipt.update(
                    execution_performed=native_receipt["process_started"],
                    native_receipt=native_receipt,
                    native_status=native_receipt["status"],
                )
                if native_receipt["status"] != "completed":
                    raise ExecutionRejected(
                        "The native operation did not complete successfully"
                    )
                values = {"result": response["result"]}
            else:
                values = native_outputs(binding, response)
            if binding["kind"] == "mathformer.hub":
                receipt["native_workflow_id"] = response["workflow_id"]
            result = self.codec.encode(
                "OperationOutput_" + request.symbol,
                operation["outputs"],
                values,
                "operation outputs",
            )
            receipt["status"] = "accepted"
            value = Ok(result)
        except MCPConnectionError as error:
            receipt.update(status="rejected", error=str(error))
            value = Err(str(error))
        self.calls.append(receipt)
        return EffectResult(
            value,
            request.result_type,
            provenance=receipt,
            replay_artifacts={"native_receipt": receipt},
            executor="owned-mcp-binding",
        )


async def execute(workflow, assets, inputs, remote, authorize):
    """The caller supplies an owner/revision check, repeated before every call.

    Only received snapshot bytes supply payload schemas. No native implementation
    is imported; the MCP server remains the execution boundary.
    """
    if workflow.get("format") == "prism-workflow/v1" and workflow.get("runnable"):
        from .skill_catalog import execute_skill_workflow
        return await execute_skill_workflow(workflow, inputs, remote, authorize)
    if not workflow.get("runnable") or not workflow.get("runtime_source"):
        raise ExecutionRejected("This workflow has no qualified executable MCP binding")
    document = workflow["contract"]
    if document["lifecycle"] != "active":
        raise ExecutionRejected("Only active workflow definitions may execute")
    calls = 0

    async def invoke(binding, arguments, receipt):
        nonlocal calls
        await authorize()
        tools = {
            tool.name: tool.model_dump(mode="json", by_alias=True, exclude_none=True)
            for tool in await remote.tools()
        }
        advertised = tools.get(binding["tool"])
        if advertised is None or tool_interface(advertised) != binding["interface"]:
            raise ExecutionRejected(
                "The native tool contract changed; refresh the connection"
            )
        if binding["kind"] == "bioagents.controlled_cli":
            profile_tool = tools.get(bioagents.PROFILE_TOOL)
            if (
                profile_tool is None
                or tool_interface(profile_tool) != binding["profile_interface"]
            ):
                raise ExecutionRejected(
                    "The native profile interface changed; refresh the connection"
                )
            current = await remote.call(
                bioagents.PROFILE_TOOL, {"workflow": binding["workflow"]}
            )
            if current != binding["native_environment"]:
                raise ExecutionRejected(
                    "The native definition, environment or host authority changed; refresh the connection"
                )
        elif advertised.get("annotations", {}).get("destructiveHint"):
            raise ExecutionRejected(
                "The native tool now requires mutation authorization"
            )
        if calls >= document["policy"]["limits"]["max_operation_calls"]:
            raise ExecutionRejected("The workflow operation-call budget is exhausted")
        calls += 1
        await authorize()
        receipt["transport_call_performed"] = True
        if binding["kind"] != "bioagents.controlled_cli":
            receipt["execution_performed"] = True
        response = await remote.call(binding["tool"], arguments)
        # RemoteSession's SDK checks the MCP structured output before returning
        # its domain value. Rechecking that unwrapped value against a transport
        # envelope schema would reject valid legacy FastMCP Dict/List tools.
        return response

    def evaluate():
        with TemporaryDirectory(prefix="lunar-mcp-run-") as temporary:
            root = Path(temporary).resolve()
            for asset in assets:
                target = root / str(asset_path(asset["path"]))
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(asset_bytes(asset))
            descriptor = root / str(asset_path(workflow["source_path"]))
            codec = PayloadCodec(workflow, Semantics(document, descriptor.parent, root))
            entry = codec.encode(
                "WorkflowInputs", document["inputs"], inputs, "workflow inputs"
            )
            handler = NativeHandler(workflow, codec, invoke)
            recorder = EffectRecorder()
            program = compile_program(
                elaborate(check(parse_source(workflow["runtime_source"])))
            )
            output = run(
                program,
                handler=handler,
                entry_arguments=(
                    {name: value.fields for name, value in entry.fields.items()}
                    if document["inputs"]
                    else {}
                ),
                effect_recorder=recorder,
            )
            accepted = output.status == "accepted" and isinstance(output.result, Ok)
            exhausted = (
                output.result.error
                if isinstance(output.result, Err)
                and isinstance(output.result.error, RecordValue)
                and output.result.error.type_name == "LoopExhausted"
                else None
            )
            disposition = exhausted.fields["disposition"] if exhausted else None
            values = (
                codec.decode(
                    "WorkflowOutputs",
                    document["outputs"],
                    output.result.value,
                    "workflow outputs",
                )
                if accepted and isinstance(output.result, Ok)
                else None
            )
            # Preserve the bytes addressed by runtime provenance and replay records.
            references = {}
            for record in recorder.records.values():
                refs = [
                    record.invocation.input_artifact,
                    record.invocation.request_artifact,
                    record.observation.output_artifact,
                    *record.replay_artifacts.values(),
                ]
                for reference in refs:
                    references[reference.digest] = recorder.store.get(reference)
            return {
                "status": (
                    "accepted"
                    if accepted
                    else (
                        "cancelled"
                        if any(
                            call.get("native_status") == "cancelled"
                            for call in handler.calls
                        )
                        else (
                            "blocked"
                            if disposition == "blocked"
                            or (
                                disposition is None
                                and document["policy"]["failure"]["default"]
                                == "blocked"
                            )
                            else "failed"
                        )
                    )
                ),
                "failure_disposition": disposition,
                "execution_performed": any(
                    receipt["execution_performed"] for receipt in handler.calls
                ),
                "outputs": values,
                "calls": handler.calls,
                "runtime": jsonable(output.to_dict()),
                "replay_artifacts": references,
                "input_digest": digest(inputs),
                "output_digest": digest(values) if accepted else None,
            }

    with anyio.fail_after(document["policy"]["limits"]["wall_time_seconds"]):
        await authorize()
        return await anyio.to_thread.run_sync(evaluate)
