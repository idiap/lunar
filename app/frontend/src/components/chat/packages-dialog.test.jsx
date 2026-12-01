// SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
//
// SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
// Neuro-symbolic AI Group
//
// SPDX-License-Identifier: Apache-2.0
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { PackagesDialog } from "./packages-dialog";
import { api } from "@/lib/api";

vi.mock("@/lib/api", () => ({ api: vi.fn() }));
afterEach(() => { cleanup(); vi.resetAllMocks(); });
const sources = [
  { id: "package:one", name: "Imported research v1", kind: "package", available: true },
  { id: "mcp:two", name: "Connected research", kind: "mcp", available: true },
  { id: "mcp:offline", name: "Offline research", kind: "mcp", available: false, error: "Server unavailable" },
];

it("lists every source and saves multiple checked package choices", async () => {
  api.mockResolvedValue({ sources });
  const save = vi.fn();
  render(<PackagesDialog selected={new Set(["package:one"])} onSave={save} />);
  fireEvent.click(screen.getByRole("button", { name: /Packages/ }));
  const imported = await screen.findByRole("checkbox", { name: /Imported research/ });
  expect(imported.checked).toBe(true);
  const connected = screen.getByRole("checkbox", { name: /Connected research/ });
  expect(connected.checked).toBe(false);
  expect(screen.getByRole("checkbox", { name: /Offline research/ }).disabled).toBe(true);
  fireEvent.click(connected);
  fireEvent.click(screen.getByRole("button", { name: "Save packages" }));
  await waitFor(() => expect(save).toHaveBeenCalledWith(["package:one", "mcp:two"]));
});

it("restores the saved conversation choices and permits an empty source set", async () => {
  api.mockImplementation(async (path) => path === "/api/package-sources" ? { sources } : { sources: ["mcp:two"] });
  const loaded = vi.fn(), save = vi.fn();
  render(<PackagesDialog selected={new Set(["package:one"])} chatId="saved" onSave={save} onLoaded={loaded} />);
  fireEvent.click(screen.getByRole("button", { name: /Packages/ }));
  expect((await screen.findByRole("checkbox", { name: /Imported research/ })).checked).toBe(false);
  expect(screen.getByRole("checkbox", { name: /Connected research/ }).checked).toBe(true);
  expect(api).toHaveBeenCalledWith("/api/chats/saved/packages", { packageVersionId: null });
  expect(loaded).toHaveBeenCalledWith(["mcp:two"]);
  fireEvent.click(screen.getByRole("checkbox", { name: /Connected research/ }));
  fireEvent.click(screen.getByRole("button", { name: "Save packages" }));
  await waitFor(() => expect(save).toHaveBeenCalledWith([]));
});

it("retains a failed save as an unsaved draft and permits retry", async () => {
  api.mockResolvedValue({ sources });
  const save = vi.fn().mockRejectedValueOnce(new Error("Package selection could not be saved")).mockResolvedValueOnce();
  render(<PackagesDialog selected={new Set()} onSave={save} />);
  fireEvent.click(screen.getByRole("button", { name: /Packages/ }));
  fireEvent.click(await screen.findByRole("checkbox", { name: /Connected research/ }));
  fireEvent.click(screen.getByRole("button", { name: "Save packages" }));
  expect(await screen.findByRole("alert")).toHaveProperty("textContent", "Package selection could not be saved");
  expect(screen.getByRole("checkbox", { name: /Connected research/ }).checked).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Save packages" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(save).toHaveBeenLastCalledWith(["mcp:two"]);
});

it("locks package choices while a turn is streaming", () => {
  render(<PackagesDialog selected={new Set(["mcp:two"])} onSave={vi.fn()} disabled />);
  expect(screen.getByRole("button", { name: /Packages/ }).disabled).toBe(true);
  expect(api).not.toHaveBeenCalled();
});
