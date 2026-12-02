<!--
SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
Neuro-symbolic AI Group
SPDX-License-Identifier: Apache-2.0
-->

# MCP source and conversion contracts

This contract accompanies `TODO.md`. Connection storage, managed transports,
source validation, discovery adapters, and instruction-skill compilation are
implemented. Connection lifecycle APIs, aggregate source catalogs, Packages
management, and source-grouped browsing are also implemented with focused tests.
Workflow compilation preserves sequence/call, parallel and supported ordered
switch topologies. Qualified
MCP tool bindings also compile to executable PRISM and run through owner-checked
MCP calls, with source-schema validation and durable run receipts. Chat dispatch
uses the same execution boundary. The workflow Runs tab exposes revision-pinned
schema forms, owned history, cancellation and durable run evidence. Full application
acceptance passes; unsupported protocol constructs retain explicit diagnostics and
cannot acquire executable bindings. All four
companion servers now expose their required source-owned asset reads. Saved chat
bindings and streaming turns remain independent of subsequent workspace changes.
Graph conversion counts do not imply scientific execution qualification.

The vendored workflow validator/schema and portable `scripts/mcp_agent_assets.py`
retain their MIT attribution (`2026 Idiap Research Institute`). The local
disclosure configuration's `file_overrides` records those three paths with that
copyright, `license: MIT`, and no inferred contributors, following its existing
upstream-asset exception pattern. Lunar-authored integration files use the
repository's Apache-2.0 header format. REUSE validates both licenses together.

## Source identity and revisions

An imported source is `package:<owned version UUID>`. A connected source is
`mcp:<owned connection UUID>`. Names are presentation fields and never identity.
Items use `<source-string-length>:<source-string>:<native ID>`; native IDs and
declared workflow aliases are never inferred by replacing punctuation. Ordinary
skills use their source directory as the native ID, permitting the same skill
name at different source paths. Workflow identity is `(namespace, id, version)`.

Each published MCP revision contains the validated asset snapshot and its
conversion results. A canonical JSON digest deduplicates unchanged snapshots.
Publication locks the connection and compares its sync generation before making
the revision active. An invalid/interrupted synchronization leaves the previous
revision inspectable and marks the connection failed. Deletion removes active
selections, credentials, and the connection's catalogs; historical chat-turn
snapshots retain identities rather than credentials or invocation authority.

Connection configuration contains either a stdio command/argument array/working
directory or an HTTP endpoint. Credentials are encrypted separately: environment
overrides for stdio, request headers for HTTP. Paths refer to the backend's
execution environment. No shell evaluates the command. HTTP endpoints cannot
embed credentials, queries, or fragments; redirects are not followed. Session
timeouts bound initialization and each MCP request, and cancellation/shutdown
await transport cleanup. A healthy multi-page catalog session can outlive one
request timeout; workflow execution retains its separate declared wall-time limit.
BioAgents research planning and execution requests use `execution_timeout_seconds`
(default 3600 seconds); initialization still uses `timeout_seconds`.

## Native discovery matrix

These interfaces were checked against the specified local source trees on
2026-10-21. Counts are observations, never constants used to limit discovery.
Transport capability discovery and advertised tools remain authoritative at
connection time. Lunar's installed MCP SDK is 1.x; do not copy 2.x API examples
into this integration without an explicit dependency migration.

| Project | Launch boundary | Transport | Workflow list/read | Skill content and assets | Invocation posture |
| --- | --- | --- | --- | --- | --- |
| Mathformer | Project interpreter, `scripts/mcp/mcp_server.py`; deployment may use `scripts/mathformer_mcp_service.py --config …` | stdio; Streamable HTTP, optional bearer token configured by service | `mathformer_list_workflows(offset, limit)` returns `workflows`, `total_count`, `next_offset`; `mathformer_show_workflow(workflow_id)` returns `workflow_yaml` and registry metadata. Resources: `mathformer://workflows`, `mathformer://workflows/{workflow_id}`, `mathformer://workflow-schema`. | Canonical `skills/`; source-owned asset reads export 188 skills and 1,069 assets, including complete descriptor/schema/provenance closure. Native registry: `skills/control/workflow-contract-validator/references/normalized-workflows/catalog.json`. | Only `mathformer_run_workflow` / controlled native dispatcher may grant native invocation; 318 registered descriptors, including 23 specification-only operations. A declared binding is not runtime qualification. |
| BioAgents | Project interpreter, `scripts/integrations/mcp_server.py` → `catalog/mcp/server.py` | stdio | `list_workflow_contracts` returns `workflows`, `workflow_count`; `get_workflow_contract(workflow, namespace, version)` returns `contract`. Resources: `bioagents://workflow-contracts` and its identity template. | `list_skills` returns `skills`, `skill_count` and source paths; `read_skill` returns `skill_md_body` and reference inventory; `read_skill_reference` returns bounded content; `get_skill_contract` returns typed metadata. Source-owned asset reads export exact SKILL.md bytes and complete descriptor/schema/provenance closure (742 skills, 12,565 assets). Registry: `catalog/workflows/contracts/registry.json`. | Existing server prepares native invocation plans; it does not execute scientific CLIs. 47 descriptors. Preserve plan-required and inspection-only posture. |
| Abducer | Project interpreter, `plugins/abducer/scripts/workflow_mcp.py`; canonical source `integrations/workflow_mcp/server.py` | stdio | `list_workflows` returns summaries; `get_workflow(workflow_id)` returns a catalog row containing `contract`. Resources: `abducer://workflows/{id}`; prompts inspect contracts. | `list_agent_assets` / `read_agent_asset` export 221 public source skills plus 34 public workflow-entry skills, with the complete 786-asset closure. Native owner/descriptor/public-skill digests are checked before snapshot publication. Independent routing-only installations report missing source closure while retaining workflow inspection. | Read-only server. 34 descriptors; all convert to PRISM inspection graphs, and specification-only operations retain their execution gaps. |
| RULER | Project interpreter, `scripts/mcp_server.py` or installed `ruler-mcp` → `ruler/runtime/mcp_server.py` | stdio; Streamable HTTP with deployment authentication | `ruler_workflow_list` returns `workflows`, `count`; `ruler_workflow_show(workflow, namespace, version)` returns `contract`, summary, and payload schemas. Resources: `ruler://workflow-contracts` and its identity template. | Canonical `skills/`; `list_agent_assets` / `read_agent_asset` export 105 skills and 245 assets from an owned PostgreSQL workspace snapshot. Declared installed Python provenance is hash-checked; no checkout data fallback. Each read retains workspace availability checks and a database audit receipt. Native index: `.ruler/workflow-contracts/registry.yaml`, referenced by `.ruler/workflows.yaml`. | Only advertised allowlisted run operations with their existing write/approval controls may execute. 63 descriptors; unbound procedural drafts remain inspectable. |

Native list counts must reconcile with every page and with the asset snapshot.
Mathformer's tool-level `next_offset` is distinct from MCP protocol pagination.
Lunar handles both; repeating a cursor/offset is a failure. Native read envelopes
and asset descriptor documents must match exactly, including version and aliases.
Tool-only reads are supported; MCP resources do not imply an execution tool.
An absent ordinary-skill API is an actionable sync error, not an empty catalog.

## Additive read-only asset interface

The Agent Skills content specification does not define a universal MCP resource
name. The four source servers need the following additive, source-owned tools;
their existing registry and invocation tools remain unchanged. Lunar never falls
back to reading the developer's neighboring checkout.

- `list_agent_assets(cursor?: string)` returns
  `schema_version: "agent-skills.mcp-assets/v1"`, `entries`, and `next_cursor`
  (`null` at the end). Each entry has a normalized repository-relative `path`,
  SHA-256 hex digest `sha256`, and `kind` (`skill`, `workflow`, or `asset`). Exactly
  one entry describes each path across the complete manifest.
- `read_agent_asset(path)` accepts only a path in that server's manifest and
  returns `path`, `sha256`, `content`, and `encoding` (`text` or `base64`). Bytes
  must match the listed digest. Reading does not execute/import scripts.
- Skill entries identify exact canonical `SKILL.md` files. Workflow entries
  identify descriptors selected by the existing workflow registry. Remaining
  assets include skill-local resources, transitive local payload schemas, and
  explicit provenance files needed for deterministic source/digest validation.
  The server must restrict reads to this declared closure; no unrestricted file
  read, credential/configuration export, or symlink escape is introduced.
- The source server owns snapshot consistency. If source files change between
  list/read operations, reject the read or return changed digests so Lunar rejects
  the mixed snapshot. Registry counts, identities, and owner paths must stay tied
  to the original source registry rather than a second manually maintained list.

Current native response-shape tests live in
`app/backend/tests/test_mcp_project_discovery.py`. They use small project-shaped
fixtures for adapter logic; they do not prove real-project compatibility. T12's
real-server tests remain required after the companion endpoints exist.

## Conversion and runtime boundaries

`contracts.py` validates exact Agent Skills frontmatter/body and materializes
only received, digest-checked source assets into a temporary directory. Workflow
validation uses the vendored BioAgents schema and semantic validator. Neither
binding imports nor network schema retrieval occur. Missing provenance/schema
files, unsafe YAML, ambiguous aliases, invalid dataflow, and excessive declared
operation authority fail synchronization atomically.

`skill_compiler.py` emits actual checked/compiled PRISM `Skill[String]` artifacts
for conversational instruction activation. Original frontmatter is preserved;
instructions and skill-local resources are embedded deterministically. Bundled
scripts are reference content and confer no execution permission. Workflow
operations need their separate source-declared typed bindings and authorization.

The implementation must satisfy the following workflow lowering, with exact
source-to-declaration mappings and tests before runnable publication. The initial
compiler emits distinct nominal payload envelopes containing canonical JSON;
source schemas remain the boundary validation contract. Source operation ports
are grouped in nominal input records to preserve PRISM's single-logical-input
reasoning method rule; named multi-port outputs are likewise assembled as a
record. Zero-port operations retain an explicit unit input and their own source
occurrence. Optional ports use distinct nominal envelopes with a typed Boolean
presence field and canonical JSON. Omission remains absent; a supplied JSON null
remains present and must satisfy its source schema. Literal arguments, omitted
optional arguments, and required values passed to optional ports preserve this
distinction. Native optional outputs retain presence when forwarded to subsequent
operations. Source schemas are validated at every host input, operation
input/output and final output boundary. Unqualified bindings remain inspection-only:

| Source semantics | Required PRISM representation and runtime condition |
| --- | --- |
| Named types/ports and local schema closure | Preserve nominal identities and validated payload codecs; preserve optionality and output obligations. |
| Sequence and native calls | One source-bound occurrence per source call; opaque native controller boundaries remain opaque. |
| Parallel and branch | PRISM parallel/choice topology with the same dependencies, conditions, exports, and joins. |
| Bounded loop/map | Explicit bounded topology, state updates, termination tests, and exhaustion failure. Never treat the bound as acceptance. |
| Gate/human operation | Typed condition/failure or genuine external approval receipt. A model-generated boolean cannot supply human authority. |
| Handoff | Typed automatic continuation within selected sources, or suspension until a matching deferred receipt; never continue speculatively. |
| Failure/retry/effects/budgets | Preserve source policy; retry only declared replay-safe errors, enforce cumulative limits and narrower source authority. |
| Specification-only/unavailable semantics | Keep source and typed topology inspectable with explicit gaps; publish no runnable binding for unsupported semantics. |

All current target inventories convert into checked PRISM graphs. Switches use
closed sum types, pure ordered routers, one occurrence per original source call,
and typed branch joins. String equality, constant Boolean conditions, and
`all`/`any`/`not` preserve first-match and default selection. Required nested
string fields in inline schemas are exposed as deterministic nominal field views;
`payload_views.py` derives them from the exact validated canonical JSON. Runtime
codecs verify the views again before forwarding native inputs, preventing a
selector from disagreeing with its payload. Literal and optional envelopes retain
those same views, including absence. The compiler discovers views before rendering
record declarations and constructors; it never parses scripts or performs effects
during that pass.

Other schema/operator or control semantics need explicit typed adapters and remain
non-runnable with precise conversion diagnostics. Human operations, retries,
checkpoints and unsupported failure dispositions never become automatic passes.
Qualification inspects every switch branch and default, including branches not
chosen by a particular invocation. The pinned PRISM runtime executes parallel
branches independently with an all-branch join and sequential native dispatch,
which respects their positive concurrency ceilings. Schema validation and graph
conversion do not prove scientific validity, native runtime availability or
publication approval.

## Imported BioAgents execution compatibility

BioAgents' source CLI emits runtime bindings as `# lunar-runtime:` annotations in
copied executable PRISM projects. Its manifest contains no `runtime.workflows`
registry or cached viewer graph. The complete original authoring tree, including
historical ERFL assets, remains under `data-sources/bioagents-source`; repository
resources link the executable project copies separately. Runtime metadata records
the Python and local dataset roots. The source prepare, scientific analysis and
report verification hooks remain authoritative.

The pinned PRISM model adapter represents unknown output types as strings. Lunar's
worker derives closed variant schemas from the compiled declarations, then decodes
responses into their native constructor values. Payload-bearing variants require
one selected payload and null for every unselected constructor; forged names and
ambiguous payloads fail. Native effect receipts and runtime contract checks remain
in force. BioAgents retains its typed disposition names and actual Plasma terminal
fields in report projection; its saved source reports are exported without
regeneration.

Imported reasoning names may be qualified by their module. The worker reconciles
such aliases only when the compiler's binding identities match the original
declaration. A same-named declaration from another module cannot satisfy the
expected reasoning log. All declared occurrences still require durable running
and completed transitions.

The retained authoring ZIP gate executes all 13 original scientific report paths
and the three newer bounded reasoning paths through real PRISM workers with a
controlled model transport. Their native effects, report checks, input/source
receipts and offline effect verification are asserted. The imported runtime also
passes all 73 retained domain oracles. These controlled regressions do not claim
genuine provider validation or independent scientific verification.

## MCP workflow execution and history

`POST /api/mcp-connections/{connection_id}/runs` takes `workflow_id`, the exact
`revision_id` opened by the user, and a dictionary of named source `inputs`.
The authenticated owner and current published revision are checked before a run
is created and before every native call. The live input/output schemas and tool
annotations must match the frozen interface. Chat's `package_capability.invoke`
uses its server-frozen checked source set and calls this same execution service;
a planning-only turn performs no native invocation.

The `mcp_execution_runs` table records the exact connection/revision/source and
input digests, existing lifecycle states (`running`, `completed`, `failed`,
`cancelled`), runtime trace/provenance, typed outputs, and effect replay artifacts.
`GET /api/mcp-connections/{connection_id}/runs` and its `/{run_id}` detail return
only the owner's evidence, including after the live connection is deleted.
Historical identities grant no execution access and contain no credentials.
Restart recovery fails interrupted runs without attempting a native retry.

The Runs tab obtains its portable input schema from
`GET /api/mcp-connections/{connection_id}/input-schema`, with the exact
`revision_id` and `workflow_id`. Only received, digest-checked assets are used;
transitive references and named anchors are bundled into local definitions.
The form preserves omitted optional inputs separately from deliberate JSON null.
Native inputs do not use imported-package file or data-source pickers. Execution
is disabled for inspection-only, unavailable or superseded revisions. Durable
`/prism?connection_id=…&run_id=…` links remain readable by the owner after catalog
deletion, without granting access to a live connection.

Native errors and invalid outputs produce failed results with rejected effect
receipts. Declared operation-call and wall-time limits are enforced. Cost
ceilings, pinned environments/profiles, non-default failure dispositions,
retry/resume, and other unsupported semantics prevent runnable qualification
until their own matching adapters are available; they are never silently dropped.
Real stdio/HTTP browser tests prove direct MCP tool execution and checkbox-gated
chat invocation. The separate `tests/e2e/test_project_mcp_runtime.py` gate also
executes Mathformer's genuine read-only repository-status action through its
public dispatcher and Lunar's PRISM runtime. Its dispatcher identity must match
the bound normalized workflow before the controller payload is validated as
HubResult. The MCP SDK validates structured output before Lunar unwraps legacy
FastMCP transport envelopes; the source payload schema remains independently
enforced. These checks do not establish runtime qualification for every workflow
in the four external projects or certify any scientific result.

Manual API calls may opt into background execution with `background: true` on
`POST /api/mcp-connections/{connection_id}/runs`. After ownership, revision and
binding validation, the API returns HTTP 202 with the durable run ID. The default
synchronous call remains HTTP 201, and chat uses that same underlying execution
boundary. GET list/detail endpoints expose persisted state and `can_cancel`.
`POST /api/mcp-connections/{connection_id}/runs/{run_id}/cancel` checks owner and
connection identity, cancels only that active background task, and returns its
terminal record. Cancellation is idempotent after completion. A second run on the
same connection retains its own session; cancelling one never closes them all.
Shutdown cancels accepted tasks and waits for native/session cleanup and durable
terminal updates. Restart recovery still fails interrupted runs without retry.
The Runs tab uses background execution and polls these owned records. Cancellation
stops Lunar's wait and closes its managed client session; the MCP server controls
whether its native operation actually stops. In particular, a stateless HTTP
server may continue work after the client disconnects. Lunar does not report
that remote operation as successfully completed or retry it automatically.

## Conversation binding and workspace selection

A saved chat's `version_id` remains its original base package binding. The
frontend resolves that owner-checked identity through its `/context` endpoint
before reading content, package selections, or tools. Those reads, selection
saves, and streaming turns carry the explicit base-version header; a package-free
chat explicitly carries no version header. Later workspace changes neither
remount the chat nor retarget these requests. A new chat captures the workspace
selected when the user starts it. Per-turn capability snapshots additionally pin
every checked package or MCP revision, independently of this base binding.

Aggregate source catalogs, MCP connection reads and mutations also use explicit
account-scoped frontend requests. Workspace switches do not invalidate their
pending responses. Revision changes discard late responses, while an account
change rejects old-owner content.

`GET /api/chats?scope=all` supplies the owner's complete chat sidebar. The default
`GET /api/chats` retains its original version-filtered behavior. Detail, delete,
and selection mutations retain owner and exact base-version checks. Account
changes invalidate pending responses and suppress old stream callbacks; normal
workspace-bound APIs retain their existing stale-workspace protection.

## Real-project compatibility checks

`tests/e2e/test_project_mcp_catalogs.py` is excluded by default and starts the real
supported source server for each named project. Its read-only probe rejects any
native execution tool before dispatch, reads all manifest pages and bytes through
MCP, validates the source closure, and compiles it through Lunar's PRISM pipeline.
The per-test receipt records source/inventory digests, identity counts, conversion
status, explicit inspection gaps and actual MCP read counts. It does not certify
source scientific equivalence, runtime qualification, or application UI acceptance.

The prepared source checkouts from the request are defaults for these tests only.
Override paths with `LUNAR_MCP_PROJECT_ROOTS`, a JSON object mapping project names
to checkout roots. Override a launch with `LUNAR_MCP_PROJECT_CONNECTIONS`, a JSON
object mapping names to `{config, credentials}` using the same transport fields
as connection creation. Only explicit credentials/environment overrides reach
the source process. Configure RULER's public PostgreSQL-backed MCP service through
this interface; the compatibility test never substitutes a private dispatcher.
Missing source environments fail an explicitly requested run instead of skipping.

Run with a disposable `LUNAR_E2E_DATABASE_URL` (the repository-wide E2E gate
requires a reachable isolated test database even for this read-only module):

```bash
uv run --group mcp-backend pytest --run-e2e tests/e2e/test_project_mcp_catalogs.py
```

The combined strict four-project command passes (4 passed, 526.94s). The test
writes receipts before asserting that every exported workflow graph converted;
unsupported graphs fail this acceptance gate even when they carry diagnostics.
Runtime qualification remains a separate outcome, and the probe permits no native
scientific invocation. The complete observed inventories are:

| Project | Skills | Workflows | Assets | Graphs converted | Runtime bindings compiled |
| --- | ---: | ---: | ---: | ---: | ---: |
| Mathformer | 188 | 318 | 1,069 | 318 | 58 |
| BioAgents | 742 | 47 | 12,565 | 47 | 0 |
| Abducer | 255 | 34 | 786 | 34 | 0 |
| RULER | 105 | 63 | 245 | 63 | 0 |

All 1,290 skill artifacts and 462 workflow graphs compile through PRISM. BioAgents'
13 switch and three optional-input gaps are closed; its received inventory digest
remains `86df66b443c8f23799f0fd968647028705e760fa91ed57c6ba34fae5e40bc118`.
RULER's public PostgreSQL-backed case reads three manifest pages, 245 exact assets
and 63 native workflow descriptors; its digest is
`4f28dc693a1cd9241cc76841590c6f1309399f91f7d2ce4153a79845d50f1886`.
These are observations of the configured source revisions, never discovery limits.

Abducer's companion is present in commit `0654f5a1`. Its 40 MCP/plugin tests,
nine projection tests, normalization/generation and root/plugin licensing checks
pass. Its concurrent request-record cleanup was preserved. RULER's native
MCP/source/PostgreSQL suite passes 29 cases; source/workflow/HTTP regressions pass
32; all five real-database deployment checks and expanded two-workspace source
isolation pass. Its skills, hooks, MCP/workflow registry validation and REUSE pass.

Current Lunar release checks pass: 729 default Python tests with 77 expected
opt-in skips; 81 frontend component cases; 88 frontend logic cases; 22 existing
browser regressions; Ruff, Pyright, Black, Vulture, REUSE and disclosure checks.
The three BioAgents import/runtime/report regression gates pass together. The
complete offline application E2E suite passes 34 cases with one expected
live-provider opt-in skip (1895.23s), including all four real MCP inventories,
all 1,290 skills and 462 graphs, UI/native/chat checks, production backup/restore,
and retained package/report regressions. Discovery receipts record zero native
execution. Compatibility evidence does not certify scientific results or native
qualification for every source workflow.

## Vendored validator provenance

Source: BioAgents
`.codex/skills/workflow-skill-normalizer/scripts/validate_workflow.py` and
`references/workflow.schema.json`, MIT licensed, read on 2026-10-21.

- Original validator SHA-256:
  `ea01aae8567bda203251f46a68bab0e8545b34f5cf4ded960388734f7b700b21`.
- Original schema SHA-256:
  `6411fbbc7d1d866ab06a23ac716884ce940c6fce841928e3ae208cc158341b7b`.
- Local changes: schema path is adjacent to the module; a type-only cast supports
  the repository's type checker; formatting follows Lunar's existing Black gate.
  No validation rule has been removed. Original copyright/license headers and the
  MIT license text are retained.

## Causal Agents MCP integration

Choose `causal-agents` in the MCP connection dialog. Apply migration
`0019_causal_agents_mcp` before storing that adapter. For a local stdio connection,
use the Causal Agents environment's Python as the command, arguments
`["-m", "causal_agents.mcp_service.server"]`, and its checkout as the working
directory. Its existing `causal-agents-mcp` console command and loopback
Streamable HTTP transport remain available. The source environment requires its
`mcp` extra; Lunar keeps its own MCP 1.x SDK independently of the source's 2.x SDK.

The source-owned asset tools match Mathformer's `agent-skills.mcp-assets/v1`
interface. They export 131 published scientific skills and one separately indexed
maintenance skill, including exact instruction/resource bytes. Scientific
invocation retains the existing bounded dispatcher. Native `list_workflows` and
`causal_agents_show_workflow` expose all 56 JSON definitions without execution.

Lunar reads normalized contracts through `causal_agents_list_workflows` and
`causal_agents_show_workflow`, using Mathformer's pagination and YAML envelope.
Normalization has not been run: the connection can import all 132 skills now,
while the normalized workflow catalog remains empty and reports 56 pending.
Native JSON is exported as ordinary assets rather than mislabeled as normalized
workflow contracts. The prepared batch script is documented in
[workflow-normalization-harness.md](workflow-normalization-harness.md#batch-causal-agents-workflows).
After successful normalization, restart the source server and refresh the
connection to discover the newly published YAML and provenance closure.

## MechFormer connection

Choose `mechformer` in the MCP connection dialog after applying migration
`0020_mechformer_mcp`. The source-owned server is
`mechformer/scripts/mechformer_mcp.py`; install its `.[mcp]` extra alongside the
simulation environment. Stdio remains the default. For a Docker Desktop backend,
start the host server with `--transport streamable-http --port 8766` and use
`http://host.docker.internal:8766/mcp` as the connection endpoint. The service binds
only to host loopback and retains DNS rebinding protection for the explicit host
route. Keep the server running while using the connection.

`mechformer_list_workflows` and `mechformer_show_workflow` expose the installed
`catalog/workflows/normalized/mechanism_design_workflow.yaml`. Read-only
`list_agent_assets` and `read_agent_asset` expose exactly that descriptor and its
declared, digest-checked implementation, architecture, metadata, and fixture
sources. Source snapshots freeze at server startup; restart and refresh after
publishing changes. Arbitrary reads, path traversal, symlink escapes and stale
provenance are rejected. This workflow connection exports no separate skill suite.
Discovery never executes the scientific workflow. Each stage has its own callable
binding; actual design execution still requires workflow inputs and a configured
model provider. Local discovery and deterministic fixtures do not verify a live
provider or an engineering design.

### Source-owned PRISM

`extensions.lunar.prism` references a received `.prism` asset, its executable
`declaration`, and `payload_projections` (required JSON field paths used by typed
envelopes). The file must be included in the descriptor’s digest-bound provenance.
Lunar checks and compiles those bytes, derives the graph directly with
`SourceProject.graph()`, and qualifies every stage against the advertised tools.
The ordered PRISM occurrences must agree with the descriptor’s ordered calls.
There is no image or alternative stage graph to edit. Tool operations use the
default PRISM style.

Logical tool labels are parsed from literal operation arguments in PRISM
`tool_call(...)` expressions, following source-defined function wrappers. The
graph retains the literal’s file and source span. Each operation has its own
occurrence box labeled with that logical name. `ToolCall` capability parameters
remain in the source signature and graph contract metadata; the parser creates
no capability box or capability data edges. Dynamic symbols are not guessed, and
nested workflow calls keep their own occurrences. No MCP tool name or YAML binding
is substituted into these labels.

Executable tool workflows show operation boxes, with source-declared repeats
projected directly as backward arrows from each repeat body's last operation to
its first. Nested repeats preserve their separate paths. Each arrow retains its
PRISM policy, bound, stop condition and source span for inspection. The generator
creates no repeat-entry, repeat-completion or workflow-failure box. Inputs, outputs,
failure types and effects remain contract metadata; failure types are also retained
on their operation occurrences. MechFormer's eight calls therefore produce exactly
eight boxes, seven forward arrows and five backward retry arrows from the file.

MechFormer owns `catalog/workflows/prism/mechanism_design_workflow.prism`, with
eight scientific stage occurrences and five distinct named retry loops. They cover
proposal rejection, structural rejection, changed geometry/topology, unchanged valid
geometry, and document errors (three attempts). Loop identities, bounds and enclosed
stage occurrences must match the descriptor; merging or deleting a loop is rejected.
Guard functions call only the stage selected by the native connector. Optional child
runs recursively solve this same PRISM workflow between framing and parent proposing.
The connector drains bookkeeping between scientific boundaries without running
another scientific stage. Its repair, recursion, gate and document policies remain
native. Loop exhaustion is a typed failure, never an accepted partial report.

The same file drives execution; only the literal `__LUNAR_SOURCE_ID__` connection
identifier is resolved at runtime. Graphs are never reconstructed from SVG edges
or modified after parsing. Each immutable catalog revision freezes the source and
its graph together. Publish updated source digests, restart the source server, and
refresh the connection to create a new synchronized revision. Tests compare the
displayed and executed graph projections and reject missing or uncited stages.
