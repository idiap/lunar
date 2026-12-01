# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
# SPDX-License-Identifier: Apache-2.0

"""Strict, implementation-independent validation of prism-workflow/v1 YAML.

Structural validation runs before registry resolution. Errors name the offending
field; unknown fields and duplicate YAML keys are rejected rather than ignored.
"""
from pathlib import Path
import re

try:
    import yaml
except ImportError:
    raise SystemExit("PyYAML is required: python -m pip install PyYAML")


class ValidationError(ValueError):
    """An invalid declaration, reference, or implementation binding."""


class UniqueLoader(yaml.SafeLoader):
    pass


def _mapping(loader, node):
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node)
        if not isinstance(key, str) or key in result:
            raise ValidationError(f"YAML keys must be unique strings: {key!r}")
        result[key] = loader.construct_object(value_node)
    return result


UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def load_yaml(path):
    try:
        value = yaml.load(Path(path).read_text(), Loader=UniqueLoader)
    except yaml.YAMLError as exc:
        raise ValidationError(f"Invalid YAML: {exc}") from exc
    validate_workflow(value)
    return value


def mapping(value, where, required=(), optional=(), arbitrary=False):
    if not isinstance(value, dict):
        raise ValidationError(f"{where}: expected a mapping")
    missing = set(required) - value.keys()
    extra = set() if arbitrary else value.keys() - set(required) - set(optional)
    if missing or extra:
        raise ValidationError(f"{where}: missing {sorted(missing)}; unknown {sorted(extra)}")
    for key in value:
        text(key, where + " key")
    return value


def text(value, where):
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{where}: expected a nonempty string")
    return value


def identifier(value, where, qualified=True):
    text(value, where)
    pattern = r"[A-Za-z_][A-Za-z0-9_.-]*" if qualified else r"[A-Za-z_][A-Za-z0-9_-]*"
    if not re.fullmatch(pattern, value):
        raise ValidationError(f"{where}: invalid identifier {value!r}")
    return value


def sequence(value, where):
    if not isinstance(value, list):
        raise ValidationError(f"{where}: expected a list")
    return value


def boolean(value, where):
    if type(value) is not bool:
        raise ValidationError(f"{where}: expected a boolean")


def reference(value, where):
    mapping(value, where, ["id"])
    identifier(value["id"], where + ".id")


def port(value, where):
    mapping(value, where, ["type"])
    identifier(value["type"], where + ".type")


def output_reference(value, where):
    text(value, where)
    if value.count(".") != 1:
        raise ValidationError(f"{where}: expected stage.port")
    for part in value.split("."):
        identifier(part, where, qualified=False)


def local_sources(value, where, source):
    for name, binding in mapping(value, where, arbitrary=True).items():
        identifier(name, where + " port", qualified=False)
        mapping(binding, where + "." + name, [source])
        identifier(binding[source], where + "." + name, qualified=False)


def invocation(value, where, source="input"):
    mapping(value, where, ["workflow", "inputs"])
    identifier(value["workflow"], where + ".workflow")
    local_sources(value["inputs"], where + ".inputs", source)


def validate_executor(stage):
    sid = stage["id"]
    executors = set(stage) & {"agent", "invoke", "select", "iterate"}
    if len(executors) != 1:
        raise ValidationError(f"{sid}: expected exactly one executor")
    if "agent" in stage:
        identifier(stage["agent"], f"{sid}.agent", qualified=False)
    if "invoke" in stage:
        invocation(stage["invoke"], f"{sid}.invoke")
    if "select" in stage:
        selection = mapping(stage["select"], f"{sid}.select", ["condition", "then", "else"])
        reference(selection["condition"], f"{sid}.select.condition")
        for branch in ("then", "else"):
            mapping(selection[branch], f"{sid}.select.{branch}", ["invoke"])
            invocation(selection[branch]["invoke"], f"{sid}.select.{branch}.invoke")
    if "iterate" in stage:
        loop = mapping(stage["iterate"], f"{sid}.iterate",
                       ["initial", "while", "body", "carry", "on_limit"], ["max_iterations"])
        local_sources(loop["initial"], f"{sid}.iterate.initial", "input")
        reference(loop["while"], f"{sid}.iterate.while")
        mapping(loop["body"], f"{sid}.iterate.body", ["invoke"])
        invocation(loop["body"]["invoke"], f"{sid}.iterate.body.invoke", "iteration_state")
        local_sources(loop["carry"], f"{sid}.iterate.carry", "body_output")
        if loop["on_limit"] not in ("return_latest", "exhausted"):
            raise ValidationError(f"{sid}: on_limit must be return_latest or exhausted")
        if "max_iterations" in loop:
            limit = loop["max_iterations"]
            if isinstance(limit, dict):
                mapping(limit, f"{sid}.iterate.max_iterations", ["input"])
                identifier(limit["input"], f"{sid}.iterate.max_iterations.input", qualified=False)
            elif type(limit) is not int or limit < 0:
                raise ValidationError(f"{sid}: max_iterations must be a nonnegative integer or input reference")


def executor_invocations(stage):
    if "invoke" in stage:
        yield stage["invoke"]
    if "select" in stage:
        for branch in ("then", "else"):
            yield stage["select"][branch]["invoke"]
    if "iterate" in stage:
        yield stage["iterate"]["body"]["invoke"]


def validate_workflow(doc):
    mapping(doc, "workflow", ["schema", "id", "inputs", "agents", "stages", "outputs"], ["name"])
    if doc["schema"] != "prism-workflow/v1":
        raise ValidationError("workflow.schema: expected prism-workflow/v1")
    identifier(doc["id"], "workflow.id")
    if "name" in doc:
        text(doc["name"], "workflow.name")
    for name, value in mapping(doc["inputs"], "inputs", arbitrary=True).items():
        identifier(name, "input name", qualified=False)
        port(value, f"inputs.{name}")
    for name, agent in mapping(doc["agents"], "agents", arbitrary=True).items():
        identifier(name, "agent name", qualified=False)
        mapping(agent, f"agents.{name}", ["skills"])
        ids = set()
        for skill in sequence(agent["skills"], f"agents.{name}.skills"):
            mapping(skill, "skill", ["id", "required"])
            identifier(skill["id"], "skill.id")
            boolean(skill["required"], "skill.required")
            if skill["id"] in ids:
                raise ValidationError(f"agents.{name}: duplicate skill {skill['id']}")
            ids.add(skill["id"])
    ids = set()
    for stage in sequence(doc["stages"], "stages"):
        mapping(stage, "stage", ["id", "inputs", "outputs", "goal", "laws"], ["agent", "invoke", "select", "iterate", "name", "depends_on", "refinement"])
        sid = identifier(stage["id"], "stage.id", qualified=False)
        if sid in ids:
            raise ValidationError(f"Duplicate stage ID: {sid}")
        ids.add(sid)
        validate_executor(stage)
        if "name" in stage:
            text(stage["name"], f"{sid}.name")
        deps = sequence(stage.get("depends_on", []), f"{sid}.depends_on")
        for dep in deps:
            identifier(dep, f"{sid}.depends_on", qualified=False)
        if len(set(deps)) != len(deps):
            raise ValidationError(f"{sid}: duplicate dependencies")
        for name, binding in mapping(stage["inputs"], f"{sid}.inputs", arbitrary=True).items():
            identifier(name, "input name", qualified=False)
            mapping(binding, f"{sid}.inputs.{name}", optional=["workflow_input", "stage_output", "previous_output", "optional"])
            sources = set(binding) - {"optional"}
            if len(sources) != 1:
                raise ValidationError(f"{sid}.inputs.{name}: expected exactly one source")
            source = next(iter(sources))
            if source == "workflow_input":
                identifier(binding[source], name, qualified=False)
            elif source == "previous_output" and isinstance(binding[source], list):
                refs = sequence(binding[source], name)
                for ref in refs:
                    output_reference(ref, name)
                if not refs or len(set(refs)) != len(refs):
                    raise ValidationError(f"{sid}.{name}: previous outputs must be nonempty and distinct")
            else:
                output_reference(binding[source], name)
            if source == "previous_output":
                if binding.get("optional") is not True:
                    raise ValidationError(f"{sid}.inputs.{name}: previous_output must be optional: true")
            elif "optional" in binding:
                raise ValidationError(f"{sid}.inputs.{name}: optional only applies to previous_output")
        for name, value in mapping(stage["outputs"], f"{sid}.outputs", arbitrary=True).items():
            identifier(name, "output name", qualified=False)
            port(value, f"{sid}.outputs.{name}")
        reference(stage["goal"], f"{sid}.goal")
        law_ids = set()
        for law in sequence(stage["laws"], f"{sid}.laws"):
            reference(law, f"{sid}.law")
            if law["id"] in law_ids:
                raise ValidationError(f"{sid}: duplicate law {law['id']}")
            law_ids.add(law["id"])
        if "refinement" in stage:
            ref = mapping(stage["refinement"], f"{sid}.refinement", ["target", "budget"], ["feedback"])
            identifier(ref["target"], f"{sid}.refinement.target", qualified=False)
            budget = mapping(ref["budget"], f"{sid}.refinement.budget", ["max_redirects", "scope"], ["owner"])
            if "owner" in budget:
                identifier(budget["owner"], f"{sid}.refinement.budget.owner", qualified=False)
            if type(budget["max_redirects"]) is not int or budget["max_redirects"] < 0:
                raise ValidationError(f"{sid}: max_redirects must be a nonnegative integer")
            if budget["scope"] != "run":
                raise ValidationError(f"{sid}: budget scope must be run")
            if "feedback" in ref:
                feedback = mapping(ref["feedback"], f"{sid}.refinement.feedback", ["output", "input"])
                identifier(feedback["output"], "feedback.output", qualified=False)
                output_reference(feedback["input"], "feedback.input")
    for name, value in mapping(doc["outputs"], "outputs", arbitrary=True).items():
        identifier(name, "output name", qualified=False)
        mapping(value, f"outputs.{name}", ["stage_output"])
        output_reference(value["stage_output"], f"outputs.{name}")
    return validate_graph(doc)


def validate_graph(doc):
    """Validate declaration semantics without executing or resolving implementations."""
    stages = {s['id']: s for s in doc['stages']}
    ancestors = {}

    def output(ref):
        sid, name = ref.split('.')
        if sid not in stages or name not in stages[sid]['outputs']:
            raise ValidationError(f'Unknown stage output: {ref}')
        return stages[sid]['outputs'][name]['type']

    for sid, stage in stages.items():
        if 'agent' in stage and stage['agent'] not in doc['agents']:
            raise ValidationError(f'{sid}: undeclared agent {stage["agent"]}')
        deps = stage.get('depends_on', [])
        if any(dep not in ancestors for dep in deps):
            raise ValidationError(f'{sid}: dependencies must name earlier stages')
        ancestors[sid] = set(deps)
        for dep in deps:
            ancestors[sid].update(ancestors[dep])
        for name, binding in stage['inputs'].items():
            if 'workflow_input' in binding:
                source = binding['workflow_input']
                if source not in doc['inputs']:
                    raise ValidationError(f'{sid}.{name}: unknown workflow input {source}')
                type_id = doc['inputs'][source]['type']
            else:
                ref = binding.get('stage_output', binding.get('previous_output'))
                refs = ref if isinstance(ref, list) else [ref]
                types = {output(item) for item in refs}
                if len(types) != 1:
                    raise ValidationError(f'{sid}.{name}: previous outputs must have the same type')
                type_id = next(iter(types))
                if 'stage_output' in binding and ref.split('.')[0] not in deps:
                    raise ValidationError(f'{sid}.{name}: source must be a direct dependency')
            if name in stage['outputs'] and stage['outputs'][name]['type'] != type_id:
                raise ValidationError(f'{sid}.{name}: input and output types must match')
        # Local executor wiring is checked independently of registry resolution.
        for call in executor_invocations(stage):
            is_loop = "iterate" in stage
            available = stage["outputs"] if is_loop else stage["inputs"]
            source = "iteration_state" if is_loop else "input"
            for binding in call["inputs"].values():
                if binding[source] not in available:
                    raise ValidationError(f"{sid}: unknown {source} {binding[source]}")
        if "iterate" in stage:
            loop = stage["iterate"]
            if set(loop["initial"]) != set(stage["outputs"]) or set(loop["carry"]) != set(stage["outputs"]):
                raise ValidationError(f"{sid}: initial, carry and outputs must have identical state ports")
            for name, binding in loop["initial"].items():
                source = binding["input"]
                if source not in stage["inputs"]:
                    raise ValidationError(f"{sid}: unknown initial input {source}")
                origin = stage["inputs"][source]
                if "workflow_input" in origin:
                    initial_type = doc["inputs"][origin["workflow_input"]]["type"]
                else:
                    refs = origin.get("stage_output", origin.get("previous_output"))
                    initial_type = output(refs[0] if isinstance(refs, list) else refs)
                if initial_type != stage["outputs"][name]["type"]:
                    raise ValidationError(f"{sid}: initial state type mismatch for {name}")
            limit = loop.get("max_iterations")
            if isinstance(limit, dict) and limit["input"] not in stage["inputs"]:
                raise ValidationError(f"{sid}: unknown iteration limit input")
        ref = stage.get('refinement')
        if ref is None:
            continue
        target = ref['target']
        if target != sid and target not in ancestors[sid]:
            raise ValidationError(f'{sid}: refinement target must be self or a dependency ancestor')
        if 'feedback' in ref:
            feedback = ref['feedback']
            target_stage, target_input = feedback['input'].split('.')
            if target_stage != target or target_input not in stages[target]['inputs']:
                raise ValidationError(f'{sid}: feedback must address an input on its target')
            source = f'{sid}.{feedback["output"]}'
            output(source)
            previous = stages[target]['inputs'][target_input].get('previous_output', [])
            previous = previous if isinstance(previous, list) else [previous]
            if source not in previous:
                raise ValidationError(f'{sid}: feedback must match target previous_output')
    for sid, stage in stages.items():
        ref = stage.get('refinement')
        if ref is None or 'owner' not in ref['budget']:
            continue
        owner = ref['budget']['owner']
        if owner != sid and owner not in ancestors[sid]:
            raise ValidationError(f'{sid}: budget owner must be self or a dependency ancestor')
        owner_ref = stages[owner].get('refinement')
        if (owner_ref is None or owner_ref['budget'].get('owner', owner) != owner
                or owner_ref['target'] != ref['target']):
            raise ValidationError(f'{sid}: budget owner must directly own a budget for the same target')
    for binding in doc['outputs'].values():
        output(binding['stage_output'])
    return doc


def main():
    import argparse
    import sys

    parser = argparse.ArgumentParser(description='Validate prism-workflow/v1 YAML and graph semantics. Does not resolve implementations.')
    parser.add_argument('files', nargs='+', type=Path)
    args = parser.parse_args()
    failed = False
    for path in args.files:
        try:
            validate_graph(load_yaml(path))
        except (ValidationError, OSError, UnicodeError, RecursionError) as exc:
            print(f'{path}: INVALID: {exc}', file=sys.stderr)
            failed = True
        else:
            print(f'{path}: valid declaration (implementation bindings not checked)')
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
