// SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
//
// SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
// Neuro-symbolic AI Group
//
// SPDX-License-Identifier: Apache-2.0
import assert from 'node:assert/strict';
import test from 'node:test';
import { layoutComplexGraph, mainLabel, retryEdgeGeometry } from './prism-viewer.js';

test('renders each parsed logical operation in its own box without an access box', () => {
  const graph = {
    nodes: [
      {id:'first',kind:'occurrence',method:'generic_wrapper',tool_operations:[{name:'source.fetch'}]},
      {id:'second',kind:'occurrence',method:'another_wrapper',tool_operations:[{name:'report.render'}]},
    ],
    edges: [
      {source:'first',target:'second',kind:'control',label:'sequence'},
    ],
  };
  assert.deepEqual(graph.nodes.map(mainLabel),['source.fetch','report.render']);
  const rendered = layoutComplexGraph({graph});
  assert.deepEqual(rendered.nodes.map(node => node.data.label),['source.fetch','report.render']);
  assert.equal(rendered.nodes.length,2);
  assert.ok(rendered.nodes.every(node => node.data.role === 'process'));
  assert.deepEqual(rendered.edges.map(edge => [edge.source,edge.target]),graph.edges.map(edge => [edge.source,edge.target]));
  graph.nodes[0].tool_operations[0].name = 'source.refresh';
  assert.equal(mainLabel(graph.nodes[0]),'source.refresh');
  assert.equal(layoutComplexGraph({graph}).nodes[0].data.label,'source.refresh');
});

test('layout preserves source graph endpoints and adds no inferred topology', () => {
  const workflow = { source_text: '# Adaptive feedback iteration loop', graph: {
    reasoning: 'ReviewFeedbackLoop',
    nodes: [
      {id:'request',kind:'input',output_type:'Request'},
      {id:'a',kind:'occurrence',method:'Review',certificate:'Criteria'},
      {id:'b',kind:'occurrence',method:'Review'},
      {id:'c',kind:'occurrence',method:'Synthesize'},
      {id:'__result__',kind:'result',output_type:'Report'},
    ],
    edges: [
      {source:'request',target:'a',kind:'data'},
      {source:'request',target:'b',kind:'data'},
      {source:'a',target:'c',kind:'data'},
      {source:'b',target:'c',kind:'data'},
      {source:'c',target:'__result__',kind:'return'},
    ],
  }};
  const rendered = layoutComplexGraph(workflow);
  assert.deepEqual(rendered.nodes.map(n => n.id), workflow.graph.nodes.map(n => n.id));
  assert.deepEqual(rendered.edges.map(e => [e.source,e.target]), workflow.graph.edges.map(e => [e.source,e.target]));
  assert.ok(rendered.nodes.every(n => !n.data.synthetic));
  assert.deepEqual(layoutComplexGraph(workflow), rendered);
});

test('declared parallel blocks reuse module frames and sigma joins without changing edges', () => {
  const workflow = { graph: {
    nodes: [
      {id:'input',kind:'input',output_type:'Request'},
      {id:'fork',kind:'topology',label:'Parallel',topology_kind:'parallel',topology_role:'fork',members:['left','right'],join_id:'join'},
      {id:'left',kind:'occurrence',method:'ConstructCausalModel',output_type:'CausalModel'},
      {id:'right',kind:'occurrence',method:'ContrastContexts',output_type:'ContextContrast'},
      {id:'join',kind:'topology',label:'Parallel join',topology_kind:'parallel',topology_role:'join',parallel_id:'fork'},
      {id:'result',kind:'result',output_type:'Report'},
    ],
    edges: [
      {source:'input',target:'fork',kind:'control',label:'sequence'},
      {source:'fork',target:'left',kind:'control',label:'parallel'},
      {source:'fork',target:'right',kind:'control',label:'parallel'},
      {source:'left',target:'join',kind:'control',label:'join'},
      {source:'right',target:'join',kind:'control',label:'join'},
      {source:'join',target:'result',kind:'control',label:'complete'},
    ],
  }};
  const original = structuredClone(workflow);
  const rendered = layoutComplexGraph(workflow);
  const frame = rendered.nodes.find(n => n.data.role === 'module');
  assert.equal(frame.data.label, 'Convergent module 1');
  assert.deepEqual(frame.data.members, ['left','right']);
  assert.equal(rendered.nodes.find(n => n.id === 'join').data.role, 'aggregate');
  assert.equal(rendered.nodes.find(n => n.id === 'join').data.label, 'Σ');
  for (const id of frame.data.members) {
    const node = rendered.nodes.find(n => n.id === id);
    assert.ok(node.position.x > frame.position.x);
    assert.ok(node.position.y > frame.position.y);
    assert.ok(node.position.x + node.width < frame.position.x + frame.style.width);
    assert.ok(node.position.y + node.height < frame.position.y + frame.style.height);
  }
  assert.equal(rendered.edges.find(e => e.target === 'join').data.role, 'converging');
  assert.equal(rendered.edges.find(e => e.source === 'join').data.label, 'integrated signal');
  assert.deepEqual(rendered.edges.map(e => [e.source,e.target]), workflow.graph.edges.map(e => [e.source,e.target]));
  assert.deepEqual(layoutComplexGraph(workflow), rendered);
  assert.deepEqual(workflow, original);
});

test('all reasoning blocks have distinct selectable options, including duplicate names', async () => {
  const { reasoningOptions } = await import('./prism-viewer.js');
  const options = reasoningOptions({workflows:[
    {id:'first',label:'Review',source:'repository/first.prism'},
    {id:'second',label:'Review',source:'repository/second.prism'},
    {id:'third',label:'OtherReasoning',source:'repository/first.prism'},
  ]});
  assert.deepEqual(options, [
    {value:'first',label:'Review · repository/first.prism'},
    {value:'second',label:'Review · repository/second.prism'},
    {value:'third',label:'OtherReasoning'},
  ]);
});

test('executable declarations cannot masquerade as reasoning views', async () => {
  const { validatePrismBundle } = await import('./prism-viewer.js');
  assert.throws(() => validatePrismBundle({kind:'prism-viewer-bundle',schema_version:1,
    projects:[{id:'project',workflows:[{id:'execution',graph:{scope:'executable-workflow',nodes:[],edges:[]}}]}],
  }), /reasoning blocks/);
});

test('eight PRISM tool boxes render retries as backward arrows without repeat or failure boxes', () => {
  const stages = ['problem_framing','mechanism_proposing','assembly_compilation','structure_validation',
    'simulation_optimization','interpretation','feasibility_assessment','reporting'];
  const forward = stages.slice(1).map((target,index) => ({source:stages[index],target,kind:'control',label:''}));
  const repeats = [
    ['mechanism_proposing','mechanism_proposing'], ['structure_validation','mechanism_proposing'],
    ['feasibility_assessment','simulation_optimization'], ['feasibility_assessment','mechanism_proposing'],
    ['reporting','reporting'],
  ].map(([source,target]) => ({source,target,kind:'repeat',label:'refinement_policy'}));
  const workflow = {graph:{scope:'executable-workflow',failure:'WorkflowFailure',nodes:stages.map(id => ({id,kind:'occurrence',method:id,input_type:'State',output_type:'State'})),edges:[...forward,...repeats]}};
  const rendered = layoutComplexGraph(workflow);
  assert.equal(rendered.nodes.length,8);
  const stageNodes = rendered.nodes.filter(node => stages.includes(node.id));
  assert.ok(stageNodes.every(node => node.type === 'systemNode' && node.data.role === 'process'));
  assert.deepEqual(stageNodes.map(node => node.id),stages);
  assert.deepEqual(rendered.edges.map(edge => [edge.source,edge.target]),workflow.graph.edges.map(edge => [edge.source,edge.target]));
  assert.equal(rendered.edges.filter(edge => edge.data.role === 'iteration').length,5);
  const positions = new Map(rendered.nodes.map(node => [node.id,node.position.x]));
  assert.ok(rendered.edges.filter(edge => edge.data.role === 'iteration').every(edge => positions.get(edge.source) >= positions.get(edge.target)));
  assert.ok(rendered.edges.filter(edge => edge.data.role === 'iteration').every(edge => edge.sourceHandle === 'top-source' && edge.targetHandle === 'top-target'));
});

test('retry curves approach targets from outside their top border, including self-loops', () => {
  for (const endpoints of [
    {sourceX:900,sourceY:100,targetX:200,targetY:400},
    {sourceX:900,sourceY:400,targetX:200,targetY:100},
    {sourceX:200,sourceY:100,targetX:200,targetY:100,selfLoop:true},
  ]) {
    const curve = retryEdgeGeometry(endpoints);
    assert.ok(curve.control1.y < endpoints.sourceY);
    assert.ok(curve.control2.y < endpoints.targetY);
    assert.ok(curve.labelY < Math.min(endpoints.sourceY,endpoints.targetY));
    assert.ok(curve.path.endsWith(`${endpoints.targetX} ${endpoints.targetY}`));
  }
});
