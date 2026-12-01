// SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
//
// SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
// Neuro-symbolic AI Group
//
// SPDX-License-Identifier: Apache-2.0
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { setSelection } from "./package-selection";
import { useSourceCatalog, useConnectionCatalog } from "./use-source-catalog";
import { useMcpConnections } from "./use-mcp-connections";

function deferred() {
  let resolve;
  const promise = new Promise((accepted) => { resolve = accepted; });
  return { promise, resolve: (value) => resolve(new Response(JSON.stringify(value), { status: 200 })) };
}
function Catalog() {
  const { value, error } = useSourceCatalog("workflows");
  return error ? <p role="alert">{error.message}</p> : <p>{value?.label || "Loading catalog"}</p>;
}
function Connected({ revision }) {
  const { value, error } = useConnectionCatalog("connection", revision);
  return error ? <p role="alert">{error.message}</p> : <p>{value?.label || "Loading revision"}</p>;
}
function Connections() {
  const { connections, error } = useMcpConnections();
  return error ? <p role="alert">{error.message}</p> : <p>{connections?.[0]?.name || "Loading connections"}</p>;
}
afterEach(() => { cleanup(); setSelection(null); vi.unstubAllGlobals(); });

it("keeps an aggregate catalog response valid across workspace changes", async () => {
  setSelection("owner", "first-package");
  const pending = deferred();
  const fetcher = vi.fn(() => pending.promise);
  vi.stubGlobal("fetch", fetcher);
  render(<Catalog />);
  expect(fetcher.mock.calls[0][1].headers["X-Lunar-Package-Version"]).toBeUndefined();
  setSelection("owner", "another-package");
  await act(async () => pending.resolve({ label: "All owned workflows" }));
  expect(await screen.findByText("All owned workflows")).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("keeps MCP connection lists available when the workspace changes during loading", async () => {
  setSelection("owner", "first-package");
  const pending = deferred();
  vi.stubGlobal("fetch", vi.fn(() => pending.promise));
  render(<Connections />);
  setSelection("owner", null);
  await act(async () => pending.resolve({ connections: [{ id: "connection", name: "Owned MCP source", sync_state: "ready" }] }));
  expect(await screen.findByText("Owned MCP source")).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("ignores an old revision response after navigating to a different source revision", async () => {
  setSelection("owner", "package");
  const old = deferred();
  const next = deferred();
  const fetcher = vi.fn((path) => path.includes("revision_id=old") ? old.promise : next.promise);
  vi.stubGlobal("fetch", fetcher);
  const view = render(<Connected revision="old" />);
  view.rerender(<Connected revision="next" />);
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
  setSelection("owner", "different-package");
  await act(async () => next.resolve({ label: "Next revision" }));
  expect(await screen.findByText("Next revision")).toBeTruthy();
  await act(async () => old.resolve({ label: "Old revision" }));
  expect(screen.queryByText("Old revision")).toBeNull();
  expect(screen.getByText("Next revision")).toBeTruthy();
});

it("rejects catalog content received after the authenticated owner changes", async () => {
  setSelection("old-owner", "package");
  const pending = deferred();
  vi.stubGlobal("fetch", vi.fn(() => pending.promise));
  render(<Catalog />);
  setSelection("new-owner", null);
  await act(async () => pending.resolve({ label: "Private old-owner catalog" }));
  expect(await screen.findByRole("alert")).toHaveProperty("textContent", "Account changed");
  expect(screen.queryByText("Private old-owner catalog")).toBeNull();
});
