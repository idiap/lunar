// SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
// SPDX-License-Identifier: Apache-2.0

function declarationGraph(document) {
  const nodes = [];
  const edges = [];
  const stages = new Map(document.stages.map((stage) => [stage.id, stage]));
  const typeOf = (ref) => { const [id, port] = ref.split('.'); return stages.get(id)?.outputs[port]?.type; };
  const edge = (source, target, kind, label, type) => edges.push({ id: `edge-${edges.length}`, source, target, kind, label, value_type: type });
  for (const [name, port] of Object.entries(document.inputs)) nodes.push({ id: `input:${name}`, kind: 'input', label: name, output_type: port.type });
  for (const stage of document.stages) {
    const executor = stage.agent || stage.invoke?.workflow || (stage.select ? `Select: ${stage.select.condition.id}` : `Iterate: ${stage.iterate.while.id}`);
    nodes.push({ id: stage.id, kind: 'occurrence', method: stage.name || executor, alias: stage.id,
      input_type: Object.keys(stage.inputs).join(', '), output_type: Object.values(stage.outputs).map((port) => port.type).join(', '),
      relation: stage.goal.id, commentary: JSON.stringify(stage, null, 2), skills: [] });
    for (const dependency of stage.depends_on || []) edge(dependency, stage.id, 'dependency', 'Depends on');
    for (const [port, source] of Object.entries(stage.inputs)) {
      if (source.workflow_input) edge(`input:${source.workflow_input}`, stage.id, 'data', port, document.inputs[source.workflow_input].type);
      if (source.stage_output) edge(source.stage_output.split('.')[0], stage.id, 'data', `${source.stage_output} → ${port}`, typeOf(source.stage_output));
      if (source.previous_output) for (const ref of [source.previous_output].flat()) edge(ref.split('.')[0], stage.id, 'repeat', `${ref} → ${port} (previous)`, typeOf(ref));
    }
    if (stage.refinement) edge(stage.id, stage.refinement.target, 'repeat', `Refine · ${stage.refinement.budget.max_redirects} redirects`);
  }
  for (const [name, port] of Object.entries(document.outputs)) {
    nodes.push({ id: `output:${name}`, kind: 'result', label: name, output_type: typeOf(port.stage_output) });
    edge(port.stage_output.split('.')[0], `output:${name}`, 'return', name, typeOf(port.stage_output));
  }
  return { nodes, edges };
}

// Expand each invocation instance independently; only ancestor cycles are folded.
export function prismYamlGraph(document, declarations = {}) {
  const nodes = [];
  const edges = [];
  const registry = { ...declarations, [document.id]: document };
  function connect(source, target, kind, label, type) {
    edges.push({ id: `edge-${edges.length}`, source, target, kind, label, value_type: type });
  }
  function expand(current, path, ancestors) {
    const local = declarationGraph(current);
    const id = (name) => JSON.stringify([...path, name]);
    const exits = new Map();
    const calls = current.stages.flatMap((stage) => {
      const branches = stage.invoke ? [['invoke', stage.invoke]]
        : stage.select ? [['then', stage.select.then.invoke], ['else', stage.select.else.invoke]]
        : stage.iterate ? [['body', stage.iterate.body.invoke]] : [];
      if (branches.length) exits.set(stage.id, id(`${stage.id}:return`));
      return branches.map(([branch, invocation]) => ({ stage, branch, invocation }));
    });
    for (const node of local.nodes) nodes.push({ ...node, id: id(node.id), workflow_id: current.id, invocation_path: path });
    for (const [stage, exit] of exits) nodes.push({ id: exit, kind: 'topology', label: `${stage} return`, commentary: 'Return from the selected invocation; conditional branches are alternatives.' });
    for (const edge of local.edges) connect(exits.get(edge.source) || id(edge.source), id(edge.target), edge.kind, edge.label, edge.value_type);
    for (const { stage, branch, invocation } of calls) {
      const child = registry[invocation.workflow];
      const entry = id(stage.id);
      const exit = exits.get(stage.id);
      if (!child || ancestors.has(child.id)) {
        const reference = id(`${stage.id}:${branch}:reference`);
        nodes.push({ id: reference, kind: 'topology', label: `${child ? 'Recursive call' : 'Unresolved workflow'}: ${invocation.workflow}`, commentary: JSON.stringify(invocation, null, 2) });
        connect(entry, reference, 'dependency', branch);
        connect(reference, exit, 'return', 'Returns');
        continue;
      }
      const childPath = [...path, stage.id, branch];
      const childId = (name) => JSON.stringify([...childPath, name]);
      expand(child, childPath, new Set([...ancestors, child.id]));
      for (const [name, binding] of Object.entries(invocation.inputs)) {
        connect(entry, childId(`input:${name}`), 'data', `${branch}: ${binding.input || binding.iteration_state} → ${name}`, child.inputs[name]?.type);
      }
      // Zero-input declarations still have an explicit invocation boundary.
      if (!Object.keys(child.inputs).length) for (const root of child.stages.filter((item) => !item.depends_on?.length)) connect(entry, childId(root.id), 'dependency', branch);
      for (const name of Object.keys(child.outputs)) connect(childId(`output:${name}`), exit, 'return', `${branch}: ${name}`);
      if (!Object.keys(child.outputs).length) {
        for (const terminal of child.stages.filter((item) => !child.stages.some((other) => other.depends_on?.includes(item.id)))) connect(childId(`${terminal.id}${terminal.invoke || terminal.select || terminal.iterate ? ':return' : ''}`), exit, 'return', branch);
        if (!child.stages.length) connect(entry, exit, 'return', branch);
      }
      if (stage.iterate) {
        connect(exit, entry, 'repeat', `While ${stage.iterate.while.id}`);
        connect(entry, exit, 'dependency', 'Condition false · return current state');
      }
    }
  }
  expand(document, [document.id], new Set([document.id]));
  return { nodes, edges };
}
