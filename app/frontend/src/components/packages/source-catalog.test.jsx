// SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
//
// SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
// Neuro-symbolic AI Group
//
// SPDX-License-Identifier: Apache-2.0
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Routes, Route } from "react-router-dom";
import { SkillsPage } from "@/pages/skills-page";
import { SkillDetailPage } from "@/pages/skill-detail-page";
import { WorkflowsPage } from "@/pages/workflows-page";
import { api } from "@/lib/api";

vi.mock("@/lib/api", () => ({ api: vi.fn() }));
afterEach(() => { cleanup(); vi.resetAllMocks(); });

const imported = { id: "package:version", kind: "package", name: "Imported research v1", version_id: "version", available: true };
const connected = { id: "mcp:connection", kind: "mcp", name: "Connected research", connection_id: "connection", available: false, error: "Server is offline" };
function hierarchy(url, id) {
  return { total: 1, roles: [{ id: "ungrouped", themes: [{ id: "ungrouped", clusters: [{ id: "ungrouped", skills: [{
    skill_id: id, display_name: "Same skill", description: "Source-specific instructions", detail_url: url,
  }] }] }] }] };
}

it("lists imported and connected skills as separate source groups without an active package", async () => {
  api.mockResolvedValue({ total: 2, groups: [
    { source: imported, hierarchy: hierarchy("/skills/same?package_version_id=version", "same") },
    { source: connected, hierarchy: hierarchy("/skills/connected?connection_id=connection&revision_id=first", "connected") },
  ] });
  render(<MemoryRouter><SkillsPage /></MemoryRouter>);
  expect(await screen.findByText(imported.name)).toBeTruthy();
  expect(screen.getByText(connected.name)).toBeTruthy();
  const links = screen.getAllByRole("link", { name: /Same skill/ });
  expect(links).toHaveLength(2);
  expect(links.map((link) => link.getAttribute("href"))).toEqual([
    "/skills/same?package_version_id=version", "/skills/connected?connection_id=connection&revision_id=first",
  ]);
  expect(screen.getByRole("status").textContent).toBe("Server is offline");
  expect(api).toHaveBeenCalledWith("/api/package-sources/skills", { accountScoped: true });
});

it("loads collapsed workflow groups on demand and preserves qualified detail links", async () => {
  const links = ["/prism?workflow=stock&package_version_id=version", "/prism?connection_id=connection&revision_id=first&workflow=connected"];
  const groups = [
    { source: imported, workflows: [{ id: "first", name: "Same workflow", description: "Imported", detail_url: links[0] }] },
    { source: connected, workflows: [{ id: "second", name: "Same workflow", description: "Connected", detail_url: links[1], runnable: false, runtime_status: "inspection_only", conversion_status: "converted" }] },
  ];
  api.mockImplementation(async (path) => {
    if (path.endsWith("summary=1")) return { groups: groups.map(({ source }) => ({ source })) };
    const sourceId = new URLSearchParams(path.split("?")[1]).get("source_id");
    return { groups: groups.filter(({ source }) => source.id === sourceId) };
  });
  render(<MemoryRouter><WorkflowsPage /></MemoryRouter>);
  expect(await screen.findByRole("heading", { name: "Workflows" })).toBeTruthy();
  expect(screen.getByText(imported.name)).toBeTruthy();
  expect(screen.getByText(connected.name)).toBeTruthy();
  expect(screen.queryByRole("link", { name: /Same workflow/ })).toBeNull();
  expect(api).toHaveBeenCalledTimes(1);
  expect(api).toHaveBeenCalledWith("/api/package-sources/workflows?summary=1", { accountScoped: true });

  fireEvent.click(screen.getByRole("button", { name: /Imported research/ }));
  expect((await screen.findByRole("link", { name: /Same workflow/ })).getAttribute("href")).toBe(links[0]);
  expect(api).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByRole("button", { name: /Imported research/ }));
  expect(screen.queryByRole("link", { name: /Same workflow/ })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /Imported research/ }));
  expect(await screen.findByRole("link", { name: /Same workflow/ })).toBeTruthy();
  expect(api).toHaveBeenCalledTimes(2);

  fireEvent.click(screen.getByRole("button", { name: /Connected research/ }));
  await waitFor(() => expect(screen.getAllByRole("link", { name: /Same workflow/ })).toHaveLength(2));
  expect(screen.getAllByRole("link", { name: /Same workflow/ }).map((link) => link.getAttribute("href"))).toEqual(links);
  expect(screen.getByRole("status").textContent).toBe("Server is offline");
  expect(api).toHaveBeenCalledTimes(3);
  expect(screen.queryByRole("button", { name: "Run" })).toBeNull();
});

it("shows an expansion failure within its group", async () => {
  api.mockResolvedValueOnce({ groups: [{ source: imported }] }).mockRejectedValueOnce(new Error("Catalog unavailable"));
  render(<MemoryRouter><WorkflowsPage /></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: /Imported research/ }));
  expect(await screen.findByText("Catalog unavailable")).toBeTruthy();
  expect(screen.getByRole("heading", { name: "Workflows" })).toBeTruthy();
});

it("reads a connected skill from its exact revision and exposes only owned snapshot downloads", async () => {
  api.mockResolvedValue({ id: "revision-first", connection_name: "Connected research", inventory: {
    skills: [{ id: "qualified", name: "Same skill", source_path: "skills/same/SKILL.md", description: "Connected instructions",
      instructions: "Instructions from the first revision.", frontmatter: { metadata: { version: "1.0.0" } } }],
    assets: [{ path: "skills/same/SKILL.md" }],
  } });
  render(<MemoryRouter initialEntries={["/skills/qualified?connection_id=connection&revision_id=revision-first"]}><Routes><Route path="/skills/:id" element={<SkillDetailPage />} /></Routes></MemoryRouter>);
  expect(await screen.findByText("Instructions from the first revision.")).toBeTruthy();
  expect(api).toHaveBeenCalledWith("/api/mcp-connections/connection/catalog?revision_id=revision-first", { accountScoped: true });
  expect(screen.getByRole("link", { name: "skills/same/SKILL.md" }).getAttribute("href")).toContain("/api/mcp-connections/connection/asset?revision_id=revision-first&path=skills%2Fsame%2FSKILL.md");
});

it("keeps an unsupported workflow inspectable and shows its conversion gap", async () => {
  api.mockResolvedValue({ id: "revision-first", connection_name: "Connected research", inventory: {
    workflows: [{ id: "qualified", name: "Review", description: "Approval workflow", runnable: false,
      diagnostics: ["Human approval has no executable binding."], contract: { kind: "workflow" } }],
  } });
  render(<MemoryRouter initialEntries={["/prism?connection_id=connection&revision_id=revision-first&workflow=qualified"]}><WorkflowsPage /></MemoryRouter>);
  expect(await screen.findByRole("heading", { name: "Review" })).toBeTruthy();
  expect(screen.getByRole("status").textContent).toContain("Human approval has no executable binding.");
  expect(screen.getByLabelText("Source workflow contract").textContent).toContain('"kind": "workflow"');
  expect(screen.queryByRole("button", { name: "Run" })).toBeNull();
});
