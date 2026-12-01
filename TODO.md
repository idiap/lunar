<!--
SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
Neuro-symbolic AI Group
SPDX-License-Identifier: Apache-2.0
-->

# TODO: Packages, MCP discovery, PRISM conversion, and chat availability

## Goal

- Manage imported packages and MCP connections in **Packages**; browse all their skills and PRISM workflows grouped by source; choose which sources the model may use in each chat.
- Implementation and all required verification are complete. T01–T12 are checked; the final verification section records the current passing gates.

## Scope and assumptions

- Target projects: `/Users/danilomgusicuma/Developer/idiap/mathformer`, `/Users/danilomgusicuma/Developer/idiap/bioagents`, `/Users/danilomgusicuma/Developer/idiap/abducer`, and `/Users/danilomgusicuma/Developer/lunar/ruler`. These paths are development/test inputs, never runtime dependencies of Lunar.
- Skills follow the [Agent Skills specification](https://agentskills.io/specification): preserve their metadata, Markdown instructions, and referenced resources. Workflow conversion follows BioAgents' `.codex/skills/workflow-skill-normalizer/references/{format.md,workflow.schema.json}` and its semantic validator. Agent Skills defines content, not a universal MCP discovery endpoint; discovery needs adapters for the servers' actual interfaces.
- Treat an MCP connection as a selectable package source in chat. Keep imported versions distinguishable and retain the existing version-specific import/delete behavior; do not silently merge versions or same-named skills.
- Chat behavior: availability is saved per conversation; new chats start with the currently selected imported version checked, if any, and other sources unchecked. Existing package-bound chats migrate to that one checked version; package-free chats migrate to none. Users may change selections between turns. Each turn freezes exact source revisions for execution; changing workspace selection never retargets an existing chat or run.
- Discovery/conversion runs on adding a connection and explicit refresh. Refresh publishes a complete validated revision atomically; failures expose diagnostics and preserve the last successful revision for inspection. An unavailable source is visibly unavailable for invocation.
- Converted prose or specification-only workflows remain inspectable with their gaps. Conversion does not confer an executable binding, human approval, scientific validity, or publication authority. Invocation uses only bindings actually exposed and permitted by the source server.
- Existing PRISM ZIP imports, exports, report/history ownership, runtime preparation, and source-specific deep links must remain supported. Rename the user-facing sections; retain existing `/repository`, `/prism`, and versioned API links to avoid unrelated route migration.
- Discovery performs no scientific execution. Existing offline workflow/scientific fixture regressions remain required; live-provider runs stay opt-in. No project-wide normalization, dependency upgrades or unrelated refactoring are included. Missing source content requires a minimal additive read interface, not reconstructed skill instructions.

## Repository evidence

- The implementation uses `app/backend/mcp_connections/`, migrations `0016_mcp_connections.py` and `0017_mcp_execution_runs.py`, existing package ownership boundaries, and associated tests. Full application acceptance and release checks pass; their current evidence is recorded below.
- `app/frontend/src/pages/repository-page.jsx` already lists imported versions and supports Import package, ZIP export, and Delete package. Navigation lives in `components/app-shell.jsx` and `app.jsx`.
- `context/package-context.jsx`, `lib/package-selection.js`, `app/backend/domain_packages/{middleware.py,context.py,planning.py,SELECTION.md}` bind resource access to an owned version. Chat now captures its own base version, resolves saved ownership before fetching content, and uses explicit request/stream bindings. Workspace switching preserves the conversation and its package choices; other package APIs retain their original version isolation.
- Skills use `app/backend/skills/{routes.py,repository.py,serialization.py}`; PRISM source projections use `domain_packages/format/source_workflows.py`; execution parses, checks, compiles, and runs PRISM in `domain_packages/worker/prism.py`. Package import validation is not a workflow-skill/v1-to-PRISM compiler.
- Chat uses `app/frontend/src/components/chat-conversation.jsx` (existing Tools dialog), `lib/chat-thread.js`, and `app/backend/modules/chat.py`. Saved source selections govern both model discovery and backend dispatch; real browser/native-ledger tests verify that unchecked sources cannot be invoked.
- Mathformer: `scripts/mcp/mcp_server.py` exposes `mathformer://workflows`, per-workflow resources, a schema resource, list/show tools, and controlled native dispatch; supports stdio and Streamable HTTP.
- BioAgents: `scripts/integrations/mcp_server.py` launches `catalog/mcp/server.py`; stdio tools include `list_skills`, `read_skill`, `get_skill_contract`, `read_skill_reference`, and workflow list/read interfaces. Its invocation tools prepare plans without executing native workflows.
- Abducer: `plugins/abducer/scripts/workflow_mcp.py` exposes catalog tools, resources, and inspection prompts over stdio. Its advertised tools are read-only; do not invent a remote execution endpoint.
- RULER: `ruler/runtime/mcp_server.py` exposes workflow list/show tools and `ruler://workflow-contracts` resources, with controlled run tools; supports stdio and Streamable HTTP. All four companion servers now contain additive asset reads; RULER keeps its PostgreSQL workspace boundary, with declared installed-runtime provenance verified by digest. Complete real-server discovery checks pass for all four projects; expected native runtime limitations remain explicit under T05/T06.
- Existing testing: pytest default suites in `tests/` and `app/backend/tests/`; Node library tests and Vitest component tests in the frontend. PostgreSQL integration uses `LUNAR_TEST_DATABASE_URL` (database name ending `_test`). Application E2E uses `@pytest.mark.e2e`, `--run-e2e`, and isolated `LUNAR_E2E_DATABASE_URL` via root `conftest.py`.

## Dependency order

`T01 -> T02 -> T03 -> T04 -> T05 -> T06`

`T02 + T05 -> T07`; `T02 + T06 -> T08`; `T07 -> T09`; `T07 -> T10`; `T08 + T09 + T10 -> T11`; `T03–T11 -> T12`

## Completed checkpoint — 2026-10-21

- Original completed tasks T01–T05 were preserved; T06–T12 and all final gates are now complete.
- The full offline E2E suite passes 34 cases with one existing live-provider opt-in skip. The full release command passes 729 Python tests, frontend checks, static checks and licensing/disclosure checks.
- All four current real MCP inventories reconcile: 1,290 skills and 462 converted graphs. Native qualification and inspection-only gaps are kept separate.
- BioAgents' user-authorized exporter update preserves original execution/report semantics while adopting source registrations. All 16 native workflow cases, all 73 retained domain regressions and the source-report byte roundtrip pass.
- Earlier legacy ZIP, fixture, restore-path and session-timeout failures are resolved by the current passing run. The separate converted package was investigated but was not substituted for the retained parity exports.

## Phase 1 — Source and persistence contracts

- [x] **T01 — Freeze the four server discovery and conversion contracts**
  - Evidence: `docs/mcp-source-contracts.md`; checked native response shapes and canonical registry counts; `test_mcp_project_discovery.py` and source-identity tests.
  - Change:
    - Record each server's launch configuration, transport, authentication needs, catalog pagination, resource/tool response envelopes, ordinary-skill payload access, workflow descriptors, schema/reference access, and actual invocation capability. Use the entrypoints above and the normalizer's repository adapters as evidence.
    - Define one internal source identity and revision contract: owner, source kind, imported version or connection ID, display name, content digest, native identity/aliases, workflow `(namespace, id, version)`, conversion diagnostics, and separate conversion/runtime status. Define source-qualified model handles and links so duplicate native names remain distinct.
    - Specify adapter reads for skill bodies and the transitive schema/reference closure needed for conversion. If the current server omits these, specify a minimal source-owned read addition with its exact allowlisted scope; no local-filesystem fallback inside Lunar. Define how supported workflow constructs map to current PRISM and reject unsupported execution semantics explicitly.
  - Dependencies: None.
  - Tests: Plan fixtures in `app/backend/tests/` from real read-response shapes for all four projects; review their completeness against registries and the workflow-skill/v1 validator. Fixtures must exclude credentials and generated scientific outputs.
  - Success criteria:
    - A checked contract matrix names every required read, its owning server interface, required payloads, and runnable versus inspection-only posture. No missing ordinary-skill or schema access is disguised as an empty successful catalog.
    - Same-named skills from two sources have distinct stable identities; native aliases and canonical workflow identities are preserved explicitly.

- [x] **T02 — Persist connections, source revisions, and chat selections**
  - Evidence: migration `0016_mcp_connections`, owner-scoped repository, real PostgreSQL migration/backfill/revision/deletion tests in `test_mcp_connection_repository.py`. Turn-dispatch use of these records belongs to T08.
  - Change:
    - Add Alembic migration(s) and backend records for owned MCP connections, validated converted revisions/files, and per-chat source selections. Reuse existing package/version storage and validation where compatible rather than building a parallel package format.
    - Persist connection display name, adapter, stdio command/argument array/working directory or HTTP endpoint, credential references, latest sync outcome, and diagnostics. Follow the existing encrypted credential pattern in `modules/ai_models.py`; never return plaintext secrets in catalogs, errors, or exports.
    - Persist per-turn revision bindings independently of mutable chat selections. Backfill existing chats according to the scope above. Define deletion invalidation so removed sources cannot be invoked and unrelated packages/chats remain untouched; retain historical turn identities without retaining connection secrets.
  - Dependencies: T01.
  - Tests: Migration and owner-isolation integration tests in `app/backend/tests/`, using its existing PostgreSQL fixture; default backend command below. Cover backfill, restart persistence, duplicate names, and deletion of one source among several.
  - Success criteria:
    - Upgrade preserves existing imported versions/chats; connections, revisions, and checkbox selections survive restart and are visible only to their owner.
    - A historical turn still identifies the exact version used after refresh or checkbox changes; a deleted connection leaves no reusable credential or executable selection.

## Phase 2 — MCP ingestion and PRISM availability

- [x] **T03 — Add managed outbound MCP sessions**
  - Evidence: ten real stdio/Streamable HTTP transport checks cover authentication failure, pagination, bounded initialization/request timeouts, healthy catalogs that outlive one request timeout, cancellation and process cleanup; application recovery/shutdown hooks live in `server.py`. RULER's full inventory also passes beyond the former session deadline.
  - Change:
    - Add an outbound client boundary beside existing backend services, registered through `server.py`; use the installed MCP SDK's supported APIs without changing Lunar's inbound MCP server contract.
    - Support stdio for all four local projects and Streamable HTTP for the servers that expose it. Start configured stdio commands as argument arrays in the configured execution environment; make clear that paths resolve on the backend host/container, not the browser's computer.
    - Implement initialize/capability negotiation, paginated list/read/call operations, bounded timeouts, cancellation, and session/process cleanup on failure, deletion, and application shutdown. Forward only configured credentials to the intended endpoint/process.
  - Dependencies: T02.
  - Tests: Backend tests with real lightweight stdio and HTTP MCP test servers, covering handshake, pagination, authentication failure, timeout, disconnection, cancellation, and process cleanup; use default backend command below.
  - Success criteria:
    - Both transports return their advertised content through MCP; failed initialization produces a specific connection error and leaves no orphaned process/session.
    - One user's connection cannot be read, called, or deleted by another user; stored secrets do not appear in responses or logs.

- [x] **T04 — Read complete project inventories through MCP**
  - Evidence: adapters and source validation reconcile all four real public MCP inventories without native execution. Mathformer, BioAgents and Abducer pass together; RULER passes separately through its PostgreSQL-backed stdio server (105 skills, 63 workflows, 245 assets; all 63 graphs converted). Its native suite passes 29 MCP/source/PostgreSQL cases; 32 source/workflow/HTTP cases and all five database deployment checks pass. The expanded two-workspace read-isolation case passes; skills, hooks, MCP/workflow registry validators and REUSE pass. Lunar's 34 source-validation/adapter regressions pass. T12 retains the full application/final acceptance gates. Abducer's real MCP/PRISM compatibility case passes for 255 skills, 34 converted inspection-only workflows and 786 assets. Its 40 MCP/plugin tests, nine workflow-projection tests, native generation/normalization checks and root/plugin licensing pass. The source changes are in Abducer commit `0654f5a1`; its concurrent cleanup removed request planning records, which were not recreated. Private canonical skills remain gated references.
  - Change:
    - Implement T01 adapters using resources/templates and explicit read tools as actually advertised; discover every page and resolve native response envelopes into the shared contract.
    - Complete any T01-required additive read exposure in the owning project MCP server, limited to existing skill instructions and referenced descriptor/schema assets. Preserve its invocation authority and existing tools. Track these as explicit companion changes rather than hardcoding developer checkout reads in Lunar.
    - Read Agent Skills metadata/body and required resource references; validate workflow-skill/v1 documents with the supplied schema and semantic rules. Resolve canonical identities through declared aliases, not punctuation replacement. Reject duplicate identities, missing references, unsafe paths/YAML, and unsupported schema versions with source-specific diagnostics.
  - Dependencies: T03.
  - Tests: Project-shaped adapter fixtures plus local MCP integration tests in `app/backend/tests/`; reuse the normalizer's malformed/dataflow cases where relevant. Test tool-only/resource-only reads, multiple content blocks, pagination, missing files, and one invalid item among valid items. Run companion servers' narrow read-contract tests when changed.
  - Success criteria:
    - Each project yields a reconciled inventory of ordinary skills and workflow contracts, including explicit gaps and runtime posture. Counts and identities match the source catalog, including entries beyond the first page.
    - Adding a connection performs reads/conversion only; no workflow run, generated proof/report, or native side effect is triggered.

- [x] **T05 — Convert validated content into source-bound PRISM revisions**
  - Evidence: the combined strict real-server check passes for all four projects (4 passed, 526.94s): 1,290 compiled skill artifacts and all 462 workflow graphs, with no scientific invocation. Switches preserve ordered first-match/default routing, typed branch exports and inherited inputs; nested required string selectors use source-derived views checked against canonical payloads. Optional ports preserve omission versus JSON null; zero/multi-port calls and parallel joins retain source dataflow. All 50 focused compiler/runtime tests pass, including actual selected-only MCP calls, view tampering rejection, optional-view propagation, Unicode selectors, parallel results and branch failure-policy qualification. Unsupported schema/control/policy semantics remain explicit non-runnable diagnostics; no human approval, loop exhaustion success or native authority is fabricated. Atomic refresh, source identity and last-good-revision regressions pass in the full default suite.
  - Change:
    - Add a deterministic workflow-skill/v1 compiler at the package ingestion boundary; feed generated source through the existing PRISM parser/checker/compiler and source-derived graph projection. Keep raw source documents, dependency digests, and descriptor-to-PRISM source mappings inspectable.
    - Preserve typed inputs/outputs, ordered steps, branches, parallel work, bounded loops, gates, failures/retries, handoffs, effects, budgets, and authority ceilings. Preserve opaque native boundaries as such; never flatten a modeled multi-step graph into an invented generative call.
    - Convert ordinary skills into the existing skill representation plus typed PRISM declarations/bindings where the source supplies an executable contract. Preserve prose and references for model activation; unbound/prose-only/specification-only entries remain inspectable with explicit non-runnable status, without fabricated implementations.
    - Publish a validated revision atomically. Repeated unchanged ingestion must not duplicate skills or generated revisions; changed inputs invalidate affected bindings. A failed sync retains the last successful revision and exposes item-level failures without claiming a complete new catalog.
  - Dependencies: T04.
  - Tests: Backend compiler tests for each supported construct and four project fixtures; compare source mappings, graph paths, types, and representative evaluation traces, not just generated text. Cover invalid dataflow, absent schema closure, unsupported semantics, deterministic output, and interrupted sync. Run default backend command below.
  - Success criteria:
    - Each published runnable entry parses, type-checks, compiles, and retains the source contract's observable semantics and source identity; its graph is derived from the generated PRISM.
    - A human gate cannot become an automatic pass; bounded-loop exhaustion/failure cannot become success. Unsupported or unbound entries show the precise reason they cannot run.
    - Unchanged refresh leaves catalog identities/counts unchanged; unsuccessful refresh does not replace a working revision with partial content.

- [x] **T06 — Execute permitted MCP bindings through PRISM**
  - Progress: real PRISM-to-MCP execution, source-schema validation, per-call ownership/interface checks, limits, receipts/replay artifacts, durable history, and chat dispatch are implemented. The Runs tab now provides revision-pinned bundled schemas, omission/null controls, background execution, owned history/cancellation and durable detail links. Both real stdio/HTTP browser lifecycle cases pass. Mathformer's genuine read-only `repo:status` action passes through PRISM and its public dispatcher (1 passed, 66.49s); dispatcher identity metadata is checked separately from its typed HubResult. SDK output-envelope validation precedes domain unwrapping, with private validation errors redacted. All 57 focused runtime/API/client checks pass. Existing ZIP browser execution/export/report/chat regression passes with complete reasoning traces. Final release/application gates remain required. Unsupported cost ceilings, environment/profile pins, retry/resume and failure dispositions still prevent runnable publication.
  - Change:
    - Extend the established PRISM effect/execution boundary and run records to resolve a converted binding to its exact owned connection and revision, call only an advertised permitted operation, validate typed results, and record native receipts/artifact references and provenance.
    - Keep MCP invocation on the backend; do not expose secrets or bypass the server's controlled dispatcher with a local import/CLI. Integrate native errors, cancellation, timeout, and declared retry/budget limits with existing run states and reasoning events.
    - Check live availability and binding posture before invocation. Abducer and BioAgents' inspected planning-only interfaces remain read/planning capabilities unless a genuine execution interface is supplied; remote paths are not automatically downloadable Lunar artifacts.
  - Dependencies: T05.
  - Tests: Real PRISM runtime plus local MCP server integration in `app/backend/tests/`; assert inputs, call counts/order, typed outputs, failure states, receipts, and no invocation for unbound entries. Preserve existing PRISM/report/provenance tests.
  - Success criteria:
    - A supported converted workflow executes its real MCP binding and produces an attributable run result; malformed outputs and native failures cannot produce a successful report.
    - Inspection-only, deleted, unavailable, foreign-owned, or mismatched-revision bindings are rejected before remote execution. Existing ZIP workflow execution remains unchanged.

## Phase 3 — Catalogs and package management

- [x] **T07 — Expose all-source catalogs without weakening version isolation**
  - Evidence: account-scoped catalog/lifecycle reads and mutations pass real-fetch owner/stale-response regressions. The owned aggregate API test covers imported/MCP source groups, search and exact detail binding. Mixed-source browser acceptance proves duplicate connected IDs stay distinct without a selected workspace; the retained ZIP browser journey proves exact imported file/run/report access and saved-chat binding across version changes.
  - Change:
    - Add authenticated connection create/list/detail/refresh/delete endpoints over T02 records and T03 sessions. Creation starts discovery/conversion; refresh exposes progress and its final outcome; deletion closes the session, invalidates active derived revisions/selections, and removes stored credentials. Reject foreign-owned IDs and invalid transport configuration before starting a session.
    - Add owner-scoped aggregate package/connection, skill, and workflow reads alongside the existing version-specific APIs. Extend `skills/routes.py`, package catalog projection, and workflow listing boundaries to return explicit source groups, revisions, counts, status, and qualified detail links.
    - Adjust `domain_packages/middleware.py` only where aggregate reads require it. Details, files, runs, and artifacts still require their exact owned source/version; never rely on an ambient global selection to resolve an aggregate item.
  - Dependencies: T02, T05.
  - Tests: Extend `test_repository_source_projection.py`, `test_package_repository_api.py`, and skill/API tests; cover no active version, multiple versions/connections, duplicate native IDs, search, foreign ownership, partial connection failures, and stale detail links.
  - Success criteria:
    - Connection lifecycle endpoints persist configuration, return progress/errors without secrets, and remove connection access on deletion; all remain usable without an active imported version.
    - A user with no selected package can retrieve all owned source groups and search both imported and MCP skills/workflows. Results never include another owner's content.
    - Detail/file/run requests resolve to the chosen source even when another workspace version is active; existing version-specific API behavior still passes regression tests.

- [x] **T08 — Enforce saved chat package availability on the backend**
  - Progress: backend selections, immutable turn snapshots, filtered capability discovery/activation, and qualified MCP dispatch are implemented. `test_chat_package_api.py` verifies real native execution while checked and blocks a later model invocation after unchecking. Explicit frontend base-version pins now preserve saved chats and streaming turns across workspace changes; account-scoped history still enforces owner isolation. Real browser acceptance now proves two checked native sources execute against distinct connections, unchecked/all-unchecked forced calls are rejected without native ledger entries, and saved choices survive reload/workspace changes.
  - Change:
    - Extend `modules/chat.py` configuration/history/context and `domain_packages/planning.py` to consume saved source selections, validate ownership/readiness, freeze revisions per turn, and route each selected capability into its own source-bound execution context.
    - Filter model-visible skill metadata, activation reads, planner resolution, and invocation by the enabled source set. Preserve the existing tool toggle as an additional constraint; selecting a package never implicitly enables a disabled tool.
    - Enforce the same allowlist at dispatch, including planner arguments, nested workflows, handoffs, saved continuations, and IDs suggested by prior messages. Revalidate deletion/unavailability before starting a new native call. Preserve in-flight turn bindings when workspace or next-turn selections change.
  - Dependencies: T02, T06.
  - Tests: Extend `test_package_chat_api.py`, `test_package_selection.py`, and `test_modules.py`; test two enabled sources, same-named entries, all unchecked, forged IDs, hidden nested calls, deleted sources, reopening history, and changing selections while a turn streams.
  - Success criteria:
    - The model can discover/activate/invoke capabilities from two checked sources in one chat, each against the correct version. Unchecked sources are absent from capability discovery and blocked at invocation even if explicitly named.
    - An empty source set permits ordinary chat but no package capability invocation. Selection changes survive reopen and never retarget past turns or background runs; ownership and existing publication gates remain enforced.

- [x] **T09 — Rename Repository to Packages and add connection management**
  - Evidence: stdio/HTTP browser scenarios create, discover, refresh, diagnose and delete real connections. Mixed-source acceptance imports/deletes a ZIP while preserving both connections. The retained ZIP journey verifies export and import failure isolation; accessible UI regressions verify deletion state survives reload.
  - Change:
    - Update `repository-page.jsx`, `app-shell.jsx`, and routing to display **Packages**, listing imported versions and MCP connections with their distinct types/statuses. Provide the exact actions **Import package** and **Add MCP connection**.
    - Add an MCP connections page reachable from Packages, with a transport-appropriate form, discovery/conversion progress, counts, last successful sync, errors, explicit refresh, and Delete connection. Explain stdio host path resolution in that form.
    - Preserve imported package export/delete behavior. Delete connection must close sessions, remove its derived active catalog, and invalidate chat selections without deleting the external repository or unrelated imported packages.
  - Dependencies: T07.
  - Tests: Frontend component tests using `npm --prefix app/frontend run test:ui`; API lifecycle tests using default backend command. Cover add, failure/retry, reload, refresh, imported delete, connection delete, and keyboard-accessible forms/dialogs.
  - Success criteria:
    - Packages lists every owned imported package version and connection; both requested add actions are visible. Every item exposes the appropriate delete action.
    - A connection added through the page progresses to a populated catalog or actionable error; deleting it removes its active skills/workflows and prevents new calls without affecting the external project.

- [x] **T10 — Group Skills and Workflows by package or connection**
  - Evidence: real browser acceptance renders imported and two MCP groups in both catalogs, opens distinct qualified links for identical capability names, and retains inspectable last-good graphs after failed refresh with execution disabled. API and real-fetch tests cover search, empty/foreign ownership and stale responses; 22 existing browser regressions pass.
  - Change:
    - Update `skills-page.jsx`, `skill-detail-page.jsx`, skill hooks, `prism-page.jsx`, and catalog/bundle hooks to consume T07 groups. Make source the top-level grouping, retaining useful existing skill organization within each group.
    - Rename the Prism navigation/section heading to **Workflows**, retain PRISM terminology for language/source views, and show imported and MCP workflow groups with qualified selection/deep links and runtime/conversion status.
    - Remove the shell's single-selected-version gate for aggregate Skills/Workflows views. Isolate caches and late responses by owner/source/revision; provide loading, empty, and failure states per source so one offline server does not hide other sources.
  - Dependencies: T07.
  - Tests: Node library tests with `npm --prefix app/frontend test` and component tests with `npm --prefix app/frontend run test:ui`; cover mixed groups, duplicate names, search/counts, stale responses, no selected version, and detail navigation.
  - Success criteria:
    - Skills lists imported and MCP skills under their own source names; Workflows does the same for workflows. Both work with no active workspace version.
    - Selecting either of two identically named items opens its correct instructions/PRISM graph; offline/specification-only entries remain inspectable and cannot present a runnable action.

## Phase 4 — Chat controls and acceptance

- [x] **T11 — Add the chat Packages modal**
  - Progress: source checkboxes, saved selections, failed-save drafts, offline states and stream locking are implemented. The real browser acceptance now checks two MCP sources, executes each through the HTTP model boundary, changes selections, reopens after workspace changes, and proves forced unchecked/all-unchecked invocations cannot make native calls. Saved-chat reload under interrupted StrictMode initialization is fixed and regression-tested. All 81 component tests, 88 frontend logic tests, 22 existing browser regressions and the production build pass. Full release/application gates remain part of T12.
  - Change:
    - Add a Packages modal beside the existing Tools dialog in `chat-conversation.jsx`. List every owned imported source and MCP connection with an accessible checkbox, source type, and availability state; apply T02 defaults and T08 persistence.
    - Send source-qualified selections through the existing chat request boundary and restore them with saved chat context. Explain unavailable entries in place, keep them from being newly enabled, and surface save/validation failures without displaying an unsaved selection as accepted.
    - Keep current turn controls frozen while streaming; changes between turns affect subsequent turns only. Package choices must not disappear when the workspace version changes or when a source is temporarily offline.
  - Dependencies: T08, T09, T10.
  - Tests: Vitest component coverage for selection, restoration, all unchecked, failed saves, offline/deleted entries, keyboard operation, and stream locking; Node tests for request serialization/history state. Use both frontend test commands below.
  - Success criteria:
    - Opening Packages shows all sources and one accurate checkbox per source; checked means the model may use that source in this chat, subject to its actual runtime status and enabled tools.
    - After changing two checkboxes, sending a message, and reopening the chat, both UI and backend use the same selections. No checkbox or tool toggle grants access to an unchecked source.

- [x] **T12 — Prove the complete application path and document setup**
  - Evidence: the complete offline application E2E command passes (34 passed, one expected live-provider skip, 1895.23s). It covers both MCP transports, grouped catalogs, persistent backend-enforced chat selections, refresh/deletion/cancellation/history, import/export, source/report/provenance paths, matched production backup/restore, and genuine read-only Mathformer execution. All four current real-server inventories reconcile: Mathformer 188 skills/318 graphs, BioAgents 742/47, Abducer 255/34 and RULER 105/63. All 1,290 skill payloads and 462 graphs convert, with expected inspection-only gaps asserted and no scientific discovery executions. BioAgents' 16 native workflow paths, 73 retained domain oracles and byte-preserving source-report ZIP roundtrip pass. The full release command also passes (729 Python, 77 expected opt-in skips; 81 component, 88 logic and 22 browser regressions; static, license and disclosure checks).
  - Change:
    - Add `tests/e2e/test_mcp_packages.py` for a real Lunar backend/database/frontend and real local stdio/HTTP MCP fixture servers. Exercise UI connection creation, automatic conversion, grouped catalogs, actual PRISM invocation, chat allowlisting, refresh, and deletion. A deterministic model/provider may choose tool calls, but do not mock MCP transport, conversion, PRISM runtime, or backend authorization.
    - Add `tests/e2e/test_project_mcp_catalogs.py` to start each of the four real project servers in its prepared environment, reconcile complete read inventories, and convert their exported contracts through Lunar. Use the four paths above as configurable test inputs; missing required project environments must fail an explicitly requested run, not silently skip it. Never run their scientific workflows just to prove discovery.
    - Mark both modules `e2e` and keep them excluded by default. Document prepared environments, isolated database, local test-server setup, and configurable project roots/launch commands in `app/README.md`/test setup. Extend existing setup instead of replacing the user's current README edits.
  - Dependencies: T03, T04, T05, T06, T07, T08, T09, T10, T11.
  - Tests: Exact opt-in commands below. Reuse `tests/e2e` application helpers and existing frontend browser conventions. Retain existing import/export, chat, report, provenance, and workflow regressions.
  - Success criteria:
    - Automated browser acceptance proves Packages actions/deletion, source-grouped Skills and Workflows, and persistent chat checkboxes; backend/native call evidence proves only checked sources are invoked.
    - Real-server checks pass for Mathformer, BioAgents, Abducer, and RULER with reconciled inventory identities/counts and explicit expected inspection-only gaps. No missing skill payloads or unsupported conversions are counted as successful executable imports.
    - An unchanged refresh creates no duplicates, a failed refresh preserves the last valid catalog, and deleting one connection prevents subsequent calls while leaving other groups usable.

## Final verification

Run from the repository root in prepared environments. The default commands make no live provider calls; required database-backed checks must run with the isolated PostgreSQL fixture configured, rather than being accepted as skipped.

Final verification checkpoint (2026-10-21): all required gates pass. The full
release command passes with 729 Python tests and 77 expected opt-in skips,
81 frontend component tests, 88 frontend logic tests, 22 existing browser
regressions, and all static, license and disclosure checks. The production build
and refreshed local worker/backend images pass. The complete offline E2E suite
passes 34 cases, with the genuine-provider case left behind its existing opt-in
flag (1895.23s). This single run includes all four real MCP servers, all 1,290
skills and 462 workflow graphs, real native read-only qualification, BioAgents'
16 workflow paths and 73 retained domain oracles, source-report byte roundtrip,
and matched production backup/restore. The three focused BioAgents application
gates also pass together (564.36s). No required gate remains failed or pending.

Verification log: `/private/tmp/lunar-complete-e2e-20261021-final.log`.
Current four-project receipts reside in the `test_complete_project_catalog_*`
directories under pytest session `pytest-1962`; all discovery receipts assert
zero native execution. Runtime eligibility remains 58 Mathformer workflows and
inspection-only for the other current source interfaces; graph conversion is
not represented as scientific execution qualification.

The earlier stale repository projection fixture failure is resolved: the fixture uses the established runnable PRISM contract with a materialized execution registration, and the full rerun passes. Package validation was not weakened.

- [x] Default Python suite: `uv run --group mcp-backend pytest` with `LUNAR_TEST_DATABASE_URL` set to an isolated database ending `_test`; ordinary unit/integration tests pass, and E2E/slow/expensive/live tests remain opt-in under existing rules.
- [x] Frontend logic: `npm --prefix app/frontend test`; all library tests pass.
- [x] Frontend components: `npm --prefix app/frontend run test:ui`; all component tests pass.
- [x] Frontend production build: `npm --prefix app/frontend run build`; build succeeds.
- [x] Application acceptance: `uv run --group mcp-backend pytest --run-e2e tests/e2e/test_mcp_packages.py` with isolated `LUNAR_E2E_DATABASE_URL` and documented application/worker prerequisites; every new cross-boundary acceptance scenario passes.
- [x] Four-project compatibility: `uv run --group mcp-backend pytest --run-e2e tests/e2e/test_project_mcp_catalogs.py` with the four prepared project environments and documented launch configurations; all four real MCP discovery/conversion cases pass. Inspection-only posture is an expected asserted outcome, not permission to skip missing content or claim execution.
- [x] Native controller qualification: `uv run --group mcp-backend pytest --run-e2e tests/e2e/test_project_mcp_runtime.py`; the genuine Mathformer read-only repository-status action executes through PRISM and MCP, validates typed results, and produces attributable runtime receipts without scientific execution.
- [x] Existing offline application E2E regression suite: `uv run --group mcp-backend pytest --run-e2e tests/e2e`; existing import, selection, planner, report, and provenance behavior passes under the established isolated setup. Existing live-provider tests retain their separate existing opt-in flag.
- [x] Repository release checks: `./check.sh` in the configured development environment, including existing license/header conventions and frontend browser checks. Review the final diff for changes limited to these requirements and any explicitly tracked companion MCP read interfaces.

Completion requires the full verification above, including required E2E and real-project compatibility runs. A plan, generated graph, successful schema check alone, or skipped required test is not implementation completion evidence.


### BioAgents exporter follow-up (completed)

The user authorized updating BioAgents' standalone exporter. It now pins the
current portable format, emits source-bound execution annotations, preserves
original source and scientific report hooks, and supports the host's single run
contract while retaining native mode policy. The separate converted package was
not substituted for the retained parity inputs. Current genuine CLI exports are
`/private/tmp/bioagents-current-authoring-v4-20261021.zip` (742 skills, 204 data
sources, 16 derived registrations) and
`/private/tmp/bioagents-current-reports-v4-20261021.zip` (the same source plus two
owner-filtered saved reports).

BioAgents' exporter verification passed 80 cases with one existing opt-in skip,
including the standalone oracle requiring all 93 domain/report cases to pass.
Scoped REUSE checks pass for all 34 changed exporter files; the optional full
companion license scan was stopped and is not counted as passing. Lunar's 19
focused model/reasoning cases verify root/nested variants, payload preservation,
rejection of forged or ambiguous constructors, and compiler-identity-based
reasoning alias reconciliation. The three current BioAgents application gates
pass together. PRISM's source checkout and BioAgents' dependency pin are unchanged.

The two independently generated v4 CLI archives contain identical hashes and
sizes for all 31,224 non-report files. Authoring ZIP SHA-256:
`1c66041e786b2d80d148149012d457b6aa885849676ed884fa51b22263f99123`.
Report-inclusive ZIP SHA-256:
`8d266de386e129f6c6d5d6f3f779d98eb568a36ea0d69a8117e449e04fa74923`.
