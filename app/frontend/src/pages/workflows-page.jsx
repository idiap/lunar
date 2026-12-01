// SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
//
// SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
// Neuro-symbolic AI Group
//
// SPDX-License-Identifier: Apache-2.0
import { ChevronRight, Workflow } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { BackButton } from "@/components/back-button";
import { EmptyState, LoadingState, PageError } from "@/components/feedback";
import { PageHeader } from "@/components/page-header";
import { RunWorkflow } from "@/components/prism/run-workflow";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { useWorkflowSources, useWorkflowGroup, useConnectionCatalog } from "@/lib/use-source-catalog";
import { PrismPage } from "@/pages/prism-page";
import { api } from "@/lib/api";
import { McpWorkflowRun, ConnectedRunDetail } from "@/components/workflows/mcp-workflow-run";
import "@/styles/prism-viewer.css";

function RegisteredWorkflow({ id }) {
  const [items, setItems] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    let active = true;
    api("/api/prism/workflows").then((result) => { if (active) setItems(result); })
      .catch((failure) => { if (active) setError(failure); });
    return () => { active = false; };
  }, [id]);
  if (error) return <PageError error={error} />;
  if (!items) return <LoadingState label="Loading workflow…" />;
  const workflow = items.find((item) => item.id === id);
  if (!workflow) return <EmptyState title="Workflow not found" description="This workflow is absent from the selected package version." />;
  return <section><BackButton to="/prism" /><PageHeader title={workflow.name || workflow.id} /><RunWorkflow key={id} workflow={{ ...workflow, label: workflow.name }} /></section>;
}

function ConnectedWorkflow({ connectionId, revisionId, workflowId }) {
  const { value, error } = useConnectionCatalog(connectionId, revisionId);
  if (error) return <PageError error={error} />;
  if (!value) return <LoadingState label="Loading workflow…" />;
  const item = value.inventory.workflows.find((workflow) => workflow.id === workflowId);
  if (!item) return <EmptyState title="Workflow not found" description="This workflow is absent from the selected connection revision." />;
  return <McpWorkflowRun key={`${connectionId}:${value.id}:${item.id}`} connectionId={connectionId} revisionId={value.id} workflow={item} />;
}

function WorkflowGroup({ source }) {
  const [open, setOpen] = useState(false);
  const [requested, setRequested] = useState(false);
  const { value, error } = useWorkflowGroup(source.id, requested);
  const group = value?.groups[0];
  const count = group?.workflows.length ?? source.workflow_count;
  const label = source.kind === "mcp" ? "MCP connection" : "Imported package";
  return <Collapsible className="skill-branch skill-role" open={open} onOpenChange={(next) => {
    setOpen(next);
    if (next) setRequested(true);
  }}>
    <CollapsibleTrigger className="skill-branch-trigger">
      <ChevronRight className="skill-disclosure-chevron" aria-hidden="true" />
      <span>{source.name}</span><small>{label}{count != null ? ` · ${count} workflows` : ""}</small>
    </CollapsibleTrigger>
    <CollapsibleContent className="skill-branch-content">
      {open && <>
        {(group?.error || source.error) && <p role="status">{group?.error || source.error}</p>}
        {error ? <PageError error={error} /> : !group ? <LoadingState label="Loading workflows…" /> : <>
          {group.workflows.map((workflow) => <Link key={workflow.id} className="skill-leaf" to={workflow.detail_url}>
            <span className="asset-icon"><Workflow aria-hidden="true" /></span>
            <span className="skill-row-copy"><strong>{workflow.name}</strong><small>{workflow.description}</small>{workflow.runtime_status && <small>{source.available === false ? "Unavailable" : workflow.runnable ? "Runnable" : "Inspection only"} · {workflow.conversion_status}</small>}</span>
            <ChevronRight className="row-chevron" aria-hidden="true" />
          </Link>)}
          {!group.workflows.length && <p>No workflows available in this source.</p>}
        </>}
      </>}
    </CollapsibleContent>
  </Collapsible>;
}

function WorkflowGroups() {
  const { value, error } = useWorkflowSources();
  if (error) return <PageError error={error} />;
  if (!value) return <LoadingState label="Loading workflows…" />;
  return <>
    <PageHeader title="Workflows" />
    {!value.groups.length && <EmptyState icon={Workflow} title="No workflows available" description="Import a package or add an MCP connection in Packages." />}
    <section className="skills-tree" aria-label="Workflows by package or connection">
      {value.groups.map(({ source }) => <WorkflowGroup key={`${source.id}:${source.revision_id}`} source={source} />)}
    </section>
  </>;
}

export function WorkflowsPage() {
  const [params] = useSearchParams();
  if (params.get("connection_id") && params.get("run_id")) return <ConnectedRunDetail key={`${params.get("connection_id")}:${params.get("run_id")}`} connectionId={params.get("connection_id")} runId={params.get("run_id")} />;
  if (params.get("connection_id")) return <ConnectedWorkflow key={`${params.get("connection_id")}:${params.get("revision_id")}:${params.get("workflow")}`} connectionId={params.get("connection_id")} revisionId={params.get("revision_id")} workflowId={params.get("workflow")} />;
  if (params.get("registered_workflow")) return <RegisteredWorkflow id={params.get("registered_workflow")} />;
  if (params.get("workflow") || params.get("project")) return <PrismPage />;
  return <WorkflowGroups />;
}
