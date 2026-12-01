// SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
//
// SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
// Neuro-symbolic AI Group
//
// SPDX-License-Identifier: Apache-2.0
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { AddConnectionDialog } from "@/components/packages/add-connection-dialog";
import { McpConnectionCard } from "./mcp-connections";
import { api } from "@/lib/api";

vi.mock("@/lib/api", () => ({ api: vi.fn() }));
beforeEach(() => api.mockResolvedValue({}));
afterEach(() => { cleanup(); vi.resetAllMocks(); });

function fillStdio() {
  fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Research" } });
  fireEvent.change(screen.getByLabelText("Command"), { target: { value: "/project/.venv/bin/python" } });
  fireEvent.change(screen.getByLabelText("Arguments (JSON array)"), { target: { value: '["scripts/mcp_server.py", "--stdio"]' } });
  fireEvent.change(screen.getByLabelText("Working directory"), { target: { value: "/project" } });
}

it("submits a local process as an argument array with encrypted-storage inputs separate", async () => {
  const changed = vi.fn(), created = vi.fn();
  render(<AddConnectionDialog open onOpenChange={changed} onCreated={created} />);
  fillStdio();
  fireEvent.change(screen.getByLabelText("Environment overrides (JSON object)"), { target: { value: '{"TOKEN":"private-value"}' } });
  fireEvent.click(screen.getByRole("button", { name: "Add connection" }));
  await waitFor(() => expect(api).toHaveBeenCalledTimes(1));
  const [url, request] = api.mock.calls[0];
  expect(url).toBe("/api/mcp-connections");
  expect(JSON.parse(request.body)).toEqual({ name: "Research", adapter: "skills", config: {
    transport: "stdio", command: "/project/.venv/bin/python", args: ["scripts/mcp_server.py", "--stdio"], cwd: "/project",
  }, credentials: { TOKEN: "private-value" } });
  await waitFor(() => expect(changed).toHaveBeenCalledWith(false));
  expect(created).toHaveBeenCalledTimes(1);
});

it("rejects malformed argument/environment JSON without sending a request", async () => {
  render(<AddConnectionDialog open onOpenChange={vi.fn()} onCreated={vi.fn()} />);
  fillStdio();
  fireEvent.change(screen.getByLabelText("Arguments (JSON array)"), { target: { value: "python server.py" } });
  fireEvent.click(screen.getByRole("button", { name: "Add connection" }));
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect(api).not.toHaveBeenCalled();
});

it("keeps the form open after a rejected connection and enables retry", async () => {
  api.mockRejectedValueOnce(new Error("Endpoint is unavailable"));
  const changed = vi.fn();
  render(<AddConnectionDialog open onOpenChange={changed} onCreated={vi.fn()} />);
  fillStdio();
  fireEvent.click(screen.getByRole("button", { name: "Add connection" }));
  expect(await screen.findByRole("alert")).toHaveProperty("textContent", "Endpoint is unavailable");
  expect(changed).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Add connection" }));
  await waitFor(() => expect(changed).toHaveBeenCalledWith(false));
});

const connection = { id: "one", name: "Research", adapter: "bioagents", config: { transport: "stdio" },
  revision_id: "first", sync_state: "failed", error: "Missing source schema", skill_count: 8, workflow_count: 2 };

it("refreshes a failed connection while retaining its inspectable catalog information", async () => {
  const change = vi.fn();
  render(<MemoryRouter><McpConnectionCard connection={connection} onChange={change} /></MemoryRouter>);
  expect(screen.getByText("8 skills · 2 workflows")).toBeTruthy();
  expect(screen.getByRole("alert").textContent).toBe("Missing source schema");
  expect(screen.getByText(/last successful catalog/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
  await waitFor(() => expect(api).toHaveBeenCalledWith("/api/mcp-connections/one/refresh", { method: "POST", accountScoped: true }));
  expect(change).toHaveBeenCalledTimes(1);
});

it("deletes only the chosen connection after its confirmation dialog", async () => {
  const change = vi.fn();
  render(<MemoryRouter><McpConnectionCard connection={connection} onChange={change} /></MemoryRouter>);
  fireEvent.click(screen.getByRole("button", { name: "Delete connection" }));
  expect(api).not.toHaveBeenCalled();
  const dialog = screen.getByRole("alertdialog");
  fireEvent.click(within(dialog).getByRole("button", { name: "Delete connection" }));
  await waitFor(() => expect(api).toHaveBeenCalledWith("/api/mcp-connections/one", { method: "DELETE", accountScoped: true }));
  expect(change).toHaveBeenCalledTimes(1);
});
