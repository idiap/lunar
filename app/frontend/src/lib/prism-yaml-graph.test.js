// SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
// SPDX-License-Identifier: Apache-2.0
import assert from 'node:assert/strict';
import test from 'node:test';
import { prismYamlGraph } from './prism-yaml-graph.js';
const stage = (id, executor) => ({ id, ...executor, inputs: { value: { workflow_input: 'value' } }, outputs: { value: { type: 'Value' } }, goal: { id: 'valid' }, laws: [] });
const invocation = (workflow) => ({ workflow, inputs: { value: { input: 'value' } } });
const declaration = (id, stages) => ({ schema: 'prism-workflow/v1', id, inputs: { value: { type: 'Value' } }, stages, outputs: { value: { stage_output: `${stages.at(-1).id}.value` } } });
function valid(graph) {
  const ids = new Set(graph.nodes.map((node) => node.id));
  assert.equal(ids.size, graph.nodes.length);
  assert.ok(graph.edges.every((edge) => ids.has(edge.source) && ids.has(edge.target)));
}
test('expands nested and repeated calls with distinct invocation identities', () => {
  const leaf = declaration('leaf', [stage('work', { agent: 'Worker' })]);
  const child = declaration('child', [stage('nested', { invoke: invocation('leaf') })]);
  const root = declaration('root', [stage('first', { invoke: invocation('child') }), stage('second', { invoke: invocation('child') })]);
  const graph = prismYamlGraph(root, { child, leaf });
  valid(graph);
  assert.equal(graph.nodes.filter((node) => node.method === 'Worker').length, 2);
  assert.ok(graph.nodes.some((node) => node.invocation_path?.length === 5));
});
test('folds ancestor cycles but expands conditional and iteration bodies', () => {
  const root = declaration('root', [stage('choose', { select: { condition: { id: 'condition' }, then: { invoke: invocation('root') }, else: { invoke: invocation('child') } } })]);
  const child = declaration('child', [stage('loop', { iterate: { while: { id: 'more' }, body: { invoke: invocation('leaf') } } })]);
  const leaf = declaration('leaf', [stage('work', { agent: 'Worker' })]);
  const graph = prismYamlGraph(root, { child, leaf });
  valid(graph);
  assert.equal(graph.nodes.filter((node) => node.label?.startsWith('Recursive call')).length, 1);
  assert.equal(graph.nodes.filter((node) => node.method === 'Worker').length, 1);
  assert.ok(graph.edges.some((edge) => edge.kind === 'repeat' && edge.label === 'While more'));
});
