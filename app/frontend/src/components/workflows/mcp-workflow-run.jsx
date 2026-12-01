// SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
//
// SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
// Neuro-symbolic AI Group
//
// SPDX-License-Identifier: Apache-2.0
import { useEffect, useId, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Plus, History, CircleCheck, CircleX, Clock, CircleMinus } from "lucide-react";
import { AssetRow } from "@/components/asset-row";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { reasoningSteps } from "@/lib/workflow-reasoning";
import "@/styles/packages.css";
import { CheckboxField } from "@/components/ui/checkbox";
import { SchemaForm } from "@/components/ui/schema-form";
import { BackButton } from "@/components/back-button";
import { PageTabs } from "@/components/page-tabs";
import { TabsContent } from "@/components/ui/tabs";
import { SourceWorkflowGraph } from "./source-workflow-graph";
import "@/styles/prism-viewer.css";
import { PageHeader } from "@/components/page-header";
import { EmptyState, LoadingState, Spinner } from "@/components/feedback";
import { api } from "@/lib/api";
import { inputLabel } from "@/lib/input-guidance";
import { schemaFormValidator } from "@/lib/schema-form";

const labels = { running: "Running", completed: "Completed", failed: "Failed", cancelled: "Cancelled", blocked: "Blocked", pending: "Pending", queued: "Pending", started: "Running" };
function RunStatus({ state }) {
  const status = state?.toLowerCase();
  const tone = status === "completed" ? "success" : status === "failed" || status === "blocked" ? "error" : ["pending", "queued", "running", "started"].includes(status) ? "pending" : "neutral";
  const Icon = { success: CircleCheck, error: CircleX, pending: Clock, neutral: CircleMinus }[tone];
  return <span className={`run-status run-status--${tone}`}><Icon aria-hidden="true" />{labels[status] || state}</span>;
}
const basePath = (id) => `/api/mcp-connections/${encodeURIComponent(id)}`;
const runPath = (connectionId, runId) => `${basePath(connectionId)}/runs/${encodeURIComponent(runId)}`;
const runLink = (run) => run.detail_url || `/prism?${new URLSearchParams({ connection_id: run.connection_id, run_id: run.id })}`;
function initialInput(schema, root, seen = new Set()) {
  if (!schema || typeof schema !== "object") return undefined;
  if (Object.hasOwn(schema, "default")) return structuredClone(schema.default);
  if (schema.$ref?.startsWith("#/") && !seen.has(schema.$ref)) {
    seen.add(schema.$ref);
    const target = decodeURIComponent(schema.$ref.slice(2)).split("/").reduce((value, name) => value?.[name.replaceAll("~1", "/").replaceAll("~0", "~")], root);
    return initialInput(target, root, seen);
  }
  const type = Array.isArray(schema.type) ? schema.type.find((name) => name !== "null") : schema.type;
  if (type === "object" || schema.properties) return {};
  if (type === "array") return [];
  if (type === "boolean") return false;
  if (type === "string") return "";
  return undefined;
}
function mergeRuns(current, incoming) {
  const rows = new Map(current.map((run) => [run.id, run]));
  for (const run of incoming) {
    const saved = rows.get(run.id);
    if (!saved || saved.state === "running" || run.state !== "running") rows.set(run.id, run);
  }
  return [...rows.values()].sort((a, b) => new Date(b.created_at) - new Date(a.created_at) || b.id.localeCompare(a.id));
}

export function McpRunEvidence({ run }) {
  const result = run.result;
  const steps = reasoningSteps(result);
  return <section className="mcp-run-evidence" aria-label="Reasoning log">
    <div className="mcp-run-history-heading"><RunStatus state={run.state} /><time dateTime={run.created_at}>{new Date(run.created_at).toLocaleString()}</time></div>
    {(run.error || result?.runtime?.reason) && <p role="alert">{run.error || result.runtime.reason}</p>}
    {run.state === "cancelled" && <p>Lunar stopped waiting for this run. The MCP server controls cancellation of its native operation.</p>}
    {run.state === "blocked" && <p role="status">The source workflow is blocked. Review its recorded checks before preparing another invocation.</p>}
    {run.state === "running" && <p role="status">This run is in progress. Recorded agent calls will appear when the server returns them.</p>}
    {steps.length ? <ol className="agent-step-list" aria-label="Agent calls in execution order">{steps.map((step, index) => <li key={step.id}>
      <details className="agent-step">
        <summary><span className="agent-step-number">{index + 1}</span><span className="asset-copy"><strong>{step.name}</strong>{step.timestamp && <small className="agent-step-meta"><time dateTime={step.timestamp}>{new Date(step.timestamp).toLocaleTimeString()}</time></small>}</span></summary>
        <div className="agent-step-content">
          {step.error && <p role="alert">{step.error}</p>}
          {step.inputs != null && <section><h3>Inputs</h3><pre>{JSON.stringify(step.inputs, null, 2)}</pre></section>}
          {step.outputs != null && <section><h3>Output</h3><pre>{JSON.stringify(step.outputs, null, 2)}</pre></section>}
          {step.inputs == null && step.outputs == null && !step.error && <p>No input or output details were recorded for this call.</p>}
        </div>
      </details>
    </li>)}</ol> : run.state !== "running" && <EmptyState icon={History} title="No agent calls recorded" description="This run did not return an agent execution log." />}
    {result?.outputs != null && <section className="workflow-result" aria-label="Workflow outputs"><h2>Workflow result</h2><pre>{JSON.stringify(result.outputs, null, 2)}</pre></section>}
  </section>;
}

export function McpWorkflowRun({ connectionId, revisionId, workflow }) {
  const formId = useId();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [schema, setSchema] = useState(null);
  const [schemaError, setSchemaError] = useState(null);
  const [connection, setConnection] = useState(null);
  const [connectionError, setConnectionError] = useState(null);
  const [runs, setRuns] = useState([]);
  const [historyError, setHistoryError] = useState(null);
  const [historyLoaded, setHistoryLoaded] = useState(false);
  const [inputs, setInputs] = useState({});
  const [included, setIncluded] = useState({});
  const [nullInputs, setNullInputs] = useState({});
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);
  const [reload, setReload] = useState(0);
  const [schemaRetry, setSchemaRetry] = useState(0);
  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    setSchema(null); setSchemaError(null); setInputs({}); setIncluded({}); setNullInputs({});
    if (workflow.runnable) {
      const query = new URLSearchParams({ revision_id: revisionId, workflow_id: workflow.id });
      api(`${basePath(connectionId)}/input-schema?${query}`, { accountScoped: true, signal: controller.signal })
        .then((value) => {
          if (!active) return;
          if (value.revision_id !== revisionId || value.workflow_id !== workflow.id) throw new Error("The input schema does not match this workflow revision.");
          setSchema(value.input_schema);
          const defaults = Object.fromEntries((value.input_schema.required || []).map((name) => [name, initialInput(value.input_schema.properties[name], value.input_schema)]).filter(([, item]) => item !== undefined));
          setInputs(defaults);
          setNullInputs(Object.fromEntries(Object.entries(defaults).filter(([, item]) => item === null).map(([name]) => [name, true])));
        }).catch((failure) => { if (active) setSchemaError(failure); });
    }
    return () => { active = false; controller.abort(); };
  }, [connectionId, revisionId, workflow.id, workflow.runnable, schemaRetry]);
  useEffect(() => {
    let active = true;
    let timer;
    const controller = new AbortController();
    async function refresh() {
      const [status, history] = await Promise.allSettled([
        api(basePath(connectionId), { accountScoped: true, signal: controller.signal }),
        api(`${basePath(connectionId)}/runs`, { accountScoped: true, signal: controller.signal }),
      ]);
      if (!active) return;
      if (status.status === "fulfilled") { setConnection(status.value); setConnectionError(null); }
      else { setConnection(null); setConnectionError(status.reason); }
      if (history.status === "fulfilled") {
        setRuns((previous) => mergeRuns(previous, history.value.runs.filter((run) => run.connection_id === connectionId && run.workflow_id === workflow.id)));
        setHistoryError(null);
      } else setHistoryError(history.reason);
      setHistoryLoaded(true);
      timer = window.setTimeout(refresh, 2500);
    }
    refresh();
    return () => { active = false; controller.abort(); window.clearTimeout(timer); };
  }, [connectionId, workflow.id, reload]);
  const optional = Object.keys(schema?.properties || {}).filter((name) => !schema.required?.includes(name));
  const nullable = schema ? Object.entries(schema.properties || {}).filter(([name, value]) => (schema.required?.includes(name) || included[name]) && schemaFormValidator.isValid(value, null, schema)).map(([name]) => name) : [];
  const visibleSchema = useMemo(() => {
    if (!schema) return null;
    const properties = Object.fromEntries(Object.entries(schema.properties || {}).filter(([name]) => schema.required?.includes(name) || included[name]));
    return { ...schema, properties, required: Object.keys(properties) };
  }, [schema, included]);
  const available = connection?.sync_state === "ready" && connection.revision_id === revisionId;
  const activeRun = runs.find((run) => run.state === "running");
  async function startRun(values) {
    if (!available || !workflow.runnable || submitting || activeRun) return;
    setSubmitting(true); setError(null);
    try {
      const submitted = Object.fromEntries(Object.entries(values).filter(([name]) => Object.hasOwn(visibleSchema.properties, name)));
      const run = await api(`${basePath(connectionId)}/runs`, { accountScoped: true, method: "POST", body: JSON.stringify({ workflow_id: workflow.id, revision_id: revisionId, inputs: submitted, background: true }) });
      setRuns((previous) => mergeRuns(previous, [run])); setOpen(false);
      navigate(runLink(run));
      setReload((value) => value + 1);
    } catch (failure) { setError(failure); setReload((value) => value + 1); }
    finally { setSubmitting(false); }
  }
  return <section className="mcp-workflow-run">
    <BackButton to="/prism" />
    <PageHeader title={workflow.name} actions={workflow.runnable && <Button onClick={() => setOpen(true)}><Plus aria-hidden="true" />New Run</Button>} />
    <PageTabs defaultValue="runs" label="Workflow views" tabs={[{ value: "workflow", label: "Workflow", id: "graph-tab" }, { value: "runs", label: "Runs" }]}>
      <TabsContent value="workflow" className="prism-workbench">
        <SourceWorkflowGraph workflow={workflow} />
      </TabsContent>
      <TabsContent value="runs">
    <section className="asset-list" aria-label="Workflow runs">
      {historyError && <p role="alert">Could not load run history. {historyError.message} <Button variant="outline" onClick={() => setReload((value) => value + 1)}>Retry</Button></p>}
      {!historyLoaded && <LoadingState label="Loading runs…" />}
      {historyLoaded && !historyError && !runs.length && <EmptyState icon={History} title="No runs yet" description="Start a new run to see its progress and reasoning log here." />}
      {runs.map((run) => <AssetRow key={run.id} href={runLink(run)} icon={History} title={`Run · ${new Date(run.created_at).toLocaleString()}`} description={<RunStatus state={run.state} />} date={run.created_at} />)}
    </section>
      </TabsContent>
    </PageTabs>
    <Dialog open={open} onOpenChange={(value) => { if (!submitting) setOpen(value); }}>
      <DialogContent className="mcp-new-run-dialog">
        <DialogHeader><DialogTitle>New Run</DialogTitle><DialogDescription>Set the input parameters for {workflow.name}.</DialogDescription></DialogHeader>
        <div className="mcp-new-run-fields">
      {connectionError ? <p role="status">Connection unavailable. {connectionError.message}</p> : !connection ? <Spinner label="Checking connection…" /> : connection.sync_state !== "ready" ? <p role="status">Connection {connection.sync_state}. {connection.error}</p> : !available ? <p role="status">This revision is no longer active. <Link to="/prism">Browse current workflows</Link>.</p> : null}
      {schemaError ? <div role="alert"><p>{schemaError.message}</p><Button variant="outline" onClick={() => setSchemaRetry((value) => value + 1)}>Retry input schema</Button></div> : !schema ? <LoadingState label="Loading workflow inputs…" /> : <>
        {!!optional.length && <fieldset className="mcp-optional-inputs"><legend>Optional inputs</legend>{optional.map((name) => <CheckboxField key={name} checked={Boolean(included[name])} disabled={!available || submitting || Boolean(activeRun)} onChange={(event) => {
          const enabled = event.target.checked;
          setIncluded((value) => ({ ...value, [name]: enabled }));
          const value = enabled ? initialInput(schema.properties[name], schema) : undefined;
          setInputs((current) => ({ ...Object.fromEntries(Object.entries(current).filter(([key]) => key !== name)), ...(value !== undefined ? { [name]: value } : {}) }));
          setNullInputs((current) => ({ ...current, [name]: value === null }));
        }}>Include {inputLabel(name)}</CheckboxField>)}</fieldset>}
        {!!nullable.length && <fieldset className="mcp-optional-inputs"><legend>Nullable inputs</legend>{nullable.map((name) => <CheckboxField key={name} checked={Boolean(nullInputs[name])} disabled={!available || submitting || Boolean(activeRun)} onChange={(event) => {
          const selected = event.target.checked;
          setNullInputs((current) => ({ ...current, [name]: selected }));
          setInputs((current) => ({ ...Object.fromEntries(Object.entries(current).filter(([key]) => key !== name)), ...(selected ? { [name]: null } : {}) }));
        }}>Use null for {inputLabel(name)}</CheckboxField>)}</fieldset>}
        <SchemaForm id={formId} schema={visibleSchema} value={inputs} onChange={setInputs} onSubmit={startRun} managedFields={nullable.filter((name) => nullInputs[name])} guidedInputs={false} disabled={!available || submitting || Boolean(activeRun)}>
          <Button type="submit" disabled={!available || submitting || Boolean(activeRun)}>{submitting ? <Spinner label="Starting workflow…" /> : "Run workflow"}</Button>
        </SchemaForm>
      </>}
        {error && <p role="alert">{error.message}</p>}
        </div>
      </DialogContent>
    </Dialog>
  </section>;
}

export function ConnectedRunDetail({ connectionId, runId }) {
  const [run, setRun] = useState(null);
  const [error, setError] = useState(null);
  const [reload, setReload] = useState(0);
  const [cancelling, setCancelling] = useState(false);
  useEffect(() => {
    let active = true;
    let timer;
    const controller = new AbortController();
    async function refresh() {
      try {
        const value = await api(runPath(connectionId, runId), { accountScoped: true, signal: controller.signal });
        if (!active) return;
        setRun((previous) => mergeRuns(previous ? [previous] : [], [value])[0]); setError(null);
        if (value.state === "running") timer = window.setTimeout(refresh, 2500);
      } catch (failure) { if (active) setError(failure); }
    }
    refresh();
    return () => { active = false; controller.abort(); window.clearTimeout(timer); };
  }, [connectionId, runId, reload]);
  async function cancel() {
    setCancelling(true);
    try { const value = await api(`${runPath(connectionId, runId)}/cancel`, { accountScoped: true, method: "POST" }); setRun(value); setError(null); }
    catch (failure) { setError(failure); }
    finally { setCancelling(false); setReload((value) => value + 1); }
  }
  return <section className="mcp-workflow-run"><BackButton to={run ? `/prism?${new URLSearchParams({ connection_id: connectionId, revision_id: run.revision_id, workflow: run.workflow_id })}` : "/prism"} /><PageHeader title="Reasoning log" actions={run?.can_cancel && <Button variant="outline" onClick={cancel} disabled={cancelling}>{cancelling ? <Spinner label="Cancelling…" /> : "Cancel run"}</Button>} />
    {error && <p role="alert">{error.message}</p>}
    {!run && !error && <LoadingState label="Loading workflow run…" />}
    {error && <Button variant="outline" onClick={() => setReload((value) => value + 1)}>Retry</Button>}
    {run && <McpRunEvidence run={run} />}
  </section>;
}
