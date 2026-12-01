<!-- SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Normalize one workflow

```sh
uv run python scripts/normalize_project_workflow.py \
  --project /path/to/project \
  --workflow workflow_id
```

The pipeline has four steps:

1. Codex identifies the authoritative source file and function.
2. A separate Codex session produces a small normalized YAML contract showing
   main steps, branches, loop state, and stopping conditions. Logging, callbacks,
   timing, and helper internals stay inside source-backed operations.
   The existing schema and typed-dataflow validator checks it, with at most two
   correction attempts passing errors back to generation.
3. A writable Codex session implements source-backed callable tools, MCP
   registration, YAML bindings, and deterministic provider/compiler fixtures.
   Native step implementations are shared with the original workflow entrypoint.
4. The host validates the bound contract, backs up and provisionally installs the
   YAML/catalog, then runs the returned test command itself. Tests must exercise
   the actual source steps, MCP tools, and Lunar execution with fixture providers
   and compilers. Failed tests or timeouts restore the YAML/catalog when they
   have no concurrent edits. Implementation edits and logs remain for inspection.

Normally this needs three Codex calls; the maximum is five. The implementation
pass has no additional review/retry loop. Fixture success does not prove full
Python equivalence or live provider availability. Inspect the source changes,
main control flow, tests, and disclosed gaps after conversion.

The workflow argument accepts a catalog ID/alias or an existing project-relative
YAML path. Use `--dry-run` for read-only discovery and representation validation,
skipping implementation and tests. Use `--retries 0` to
disable correction attempts, and `--model` to select a model. The default uses
the CLI configuration; `--ignore-user-config` uses CLI defaults with the same
authentication when the configured model is unavailable.

The first two Codex sessions are read-only; the third can edit the selected
project and run directory. All send relevant repository content to the Codex
provider. The host owns replacement of the selected YAML/catalog. Prompts, logs,
the original source, candidates, validation results, backups, and `result.json`
live under `artifacts/workflow-normalization/` (or `--run-dir`).

The implementation pass must use test-only deterministic provider/compiler seams,
with no live provider calls, real external compiler calls, credential reads, or
production mock-mode switch. The real PRISM compiler/runtime and MCP boundary run
during fixture verification. The host supplies `LUNAR_PLATFORM_ROOT` and
`WORKFLOW_CONTRACT_PATH`, executes a structured argv command from the project,
and records its exit status and log in `fixture-verification.json` and
`03-tools-tests.log`. The result reports fixture verification separately from
`runtime_bindings_verified`, which remains false for untested live execution.

Source-owned generators can overwrite the replacement; plugin mirrors and
existing Lunar connections are not refreshed by this script. Refresh the MCP
connection and open its latest revision to see the new contract.

Lunar lowers bounded loops into native PRISM repeats with carried state, a
post-body stop condition, and an explicit exhaustion stop. Switches inside a
loop are supported. Loops inside switch arms still require scoped exits and
remain unsupported. With qualified operation bindings, bounded loops execute
through the native PRISM runtime. Exhaustion produces a typed `LoopExhausted`
failure, preserves its declared disposition, and prevents successful outputs.

Tests: `uv run pytest -q app/backend/tests/test_workflow_normalization_harness.py`.
The generic fixture project exercises a real MCP tool through Lunar's compiler
and executor. Source-project integration tests belong in their owning projects.

## Batch Ruler workflows

```sh
uv run python scripts/normalize_ruler_workflows.py
```

This runs the normalization harness tested by
`test_workflow_normalization_harness.py` once per entry in Ruler's canonical
`.ruler/workflow-contracts/registry.yaml`, including native CLI and procedural
skill workflows. Aliases and client wrappers do not add duplicate runs. The
default project is `/Users/danilomgusicuma/Developer/lunar/ruler` for this checkout;
override it with `--project` if needed.

The runner freezes the inventory before processing entries sequentially. It
checkpoints `results.json` before and after each workflow under
`artifacts/ruler-normalization/<timestamp>/`, including aggregate status counts,
identities, attempt history, durations, exit codes, log paths, and the harness
result (including fixture verification and disclosed gaps). Each attempt has
its own logs, candidates, and backups. A failed workflow does not stop the batch;
the batch exits nonzero if any entry fails. Success means the harness returned
the matching workflow result and passed its deterministic fixtures, with the
same fidelity and live-runtime limitations described above.

To retry failed or unfinished entries while retaining successful entries:

```sh
uv run python scripts/normalize_ruler_workflows.py \
  --run-dir artifacts/ruler-normalization/<timestamp> --resume
```

Resume requires the original project, registry, and harness options, except that
`--timeout` may change; each resumption records its options in the results ledger.
The runner
accepts `--resume --skip-failed` to continue pending or interrupted workflows
without retrying failed entries.
The runner
also accepts `--model`, `--codex`, `--ignore-user-config`, `--retries`, `--timeout`,
and `--dry-run`. A dry run still calls Codex for discovery and validation.
Normal runs let the harness modify source, tools, tests, and workflow YAMLs.
Ruler uses a YAML index rather than the harness's `catalog.json` format; index
metadata and source-owned generators need review after normalization, as do
plugin mirrors and existing connections.

## Batch BioAgents workflows

```sh
uv run python scripts/normalize_bioagents_workflows.py
```

The default project is the sibling `bioagents` checkout. The runner freezes all
entries in `catalog/workflows/contracts/registry.json`, including compositions,
public workflows, and skill workflows. Aliases do not add duplicate runs.
Override the checkout or registry with `--project` or `--registry`.

Results are checkpointed before and after each workflow in
`artifacts/bioagents-normalization/<timestamp>/results.json`, with status counts,
workflow identities and paths, attempt histories, durations, exit codes, logs,
and full harness results. Each attempt retains its own harness artifacts.
Failures are recorded and processing continues; the batch exits nonzero unless
every entry succeeds. Success requires a matching harness result and passed
deterministic fixtures. The runner passes the registry to the harness with
`--registry`. The harness backs up and provisionally installs both the workflow
YAML and its registry checksum, description, coverage, and lifecycle before
running fixtures. Failed installation or verification restores both files when
they have no concurrent edits. Implementation edits remain available for review.

Resume a batch with the original project, registry, and harness options:

```sh
uv run python scripts/normalize_bioagents_workflows.py \
  --run-dir artifacts/bioagents-normalization/<timestamp> --resume
```

Successful entries are skipped. Add `--skip-failed` to process only pending or
interrupted entries. The runner also accepts `--model`, `--codex`,
`--ignore-user-config`, `--retries`, `--timeout`, and `--dry-run`.
A dry run still calls Codex. Normal runs can modify BioAgents implementation,
tests, and contracts; source-owned generators and plugin mirrors still need
review as described above.

## Batch Abducer workflows

```sh
uv run python scripts/normalize_abducer_workflows.py
```

The default project is the sibling `abducer` checkout. The runner freezes all 34
canonical entries currently in
`agentic/reasoning_flows/workflow_skill_v1/index.yaml`, including independently
invocable subworkflows and support workflows. Aliases and generated mirrors do
not add duplicate runs. Override the checkout or index with `--project` or
`--registry`.

Results are checkpointed before and after each workflow in
`artifacts/abducer-normalization/<timestamp>/results.json`. The ledger includes
status counts, workflow identities and paths, attempt histories, durations, exit
codes, log paths, and full harness results, including fixture verification and
disclosed gaps. Each attempt retains its own harness artifacts. Failures are
recorded and processing continues; the batch exits nonzero unless every entry
succeeds. Success requires a matching harness result and passed deterministic
fixtures.

Resume with the original project, registry, and harness options:

```sh
uv run python scripts/normalize_abducer_workflows.py \
  --run-dir artifacts/abducer-normalization/<timestamp> --resume
```

Successful entries are skipped. Add `--skip-failed` to process only pending or
interrupted entries. The runner also accepts `--model`, `--codex`,
`--ignore-user-config`, `--retries`, `--timeout`, and `--dry-run`.
A dry run still calls Codex. Normal runs can modify Abducer implementation,
tests, and workflow YAMLs. Its index is an ownership map without descriptor
checksums; the runner leaves it unchanged. Abducer's source-owned projection
generator can overwrite normalized descriptors; review generator behavior,
plugin mirrors, and existing connections after normalization.

## Batch Causal Agents workflows

Prepared command (not executed as part of this integration):

```sh
uv run python scripts/normalize_causal_agents_workflows.py
```

The default project is the sibling `causal-agents` checkout. The runner freezes
all 56 canonical definitions currently in `workflows/*.json`; aliases and the
56 generated PRISM descriptions do not add runs. Override it with `--project`.
The same per-workflow harness runs with `--causal-agents`, locating actual source
implementations and requiring deterministic fixture verification for success.
Definitions without an implementable runner can fail explicitly; description-only
PRISM calls do not count as scientific execution or successful normalization.

Native JSON definitions remain intact. Successful attempts publish separate YAML
in `catalog/workflows/normalized/` and update its digest-bound `catalog.json`.
The schema requires snake-case IDs ending in `_workflow`: for example,
`causal-analysis` maps explicitly to `causal_analysis_workflow`, with the native
ID and declared aliases retained as aliases and `native_id` in the catalog.
A failed install or fixture check restores the previous YAML/catalog, including
removing newly created files. Implementation changes remain available for review.

The batch checkpoints `artifacts/causal-agents-normalization/<timestamp>/results.json`
before and after each workflow. It records native and normalized identities,
status counts, attempt histories, exit codes, durations, logs, full harness
results and fixture outcomes. Failures do not stop remaining workflows. Resume
with the original project and harness options:

```sh
uv run python scripts/normalize_causal_agents_workflows.py \
  --run-dir artifacts/causal-agents-normalization/<timestamp> --resume
```

Successful entries are skipped; `--skip-failed` continues only pending or
interrupted entries. The runner also accepts `--model`, `--codex`,
`--ignore-user-config`, `--retries`, `--timeout`, and `--dry-run`.
A dry run still calls Codex. Neither mode was run against Causal Agents while
implementing this integration. Restart its MCP server and refresh the Lunar
connection after normalization to load the new source snapshot.

## MechFormer eight-stage pipeline

```sh
uv run python scripts/normalize_mechformer_workflows.py
```

The default project is the sibling `mechformer` checkout. Unlike the catalog
batches, this runner selects **one** workflow: `mechanism_design_workflow`,
covering the eight stages declared in `.architecture/stages.json` and pictured
in `.architecture/graphs/stage-flow.svg`. The actual execution source is
`mechformer.entrypoint.run_pipeline`. Discovery and implementation must preserve
six design gates, recursive component runs, repair branches, retained evidence,
early stops, and document retries. The native architecture is never replaced.

The harness publishes the descriptor and catalog under
`catalog/workflows/normalized/` in MechFormer and implements source-backed MCP
bindings and deterministic integration fixtures there. Success requires the
installed contract to validate and the fixture command to pass. It does not
establish live provider availability or engineering acceptance of a design.

The runner records attempts, logs, fixture outcomes, and backups under
`artifacts/mechformer-normalization/<timestamp>/`. Resume with the original
options and `--run-dir <path> --resume`. The common model, Codex, retry,
selection, and dry-run options match the MathFormer runner. `--catalog` selects
the architecture manifest; it must declare the expected eight stages in order.
The default timeout is 1,800 seconds per Codex call or fixture command.
As with the other runners, normal execution sends relevant source to Codex and
can modify implementation files in the selected project. Failed fixture checks
restore descriptor/catalog writes while keeping implementation edits reviewable.
