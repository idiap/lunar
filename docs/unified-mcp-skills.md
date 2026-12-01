<!--
SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
SPDX-License-Identifier: Apache-2.0
-->

# Unified MCP skill catalog

Lunar prefers the `agent-skills.mcp/v1` catalog returned by `list_skills()`.
The call returns **all** skills, including workflow skills. New connections can
use the `skills` adapter; project-specific adapters remain as compatibility
fallbacks for servers that have not adopted this catalog.

```json
{
  "schema_version": "agent-skills.mcp/v1",
  "skills": [{
    "name": "autoformalization-workflow",
    "description": "Run systematic autoformalization.",
    "skill_md_path": "skills/autoformalization-workflow/SKILL.md",
    "files": [{"path": "skills/autoformalization-workflow/SKILL.md", "sha256": "..."}]
  }]
}
```

Every row lists all files under that skill's directory, including SKILL.md.
`read_agent_asset(path)` returns `{path, content, encoding, sha256}` from the
same frozen snapshot. Encoding is `text` or `base64`. An optional
`read_agent_assets(paths)` accepts up to 64 distinct paths and returns
`{assets: [...]}` to reduce round trips without disabling HTTP rate limits.
Lunar checks paths, hashes, duplicate identities, and frontmatter consistency.

A skill whose name ends in `-workflow` must include `workflow.yaml` containing
an actual `prism-workflow/v1` declaration. The skill remains visible in Skills
and also appears in Workflows. Its stable identity is its source directory,
qualified with the MCP connection ID. A frozen catalog revision identifies the
exact files used by a run.

## Separate runtime binding

`runtime.json` lives next to workflow.yaml. It contains:

- `schema`: `agent-skills.prism-runtime/v1`.
- `workflow_id`: the root declaration's ID.
- `workflows`: source-relative paths of all declarations in the finite invocation
  graph, including both selection branches, loop bodies, and recursive calls.
- `tool`: the MCP execution tool (MathFormer uses `run_workflow`).
- `revision`: an immutable server-owned runtime fingerprint.
- `input_schema`, `output_schema`: self-contained JSON Schemas for exact public
  named ports. Both require all declared ports and disallow additional ports.

Lunar validates every declaration with the bundled PRISM v1 validator and checks
cross-workflow invocation interfaces. Runtime implementation code never appears
inside workflow YAML and is not imported into Lunar.

The execution tool receives `{workflow_id, inputs, revision}`. It must reject a
stale fingerprint and resolve and validate the complete runtime binding graph
before dispatch. MathFormer uses `.prism/runner.py`, which checks pinned sources,
agent/skill/type/contract bindings, all branches and child interfaces, then runs
the declared stages with invocation-local evidence and refinement counters.

The response includes `schema: agent-skills.prism-result/v1`, the matching
`workflow_id` and `revision`, `status` (`complete`, `exhausted`, or `error`),
`outputs`, `execution_performed`, and native evidence. Lunar rechecks the MCP
tool interface and source authorization before invocation, validates successful
public outputs, and persists the receipt. Exhaustion/error never become successful
outputs; rejected evidence and reasons remain available in the receipt.

Declaration validation in Lunar does not certify a remote implementation. The
server remains responsible for its runtime bindings and truthful execution
receipts. MathFormer's catalog validates bindings before advertising the workflow
and revalidates them immediately before each run.

## MathFormer

The public skill is `skills/autoformalization/autoformalization-workflow`.
Its MCP snapshot exports the canonical `.prism/autoformalization.yaml` bytes as
`workflow.yaml`, all resolved child declarations, and the runtime fingerprint.
Ordinary skills with legacy reference files called `workflow.yaml` remain
instruction skills unless their names end in `-workflow`.
