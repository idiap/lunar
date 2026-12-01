// SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
//
// SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
// Neuro-symbolic AI Group
//
// SPDX-License-Identifier: Apache-2.0
import { Spinner } from "@/components/feedback";
import { Package } from "lucide-react";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { api } from "@/lib/api";

export function PackagesDialog({ selected, chatId, packageVersionId = null, onSave, onLoaded, disabled }) {
  const [open, setOpen] = useState(false);
  const [sources, setSources] = useState(null);
  const [draft, setDraft] = useState(new Set());
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  useEffect(() => {
    if (!open) return;
    let active = true;
    setSources(null); setError(null);
    Promise.all([
      api("/api/package-sources", { accountScoped: true }),
      chatId ? api(`/api/chats/${encodeURIComponent(chatId)}/packages`, { packageVersionId }) : Promise.resolve({ sources: [...selected] }),
    ]).then(([catalog, selection]) => {
      if (!active) return;
      const known = new Set(catalog.sources.map((source) => source.id));
      const current = selection.sources.filter((id) => known.has(id));
      setSources(catalog.sources); setDraft(new Set(current)); onLoaded?.(current);
    }).catch((failure) => { if (active) setError(failure); });
    return () => { active = false; };
    // Refresh on open; checkbox edits stay local until Save packages succeeds.
  }, [open, chatId, packageVersionId]);
  async function save() {
    setSaving(true); setError(null);
    try { await onSave([...draft]); setOpen(false); }
    catch (failure) { setError(failure); }
    finally { setSaving(false); }
  }
  function toggle(id) {
    setDraft((current) => { const next = new Set(current); if (next.has(id)) next.delete(id); else next.add(id); return next; });
  }
  return <Dialog open={open} onOpenChange={(value) => { if (!saving) setOpen(value); }}>
    <DialogTrigger asChild><Button type="button" variant="ghost" className="chat-composer-tools" disabled={disabled}><Package aria-hidden="true" />Packages <span>{selected.size}</span></Button></DialogTrigger>
    <DialogContent className="chat-tools-dialog">
      <DialogHeader><DialogTitle>Packages for this chat</DialogTitle><DialogDescription>Choose which imported packages and MCP connections the model may use. Unavailable sources cannot be invoked.</DialogDescription></DialogHeader>
      {error && <p role="alert">{error.message}</p>}
      {!sources && !error && <Spinner label="Loading packages…" />}
      {sources?.length === 0 && <p>No packages available. Import a package or add an MCP connection in Packages.</p>}
      <div className="chat-tools-modal-list">
        {sources?.map((source) => <label className="chat-tools-modal-item" key={source.id}>
          <Checkbox checked={draft.has(source.id)} disabled={disabled || saving || (!source.available && !draft.has(source.id))} onChange={() => toggle(source.id)} />
          <span><strong>{source.name}</strong><small>{source.kind === "mcp" ? "MCP connection" : "Imported package"}{!source.available && " · Unavailable"}</small>{source.error && <small>{source.error}</small>}</span>
        </label>)}
      </div>
      <Button onClick={save} disabled={!sources || saving || disabled}>{saving ? <Spinner label="Saving packages…" /> : "Save packages"}</Button>
    </DialogContent>
  </Dialog>;
}
