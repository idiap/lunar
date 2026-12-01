// SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
//
// SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
// Neuro-symbolic AI Group
//
// SPDX-License-Identifier: Apache-2.0
import { useCallback, useEffect, useState } from "react";
import { api } from "./api";

export function useMcpConnections() {
  const [connections, setConnections] = useState(null);
  const [error, setError] = useState(null);
  const refresh = useCallback(async () => {
    const result = await api("/api/mcp-connections", { accountScoped: true });
    setConnections(result.connections);
    setError(null);
    return result.connections;
  }, []);
  useEffect(() => {
    let active = true;
    api("/api/mcp-connections", { accountScoped: true }).then((result) => {
      if (active) setConnections(result.connections);
    }).catch((failure) => { if (active) setError(failure); });
    return () => { active = false; };
  }, []);
  const syncing = connections?.some((item) => ["pending", "syncing"].includes(item.sync_state));
  useEffect(() => {
    if (!syncing) return;
    let active = true;
    const interval = window.setInterval(() => {
      api("/api/mcp-connections", { accountScoped: true }).then((result) => {
        if (active) { setConnections(result.connections); setError(null); }
      }).catch((failure) => { if (active) setError(failure); });
    }, 1000);
    return () => { active = false; window.clearInterval(interval); };
  }, [syncing]);
  return { connections, error, refresh };
}
