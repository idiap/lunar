// SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
// SPDX-License-Identifier: Apache-2.0

// Pair by invocation identity, then order by start sequence. Repeated calls to
// the same agent stay separate; completion order never reorders execution.
export function reasoningSteps(result) {
  const events = result?.runtime?.execution_log;
  if (Array.isArray(events)) {
    const calls = new Map();
    for (const event of [...events].sort((a, b) => a.sequence - b.sequence)) {
      if (!event.call_id || !event.event?.startsWith("native_agent_")) continue;
      if (event.event === "native_agent_start") calls.set(event.call_id, {
        id: event.call_id, name: event.agent || event.name, timestamp: event.timestamp,
        sequence: event.sequence, inputs: event.inputs, status: "Started",
      });
      else if (calls.has(event.call_id)) Object.assign(calls.get(event.call_id), {
        outputs: event.outputs, error: event.reason,
        status: event.event === "native_agent_error" ? "Failed" : "Completed",
      });
    }
    return [...calls.values()].sort((a, b) => a.sequence - b.sequence);
  }
  // Older sources may expose only actual operation receipts, not agent events.
  return (result?.calls || []).filter((call) => call.operation).map((call, index) => ({
    id: call.call_id || String(index), name: call.operation,
    status: call.status === "accepted" ? "Completed" : "Failed", error: call.error,
  }));
}
