# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Model JSON produces only declared typed constructors at runtime."""

import pytest
from prism.adapters.litellm import LiteLLMEffectHandler
from prism.language import parse_source, check, elaborate, compile
from prism.language.core import GeneratedValue, Ok, RecordValue
from prism.runtime import run
from domain_packages.worker.prism import VariantModelHandler


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("constructor", ["Passed", "Stopped", "Forged"])
def test_closed_model_variants_keep_native_runtime_contracts(nested, constructor):
    output = "Envelope" if nested else "Status"
    source = """type Status:
    | Passed
    | Stopped

type Envelope:
    statuses: List[Status]
    optional: Option[Status]

agent decide(task: Int) -> Result[Generated[OUTPUT], ModelFailure] ! {AI.Generate, Context.Disclose}:
    skills: Skills[Int] = []

workflow Decision(task: Int) -> Generated[OUTPUT]
    fails ModelFailure
    ! {AI.Generate, Context.Disclose}:
    sequence:
        [chosen: decide(task)]
    return chosen

def main(task: Int, model_access: ModelGenerate, disclosure: ContextDisclose) -> Result[Generated[OUTPUT], ModelFailure] ! {AI.Generate, Context.Disclose}:
    return solve Decision(task)
""".replace("OUTPUT", output)
    program = compile(elaborate(check(parse_source(source))))
    schemas = []

    def completion(**arguments):
        schemas.append(arguments["response_format"]["json_schema"]["schema"])
        value = {"statuses": [constructor], "optional": None} if nested else constructor
        return {"choices": [{"message": {"parsed": value}}]}

    handler = VariantModelHandler(
        program, LiteLLMEffectHandler(model="fixture", completion=completion)
    )
    if constructor == "Forged":
        with pytest.raises(ValueError, match="declared variant constructor"):
            run(program, handler=handler, entry_arguments={"task": 1})
        return
    result = run(program, handler=handler, entry_arguments={"task": 1})
    assert result.status == "accepted", result.diagnostics
    assert isinstance(result.result, Ok)
    assert isinstance(result.result.value, GeneratedValue)
    value = result.result.value.value
    if nested:
        assert value.type_name == "Envelope"
        assert value.fields["statuses"] == [RecordValue(constructor, {})]
        assert value.fields["optional"] is None
        schema = schemas[0]["properties"]["statuses"]["items"]
    else:
        assert value == RecordValue(constructor, {})
        schema = schemas[0]
    assert schema == {"type": "string", "enum": ["Passed", "Stopped"]}
    assert len(result.effect_records) == 1


@pytest.mark.parametrize(
    "mutation", [None, "both_payloads", "missing_selected", "forged_constructor"]
)
def test_payload_variants_preserve_fields_and_reject_ambiguous_choices(mutation):
    source = """type Flag:
    | Valid
    | Invalid

type Decision:
    | Release(evidence: List[String], flag: Flag)
    | Hold(reason: String)

agent decide(task: Int) -> Result[Generated[Decision], ModelFailure] ! {AI.Generate, Context.Disclose}:
    skills: Skills[Int] = []

workflow Review(task: Int) -> Generated[Decision]
    fails ModelFailure
    ! {AI.Generate, Context.Disclose}:
    sequence:
        [decision: decide(task)]
    return decision

def main(task: Int, model_access: ModelGenerate, disclosure: ContextDisclose) -> Result[Generated[Decision], ModelFailure] ! {AI.Generate, Context.Disclose}:
    return solve Review(task)
"""
    program = compile(elaborate(check(parse_source(source))))
    schemas = []
    payload = {
        "variant": "Release",
        "Release": {"evidence": ["receipt:original"], "flag": "Valid"},
        "Hold": None,
    }
    if mutation == "both_payloads":
        payload["Hold"] = {"reason": "conflicting"}
    elif mutation == "missing_selected":
        payload["Release"] = None
    elif mutation == "forged_constructor":
        payload["variant"] = "Forged"

    def completion(**arguments):
        schemas.append(arguments["response_format"]["json_schema"]["schema"])
        return {"choices": [{"message": {"parsed": payload}}]}

    handler = VariantModelHandler(
        program, LiteLLMEffectHandler(model="fixture", completion=completion)
    )
    if mutation:
        with pytest.raises(ValueError, match="exactly one declared variant payload"):
            run(program, handler=handler, entry_arguments={"task": 1})
        return
    result = run(program, handler=handler, entry_arguments={"task": 1})
    assert result.status == "accepted", result.diagnostics
    assert result.result.value.value == RecordValue(
        "Release", {"evidence": ["receipt:original"], "flag": RecordValue("Valid", {})}
    )
    assert schemas[0]["properties"]["variant"]["enum"] == ["Release", "Hold"]
    assert schemas[0]["required"] == ["variant", "Release", "Hold"]
    assert len(result.effect_records) == 1
