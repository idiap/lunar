// SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
//
// SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
// Neuro-symbolic AI Group
//
// SPDX-License-Identifier: Apache-2.0
import { Spinner } from "@/components/feedback";
import { LoaderCircle, Plug, RefreshCw, Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent,
  AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { api } from "@/lib/api";

export function McpConnectionCard({ connection, onChange }) {
  const [busy, setBusy] = useState(false);
  const syncing = ["pending", "syncing"].includes(connection.sync_state);
  async function act(method) {
    setBusy(true);
    try {
      await api(`/api/mcp-connections/${encodeURIComponent(connection.id)}${method === "POST" ? "/refresh" : ""}`, { method, accountScoped: true });
      await onChange();
      toast.success(method === "DELETE" ? "Connection deleted" : "Refreshing connection");
    } catch (error) { toast.error(error.message); }
    finally { setBusy(false); }
  }
  return (
    <article id={connection.id} className="mcp-connection-card" aria-label={connection.name}>
      <div className="mcp-connection-heading">
        <Plug aria-hidden="true" />
        <div>
          <h3>{connection.name}</h3>
          <p>MCP connection · {connection.adapter} · {connection.config.transport}</p>
        </div>
        <span role="status">{syncing ? <Spinner label="Discovering and converting…" /> : connection.sync_state === "ready" ? "Catalog ready" : "Connection needs attention"}</span>
      </div>
      {connection.revision_id && <p>{connection.skill_count ?? 0} skills · {connection.workflow_count ?? 0} workflows</p>}
      {connection.synced_at && <p>Last synced {new Date(connection.synced_at).toLocaleString()}</p>}
      {connection.error && <p role="alert">{connection.error}</p>}
      {connection.sync_state === "failed" && connection.revision_id && <p>The last successful catalog remains available for inspection.</p>}
      <div className="mcp-connection-actions">
        <Button variant="outline" disabled={busy || syncing} onClick={() => act("POST")}>
          {syncing ? <LoaderCircle className="spin" aria-hidden="true" /> : <RefreshCw aria-hidden="true" />}Refresh
        </Button>
        <AlertDialog>
          <AlertDialogTrigger asChild><Button variant="ghost" className="danger" disabled={busy}><Trash2 aria-hidden="true" />Delete connection</Button></AlertDialogTrigger>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>Delete “{connection.name}”?</AlertDialogTitle>
              <AlertDialogDescription>Remove this connection, its credentials and its catalog from Lunar. Saved chats will stop using it. The external project remains on its server.</AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel>Cancel</AlertDialogCancel>
              <AlertDialogAction disabled={busy} onClick={() => act("DELETE")}>Delete connection</AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      </div>
    </article>
  );
}
