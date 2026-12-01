// SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
//
// SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
// Neuro-symbolic AI Group
//
// SPDX-License-Identifier: Apache-2.0
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { StrictMode } from "react";
import { PackageProvider } from "@/context/package-context";
import { AppShell } from "@/components/app-shell";
import { ChatPage } from "@/pages/chat-page";
import { setSelection } from "@/lib/package-selection";

vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: { id: "owner", email: "owner@example.test" }, setUser: vi.fn() }) }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); localStorage.clear(); setSelection(null); });

function fixture(workspace = "version-a", strict = false) {
  setSelection("owner", workspace);
  localStorage.setItem("lunar-package:owner", workspace);
  HTMLElement.prototype.scrollIntoView = vi.fn();
  const versions = [
    { id: "version-a", version: 1, display_name: "Package A", runtime_state: "ready" },
    { id: "version-b", version: 2, display_name: "Package B", runtime_state: "not_ready" },
  ];
  const chats = {
    first: { id: "first", title: "Saved chat A", version_id: "version-a", package_sources: ["package:version-a", "mcp:connection"], messages: [{ id: "original-a", role: "user", content: "Original chat A text" }] },
    second: { id: "second", title: "Saved chat B", version_id: "version-b", package_sources: ["package:version-b"], messages: [{ id: "original-b", role: "user", content: "Original chat B text" }] },
    plain: { id: "plain", title: "Package-free chat", version_id: null, package_sources: [], messages: [{ id: "original-plain", role: "user", content: "Plain chat text" }] },
  };
  const posts = [], calls = [];
  let controller;
  vi.stubGlobal("fetch", vi.fn(async (path, options) => {
    calls.push({ path, options });
    const header = options.headers["X-Lunar-Package-Version"];
    if (path === "/api/packages/versions") return Response.json({ versions });
    if (path === "/api/chats?scope=all") return Response.json(Object.values(chats).map((chat) => ({ ...chat, created_at: "2026-10-21T10:00:00Z" })));
    if (path === "/api/ai-models") return Response.json([{ id: "model", name: "Test model", model_id: "fixture" }]);
    if (path === "/api/chat/tools") return Response.json([{ name: "planner", description: "Plan", default_enabled: true }, { name: "package_capability", description: "Use packages", default_enabled: true }]);
    if (path === "/api/package-sources") return Response.json({ sources: [
      { id: "package:version-a", name: "Package A", kind: "package", available: true },
      { id: "package:version-b", name: "Package B", kind: "package", available: true },
      { id: "mcp:connection", name: "MCP source", kind: "mcp", available: true },
    ] });
    if (path === "/api/chat") {
      posts.push({ header, body: JSON.parse(options.body) });
      return new Response(new ReadableStream({ start(value) { controller = value; } }));
    }
    const match = /^\/api\/chats\/([^/]+)(?:\/(context|packages))?$/.exec(path);
    if (match) {
      const chat = chats[match[1]];
      if (match[2] === "context") {
        expect(header).toBeUndefined();
        return Response.json({ version_id: chat.version_id });
      }
      expect(header || null).toBe(chat.version_id);
      if (match[2] === "packages") {
        if (options.method === "PUT") chat.package_sources = JSON.parse(options.body).sources;
        return Response.json({ sources: chat.package_sources });
      }
      return Response.json(chat);
    }
    throw new Error("Unexpected request: " + path);
  }));
  const application = <MemoryRouter initialEntries={["/chat/first"]}><Routes>
    <Route element={<PackageProvider><AppShell /></PackageProvider>}>
      <Route path="chat/:id" element={<ChatPage />} />
      <Route path="chat" element={<ChatPage />} />
    </Route>
  </Routes></MemoryRouter>;
  render(strict ? <StrictMode>{application}</StrictMode> : application);
  return { posts, calls, finish: async (text = "Bound reply") => {
    await act(async () => {
      const encode = new TextEncoder();
      controller.enqueue(encode.encode([
        { type: "TEXT_MESSAGE_START", messageId: "answer" },
        { type: "TEXT_MESSAGE_CONTENT", messageId: "answer", delta: text },
        { type: "RUN_FINISHED" },
      ].map((event) => `data: ${JSON.stringify(event)}\n\n`).join("")));
      controller.close();
    });
  } };
}

it("loads a saved chat after StrictMode interrupts its initial history request", async () => {
  fixture("version-b", true);
  await screen.findByText("Original chat A text");
  expect(screen.getByRole("textbox", { name: "Chat message" }).disabled).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: /Packages/ }));
  expect((await screen.findByRole("checkbox", { name: /Package A/ })).checked).toBe(true);
  expect(screen.getByRole("checkbox", { name: /MCP source/ }).checked).toBe(true);
});

it("keeps a saved chat and its streaming turn bound while switching the workspace", async () => {
  const { posts, finish } = fixture();
  await screen.findByText("Original chat A text");
  expect(screen.getByRole("link", { name: /Saved chat B/ })).toBeTruthy();
  expect(screen.getByRole("link", { name: /Package-free chat/ })).toBeTruthy();
  fireEvent.change(screen.getByRole("textbox", { name: "Chat message" }), { target: { value: "Bound request" } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].header).toBe("version-a");
  expect(posts[0].body.forwardedProps.packageSources).toEqual(["package:version-a", "mcp:connection"]);
  fireEvent.change(screen.getByRole("combobox", { name: "Package version" }), { target: { value: "version-b" } });
  expect(screen.getByText("Original chat A text")).toBeTruthy();
  expect(screen.getByRole("button", { name: /Packages/ }).disabled).toBe(true);
  await finish();
  expect(await screen.findByText("Bound reply")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /Packages/ }));
  expect((await screen.findByRole("checkbox", { name: /Package A/ })).checked).toBe(true);
  expect(screen.getByRole("checkbox", { name: /MCP source/ }).checked).toBe(true);
  expect(screen.getByRole("checkbox", { name: /Package B/ }).checked).toBe(false);
  fireEvent.click(screen.getByRole("checkbox", { name: /Package A/ }));
  fireEvent.click(screen.getByRole("checkbox", { name: /Package B/ }));
  fireEvent.click(screen.getByRole("button", { name: "Save packages" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  fireEvent.change(screen.getByRole("textbox", { name: "Chat message" }), { target: { value: "Next turn" } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(posts).toHaveLength(2));
  expect(posts[1].header).toBe("version-a");
  expect(new Set(posts[1].body.forwardedProps.packageSources)).toEqual(new Set(["package:version-b", "mcp:connection"]));
  await finish("Next bound reply");
  fireEvent.click(screen.getByRole("link", { name: /Saved chat B/ }));
  await screen.findByText("Original chat B text");
  fireEvent.click(screen.getByRole("link", { name: /Saved chat A/ }));
  await screen.findByText("Original chat A text");
  fireEvent.click(screen.getByRole("button", { name: /Packages/ }));
  expect((await screen.findByRole("checkbox", { name: /Package B/ })).checked).toBe(true);
  expect(screen.getByRole("checkbox", { name: /Package A/ }).checked).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  expect(screen.getByRole("combobox", { name: "Package version" }).value).toBe("version-b");
}, 15000);

it("opens a differently bound saved chat without changing the workspace, and pins package-free chats to none", async () => {
  const { posts, finish } = fixture("version-b");
  await screen.findByText("Original chat A text");
  expect(screen.getByRole("combobox", { name: "Package version" }).value).toBe("version-b");
  fireEvent.click(screen.getByRole("link", { name: /Package-free chat/ }));
  await screen.findByText("Plain chat text");
  fireEvent.change(screen.getByRole("textbox", { name: "Chat message" }), { target: { value: "Plain request" } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].header).toBeUndefined();
  expect(posts[0].body.forwardedProps.packageSources).toEqual([]);
  await finish();
});

it("uses the current workspace only when explicitly starting a new chat", async () => {
  const { posts, finish } = fixture("version-b");
  await screen.findByText("Original chat A text");
  fireEvent.click(screen.getByRole("button", { name: "Start a new chat" }));
  await screen.findByRole("heading", { name: "Start a conversation" });
  fireEvent.change(screen.getByRole("textbox", { name: "Chat message" }), { target: { value: "A new request" } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].header).toBe("version-b");
  expect(posts[0].body.forwardedProps.chatId).toBeUndefined();
  expect(posts[0].body.forwardedProps.packageSources).toEqual(["package:version-b"]);
  await finish();
});
