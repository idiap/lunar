// SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
//
// SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
// Neuro-symbolic AI Group
//
// SPDX-License-Identifier: Apache-2.0
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { McpRunEvidence, McpWorkflowRun } from "./mcp-workflow-run";
import { WorkflowsPage } from "@/pages/workflows-page";
import { api } from "@/lib/api";
import { setSelection } from "@/lib/package-selection";

vi.mock("@/lib/api", () => ({ api: vi.fn() }));
afterEach(() => { cleanup(); vi.resetAllMocks(); setSelection(null); });
const workflow = { id: "qualified-workflow", name: "Native analysis", runnable: true };
const schema = { type: "object", additionalProperties: false, required: ["request"], $defs: {
  packet: { type: "object", required: ["text"], additionalProperties: false, properties: {
    text: { type: "string", minLength: 2, title: "Text" },
    path: { type: "string", title: "Server path", "x-input": { kind: "path" } },
  } },
}, properties: {
  request: { $ref: "#/$defs/packet" },
  note: { type: ["string", "null"], title: "Note", default: null },
} };
const running = { id: "run-one", connection_id: "connection", revision_id: "revision", source_digest: "source-digest", input_digest: "input-digest", workflow_id: workflow.id,
  state: "running", can_cancel: true, created_at: "2026-10-21T12:00:00Z", result: null };
const completed = { ...running, state: "completed", can_cancel: false, result: {
  outputs: { candidate: { text: "Reviewed" } }, calls: [{ operation: "analyze", status: "accepted", call_id: "native-call" }],
  runtime: { trace: [{ kind: "node-completed", name: "source-step", status: "accepted" }], provenance: { activities: [] }, effect_records: { receipt: { status: "accepted" } } },
} };
function fixture({ connection = { sync_state: "ready", revision_id: "revision" }, history = [], post, cancel, schemaValue = schema } = {}) {
  api.mockImplementation(async (path, options = {}) => {
    if (path.startsWith("/api/mcp-connections/connection/input-schema?")) return { workflow_id: workflow.id, revision_id: "revision", input_schema: schemaValue };
    if (path === "/api/mcp-connections/connection") return connection;
    if (path === "/api/mcp-connections/connection/runs" && options.method === "POST") return post ? post(JSON.parse(options.body)) : running;
    if (path === "/api/mcp-connections/connection/runs/run-one/cancel") return cancel ? cancel() : { ...running, state: "cancelled", can_cancel: false, error: "MCP workflow execution was cancelled" };
    if (path === "/api/mcp-connections/connection/runs") return { runs: typeof history === "function" ? history() : history };
    throw new Error("Unexpected API request: " + path);
  });
}
function Location() { return <span data-testid="location">{useLocation().search}</span>; }
function renderRun(item = workflow, open = true) {
  const view = render(<MemoryRouter><McpWorkflowRun connectionId="connection" revisionId="revision" workflow={item} /><Location /></MemoryRouter>);
  if (open && item.runnable) fireEvent.click(screen.getByRole("button", { name: "New Run" }));
  return view;
}

it("renders the source schema, validates it, and posts typed values to the exact revision", async () => {
  let rows = [];
  let submitted;
  fixture({ history: () => rows, post: (value) => { submitted = value; rows = [running]; return running; } });
  setSelection("owner", "other-workspace-version");
  renderRun();
  const text = await screen.findByRole("textbox", { name: /Text/ });
  const run = screen.getByRole("button", { name: "Run workflow" });
  fireEvent.click(run);
  expect(submitted).toBeUndefined();
  fireEvent.change(text, { target: { value: "Study" } });
  fireEvent.change(screen.getByRole("textbox", { name: /Server path/ }), { target: { value: "/server/workspace/input.txt" } });
  setSelection("owner", "switched-workspace-version");
  fireEvent.click(run);
  await waitFor(() => expect(submitted).toEqual({ workflow_id: workflow.id, revision_id: "revision", background: true,
    inputs: { request: { text: "Study", path: "/server/workspace/input.txt" } },
  }));
  await waitFor(() => expect(screen.getByTestId("location").textContent).toBe("?connection_id=connection&run_id=run-one"));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(api.mock.calls.every(([, options]) => options.accountScoped === true)).toBe(true);
  expect(api.mock.calls.some(([path]) => path.includes("package-files") || path.includes("data-sources"))).toBe(false);
});

it("distinguishes an omitted optional input from a deliberately supplied null", async () => {
  let submitted;
  fixture({ post: (value) => { submitted = value; return completed; } });
  renderRun();
  fireEvent.change(await screen.findByRole("textbox", { name: /Text/ }), { target: { value: "Study" } });
  expect(screen.queryByRole("textbox", { name: /Note/ })).toBeNull();
  fireEvent.click(screen.getByRole("checkbox", { name: "Include Note" }));
  expect(await screen.findByRole("checkbox", { name: "Use null for Note" })).toHaveProperty("checked", true);
  fireEvent.click(screen.getByRole("button", { name: "Run workflow" }));
  await waitFor(() => expect(submitted?.inputs).toEqual({ request: { text: "Study" }, note: null }));
});

it("removes an optional input's draft when it is unchecked", async () => {
  let submitted;
  fixture({ post: (value) => { submitted = value; return completed; } });
  renderRun();
  fireEvent.change(await screen.findByRole("textbox", { name: /Text/ }), { target: { value: "Study" } });
  fireEvent.click(screen.getByRole("checkbox", { name: "Include Note" }));
  fireEvent.click(await screen.findByRole("checkbox", { name: "Use null for Note" }));
  fireEvent.change(await screen.findByRole("textbox", { name: /Note/ }), { target: { value: "Temporary note" } });
  fireEvent.click(screen.getByRole("checkbox", { name: "Include Note" }));
  fireEvent.click(screen.getByRole("button", { name: "Run workflow" }));
  await waitFor(() => expect(submitted?.inputs).toEqual({ request: { text: "Study" } }));
});

it("shows a Prompt-style run list and only opens parameters in New Run", async () => {
  fixture({ history: [completed] });
  renderRun(workflow, false);
  expect(screen.queryByRole("textbox")).toBeNull();
  const link = await screen.findByRole("link", { name: /Run ·/ });
  expect(link.getAttribute("href")).toBe("/prism?connection_id=connection&run_id=run-one");
  expect(screen.queryByRole("table")).toBeNull();
  expect(screen.getByRole("tab", { name: "Workflow" })).toBeTruthy();
  expect(screen.getByRole("tab", { name: "Runs" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "New Run" }));
  expect(await screen.findByRole("dialog", { name: "New Run" })).toBeTruthy();
  expect(await screen.findByRole("textbox", { name: /Text/ })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  expect(screen.queryByRole("dialog")).toBeNull();
});

it.each([
  [{ sync_state: "failed", revision_id: "revision", error: "Server offline" }, /Connection failed/],
  [{ sync_state: "ready", revision_id: "new-revision" }, /revision is no longer active/],
])("blocks invocation for an unavailable or superseded revision", async (connection, message) => {
  fixture({ connection });
  renderRun();
  expect(await screen.findByText(message)).toBeTruthy();
  await screen.findByRole("textbox", { name: /Text/ });
  expect(screen.getByRole("button", { name: "Run workflow" }).disabled).toBe(true);
  expect(api.mock.calls.some(([, options]) => options.method === "POST")).toBe(false);
});

it("retains a user's typed draft after a rejected run", async () => {
  fixture({ post: () => { throw new Error("Refresh the connection before invoking"); } });
  renderRun();
  fireEvent.change(await screen.findByRole("textbox", { name: /Text/ }), { target: { value: "Keep this draft" } });
  fireEvent.click(screen.getByRole("button", { name: "Run workflow" }));
  expect(await screen.findByRole("alert")).toHaveProperty("textContent", "Refresh the connection before invoking");
  expect(screen.getByRole("textbox", { name: /Text/ }).value).toBe("Keep this draft");
  expect(screen.queryByRole("button", { name: "Cancel run" })).toBeNull();
});

it("keeps inspection-only workflows' history available without offering execution", async () => {
  fixture({ history: [completed] });
  renderRun({ ...workflow, runnable: false });
  expect(await screen.findByText("Completed")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "New Run" })).toBeNull();
  expect(api.mock.calls.some(([path]) => path.includes("/input-schema"))).toBe(false);
});

it("opens a durable run without reading the deleted connection's catalog", async () => {
  api.mockImplementation(async (path) => {
    if (path === "/api/mcp-connections/connection/runs/run-one") return { ...completed, result: { ...completed.result, outputs: { text: "<script>untrusted()</script>" } } };
    throw new Error("Connection was deleted");
  });
  const view = render(<MemoryRouter initialEntries={["/prism?connection_id=connection&run_id=run-one"]}><WorkflowsPage /></MemoryRouter>);
  expect(await screen.findByText("Completed", { selector: ".mcp-run-history-heading .run-status" })).toBeTruthy();
  expect(screen.getByRole("heading", { name: "Workflow result" })).toBeTruthy();
  expect(screen.getByRole("region", { name: "Workflow outputs" }).textContent).toContain("<script>untrusted()</script>");
  expect(view.container.querySelector("script")).toBeNull();
  expect(api.mock.calls.every(([path]) => path === "/api/mcp-connections/connection/runs/run-one")).toBe(true);
});

it("can submit a required empty context without synthesizing optional ports", async () => {
  let submitted;
  fixture({ schemaValue: { type: "object", properties: { context: { type: "object", additionalProperties: false } }, required: ["context"], additionalProperties: false }, post: (value) => { submitted = value; return completed; } });
  renderRun();
  await screen.findByText("Context", { selector: "legend" });
  fireEvent.click(screen.getByRole("button", { name: "Run workflow" }));
  await waitFor(() => expect(submitted?.inputs).toEqual({ context: {} }));
});


it("source blocked disposition remains visible with its native failure receipt", () => {
  render(<MemoryRouter><McpRunEvidence run={{ ...completed, state: "blocked", result: { ...completed.result, status: "blocked", outputs: null, calls: [{ operation: "native_fixture", status: "rejected", error: "The native operation did not complete successfully", native_status: "native_failure" }] } }} /></MemoryRouter>);
  expect(screen.getByText("Blocked", { selector: ".run-status" })).toBeTruthy();
  expect(screen.getByRole("status").textContent).toMatch(/source workflow is blocked/);
  fireEvent.click(screen.getByText("native_fixture"));
  expect(screen.getByRole("alert").textContent).toMatch(/native operation/);
});


it("submits argv, an explicitly selected operation and accepted digest together", async () => {
  let submitted;
  const digest = "sha256:" + "a".repeat(64);
  fixture({ schemaValue: { type: "object", additionalProperties: false,
    required: ["request", "operation", "accepted_plan_digest"], properties: {
      request: { type: "array", items: { type: "string" } },
      operation: { type: "string", enum: ["plan", "run"] },
      accepted_plan_digest: { type: "string", pattern: "^sha256:[0-9a-f]{64}$" },
    } }, post: (value) => { submitted = value; return completed; } });
  const view = renderRun();
  await screen.findByRole("combobox", { name: /Operation/ });
  fireEvent.click(screen.getByRole("button", { name: "Add item" }));
  fireEvent.change(document.body.querySelector('input[id$="_request_0"]'), { target: { value: "--request" } });
  fireEvent.click(screen.getByRole("button", { name: "Add item" }));
  fireEvent.change(document.body.querySelector('input[id$="_request_1"]'), { target: { value: "/source/request.json" } });
  const operation = screen.getByRole("combobox", { name: /Operation/ });
  for (const label of ["run", "plan"]) {
    const option = [...operation.options].find((item) => item.text === label);
    fireEvent.change(operation, { target: { value: option.value } });
    fireEvent.blur(operation);
  }
  fireEvent.change(screen.getByRole("textbox", { name: /Accepted plan digest/ }), { target: { value: digest } });
  fireEvent.blur(screen.getByRole("textbox", { name: /Accepted plan digest/ }));
  fireEvent.click(screen.getByRole("button", { name: "Run workflow" }));
  await waitFor(() => expect(submitted?.inputs).toEqual({ request: ["--request", "/source/request.json"], operation: "plan", accepted_plan_digest: digest }));
});

it("keeps repeated agent calls ordered by their start event and shows recorded outputs", () => {
  const events = [
    { sequence: 4, event: "native_agent_end", call_id: "a", outputs: { text: "Draft" } },
    { sequence: 1, event: "native_agent_start", call_id: "a", agent: "Author", inputs: { text: "Request" } },
    { sequence: 2, event: "native_agent_start", call_id: "b", agent: "Reviewer" },
    { sequence: 3, event: "native_agent_end", call_id: "b", outputs: { accepted: false } },
    { sequence: 5, event: "native_agent_start", call_id: "c", agent: "Author" },
    { sequence: 6, event: "native_agent_error", call_id: "c", reason: "Provider unavailable" },
  ];
  render(<McpRunEvidence run={{ ...completed, result: { runtime: { execution_log: events } } }} />);
  expect(screen.getAllByRole("listitem").map((row) => row.querySelector("strong").textContent)).toEqual(["Author", "Reviewer", "Author"]);
  fireEvent.click(screen.getAllByText("Author")[0]);
  expect(screen.getByText(/"Draft"/)).toBeTruthy();
  fireEvent.click(screen.getAllByText("Author")[1]);
  expect(screen.getByRole("alert").textContent).toBe("Provider unavailable");
});
