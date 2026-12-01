// SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
// SPDX-License-Identifier: Apache-2.0
import { useMemo, useState } from 'react';
import { WorkflowGraph } from '@/components/prism/workflow-graph';
import { EmptyState } from '@/components/feedback';
import { prismYamlGraph } from '@/lib/prism-yaml-graph';

export function SourceWorkflowGraph({ workflow }) {
  const [selected, setSelected] = useState(workflow.contract?.id);
  const declarations = workflow.declarations || {};
  const document = declarations[selected] || workflow.contract;
  const projected = useMemo(() => document?.schema === 'prism-workflow/v1'
    ? { ...workflow, id: document.id, label: document.name || document.id, graph: prismYamlGraph(document, workflow.declarations) }
    : workflow, [workflow, document]);
  if (!projected.graph) return <EmptyState title="Workflow representation unavailable" description="This source has not provided a PRISM workflow representation." />;
  return <>
    {Object.keys(declarations).length > 1 && <label>Workflow declaration <select aria-label="Workflow declaration" value={selected} onChange={(event) => setSelected(event.target.value)}>
      {Object.values(declarations).map((item) => <option key={item.id} value={item.id}>{item.name || item.id}</option>)}
    </select></label>}
    <WorkflowGraph key={projected.id} workflow={projected} />
  </>;
}
