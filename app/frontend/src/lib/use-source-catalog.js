// SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
//
// SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
// Neuro-symbolic AI Group
//
// SPDX-License-Identifier: Apache-2.0
import { useEffect, useState } from "react";
import { api } from "./api";

function useCatalog(path) {
  const [state, setState] = useState({ path, value: null, error: null });
  useEffect(() => {
    let active = true;
    setState({ path, value: null, error: null });
    if (path) api(path, { accountScoped: true }).then((value) => { if (active) setState({ path, value, error: null }); })
      .catch((error) => { if (active) setState({ path, value: null, error }); });
    return () => { active = false; };
  }, [path]);
  return state.path === path ? state : { value: null, error: null };
}

export function useSourceCatalog(kind, query = "") {
  return useCatalog(`/api/package-sources/${kind}${query.trim() ? `?${new URLSearchParams({ q: query.trim() })}` : ""}`);
}

export function useWorkflowSources() {
  return useCatalog("/api/package-sources/workflows?summary=1");
}

export function useWorkflowGroup(sourceId, enabled) {
  return useCatalog(enabled ? `/api/package-sources/workflows?${new URLSearchParams({ source_id: sourceId })}` : null);
}

export function useConnectionCatalog(connectionId, revisionId) {
  return useCatalog(connectionId ? `/api/mcp-connections/${encodeURIComponent(connectionId)}/catalog${revisionId ? `?${new URLSearchParams({ revision_id: revisionId })}` : ""}` : null);
}
