// SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
//
// SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
// Neuro-symbolic AI Group
//
// SPDX-License-Identifier: Apache-2.0
import { Spinner } from "@/components/feedback";
import { useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { api } from "@/lib/api";
import "@/styles/packages.css";

const projects = ["skills", "mathformer", "bioagents", "abducer", "ruler", "causal-agents", "mechformer"].map((value) => ({ value, label: value }));
const transports = [{ value: "stdio", label: "Local process (stdio)" }, { value: "streamable-http", label: "Streamable HTTP" }];

export function AddConnectionDialog({ open, onOpenChange, onCreated }) {
  const [adapter, setAdapter] = useState("skills");
  const [transport, setTransport] = useState("stdio");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const dialogRef = useRef(null);
  async function submit(event) {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(event.currentTarget));
    setError(null);
    setSaving(true);
    try {
      const config = transport === "stdio"
        ? { transport, command: values.command, args: JSON.parse(values.args || "[]"), cwd: values.cwd || null }
        : { transport, url: values.url };
      const credentials = transport === "stdio" ? JSON.parse(values.credentials || "{}")
        : values.token ? { Authorization: `Bearer ${values.token}` } : {};
      if (transport === "stdio" && (!Array.isArray(config.args) || !config.args.every((item) => typeof item === "string"))) throw new Error("Arguments must be a JSON array of strings.");
      if (!credentials || Array.isArray(credentials) || typeof credentials !== "object" || !Object.values(credentials).every((value) => typeof value === "string")) throw new Error("Environment overrides must be a JSON object of strings.");
      await api("/api/mcp-connections", { method: "POST", accountScoped: true, body: JSON.stringify({ name: values.name, adapter, config, credentials }) });
      onOpenChange(false);
      toast.success("Connection added; discovering skills and workflows");
      try { await onCreated(); } catch (refreshError) { toast.error(refreshError.message); }
    } catch (failure) { setError(failure instanceof SyntaxError ? new Error("Enter valid JSON for arguments and environment overrides.") : failure); }
    finally { setSaving(false); }
  }
  return (
    <Dialog open={open} onOpenChange={(value) => { if (!saving) { setError(null); onOpenChange(value); } }}>
      <DialogContent ref={dialogRef}>
        <DialogHeader><DialogTitle>Add MCP connection</DialogTitle><DialogDescription>Discover the server’s skills and convert its workflow contracts into PRISM.</DialogDescription></DialogHeader>
        <form className="mcp-connection-form" onSubmit={submit}>
          <Label>Name<Input name="name" required maxLength={200} autoFocus /></Label>
          <Label>Project<Select items={projects} value={adapter} onValueChange={setAdapter}><SelectTrigger aria-label="Project"><SelectValue /></SelectTrigger><SelectContent container={dialogRef} alignItemWithTrigger={false}>{projects.map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}</SelectContent></Select></Label>
          <Label>Transport<Select items={transports} value={transport} onValueChange={setTransport}><SelectTrigger aria-label="Transport"><SelectValue /></SelectTrigger><SelectContent container={dialogRef} alignItemWithTrigger={false}>{transports.map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}</SelectContent></Select></Label>
          {transport === "stdio" ? <>
            <p>Command and directory paths resolve on the Lunar backend host or container.</p>
            <Label>Command<Input name="command" required placeholder="/path/to/project/.venv/bin/python" /></Label>
            <Label>Arguments (JSON array)<Textarea name="args" aria-label="Arguments (JSON array)" defaultValue="[]" placeholder={'["scripts/mcp_server.py"]'} /></Label>
            <Label>Working directory<Input name="cwd" placeholder="/path/to/project" /></Label>
            <Label>Environment overrides (JSON object)<Textarea name="credentials" aria-label="Environment overrides (JSON object)" defaultValue="{}" autoComplete="off" /></Label>
          </> : <>
            <Label>MCP endpoint<Input name="url" type="url" required placeholder="https://server.example/mcp" /></Label>
            <Label>Bearer token (optional)<Input name="token" type="password" autoComplete="new-password" /></Label>
          </>}
          <p>Credentials are encrypted before storage. Adding a connection reads its catalog; it does not run its workflows.</p>
          {error && <p role="alert">{error.message}</p>}
          <Button type="submit" disabled={saving}>{saving ? <Spinner label="Adding connection…" /> : "Add connection"}</Button>
        </form>
      </DialogContent>
    </Dialog>
  );
}
