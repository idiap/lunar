<!--
SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>

SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
Neuro-symbolic AI Group

SPDX-License-Identifier: Apache-2.0
-->
# Lunar installation and operations

Lunar serves an authenticated workspace and generic planner against one selected,
user-owned package version. A fresh installation has no domain catalog. Importing
a ZIP validates and stores it; only an explicit runtime preparation installs its
locked dependencies into an isolated worker image.

## Fresh Docker installation

Run from the Lunar repository root. Docker Engine/Compose must be available.
Use an absolute, non-symlink storage path on the same Docker host. Docker Desktop
must share that directory; a Linux host or WSL2 uses its Linux filesystem path.
The backend and Docker daemon must see the same absolute path so worker mounts
resolve correctly.

```sh
uv run --no-project scripts/build_worker_image.py
uv run start.py
```

The startup script checks Docker and Compose, then automatically creates `app/.env`
if it is missing. Run it with [uv](https://docs.astral.sh/uv/getting-started/installation/),
which manages Python automatically. It generates random
database credentials, an authentication secret and a persistent Fernet encryption
key, creates `var/packages`, and sets its absolute path. The configuration file is
created with owner-only permissions. Existing configurations are preserved.
It then validates Compose and builds and starts the database, backend and frontend.

For a shared deployment, generate settings before starting services with
`uv run --no-project --python 3.11 scripts/configure_local_env.py`, then edit `app/.env` for your storage,
public URL and mail settings, and set `BYPASS_VERIFICATION=false` before running
`uv run start.py`.

For development with an unpublished locked PRISM commit, `start.py` detects a
checkout at `../prism`, or uses `LUNAR_PRISM_REPOSITORY=/path/to/prism` when set.
It builds both backend and worker images from the exact committed revision in
`pyproject.toml` and `uv.lock`, then starts Compose without rebuilding those
images against GitHub. This mode uses the Python interpreter managed by uv. It
does not use uncommitted PRISM changes or change the dependency pins. Without a
local checkout, the ordinary Docker build fetches the locked revision from GitHub.

Open the configured `PUBLIC_BASE_URL` (default `http://localhost:8080`). Signup
uses the configured Resend sender and email verification. For local testing, set
`BYPASS_VERIFICATION=true` in `app/.env` and rebuild/recreate the backend. New
accounts skip email and can sign in immediately; they remain verified when the
flag is disabled. The generated local configuration enables bypass; the example
template defaults to `false`. Existing unverified accounts are unchanged.
Model credentials are
owned by the signed-in user and encrypted in PostgreSQL; they never enter ZIPs or
worker environments. Set a persistent Fernet `ENCRYPTION_KEY` before production.
`AUTH_SECRET` and the encryption key must be backed up separately from artifacts.
Generate the Fernet key with
`.venv/bin/python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'`
and put the result in `app/.env` as `ENCRYPTION_KEY`. It must be 32 bytes encoded
as URL-safe Base64, not a hexadecimal string. Keep the same key once credentials
have been saved; replacing it makes existing credentials unreadable.

The API waits for PostgreSQL, applies Alembic migrations, ensures application
tables, and reconciles interrupted imports, preparations, runs and reasoning.
There is no startup catalog seed, domain import or sibling checkout dependency.
The trusted API owns Docker lifecycle control; uploaded code receives only its
four read-only collection mounts, one run output directory and scoped callbacks.
The socket and database/provider credentials never enter package workers.

The Compose database volume and `LUNAR_PACKAGE_STORAGE_ROOT` survive ordinary
container recreation. Do not remove volumes when preserving data. After code
changes, rebuild the backend rather than restarting its old image:

```sh
docker compose --env-file app/.env -f app/docker-compose.yml up -d --build --no-deps backend
```

Runtime images are version-specific and can be prepared again if the host loses
its image cache. Preparation uses `LUNAR_WORKER_IMAGE`, never a caller-supplied
image. Dependencies may be fetched during preparation. A failed or interrupted
preparation leaves the package browsable with a visible failure state.

### Runtime disk maintenance

Package deletion keeps its durable database marker until image and file cleanup
succeeds. Docker failures are logged and shown on the deleting version; the API
retries pending deletions every five minutes and after a restart.

New runtime images carry an `org.lunar.storage` label derived from the absolute
package-storage root. Every five minutes, maintenance also collects labelled
images older than 24 hours when neither a retained package version nor an active
run references them. Preparation locks and Docker's non-forced image deletion
protect concurrent preparations and containers. Each installation must use a
unique storage root. Legacy images without this label are left untouched because
they may belong to another installation sharing the Docker daemon.

To preview this same collection on the Docker host, set `DATABASE_URL` to the
installation's database and `LUNAR_PACKAGE_STORAGE_ROOT` to its package root:

```sh
uv run --group mcp-backend python scripts/cleanup_runtime_images.py
uv run --group mcp-backend python scripts/cleanup_runtime_images.py --apply
```

Build cache is shared by projects using the selected Docker builder, so trimming
is opt-in. Operators can add `--prune-build-cache` to either
command to preview/apply a trim toward 10 GB, retaining cache used in the past
24 hours. Use `--cache-budget 5GB` to select another budget. Recent, in-use, and
image-shared data can keep actual usage above the target. This is a one-time trim,
not a persistent Docker cache limit. For recurring maintenance, set
`LUNAR_BUILD_CACHE_BUDGET=10GB` in the backend environment (or Compose env file)
and restart/recreate the backend. This opts the backend into the same trim at
startup and hourly thereafter; leave it unset to disable shared-cache pruning.
The budget is a target subject to the same recent/in-use cache exclusions.
See [Docker's cache pruning options](https://docs.docker.com/reference/cli/docker/buildx/prune/).
No command here deletes volumes or containers.

The E2E database fixture removes runtime tags belonging to that disposable
database before resetting its schema and during teardown, including failed tests.
Cleanup failures preserve database identities and fail teardown so later runs can
retry instead of silently abandoning images. Stopping a test process forcibly can
still skip teardown; its next database setup retries cleanup.

After changing the host-owned worker code (`domain_packages/worker/main.py` or
`prism.py`), prepare each selected package runtime again. An already-ready runtime
refreshes those two files in a new immutable image while retaining its installed
dependencies. Updating the API or the base worker tag alone does not update the
image ID pinned to a prepared package. Existing runs retain their original image.

## Package and report behavior

Import and select a ZIP using the sidebar. Repeated uploads create new versions;
failed uploads preserve the previous selection and versions. The workspace caches
by owner/version and restores a saved chat's original binding before reading it.
Switching selection creates a new conversation context; running work retains its
original owner/version. Tool-free chat needs no package.

Use Prepare runtime before execution. Modes, JSON input schemas, optional graph
assets, source bindings, model requirements and domain policies come from the
selected package. Public network reads require both explicit run authority and
`LUNAR_ALLOW_LIVE_NETWORK=1`. A worker remains offline; authorized external reads
and model calls cross bounded host callbacks.

The Run dialog renders labeled controls from the live-mode input schema (or the
workflow's default schema). It supports text, numbers, booleans, choices, nested
objects and lists, applies schema defaults, and validates before submission.
Dataset IDs are supplied by the dataset picker. The backend remains the final
validator. Frontend checks: `cd app/frontend && npm test && npm run test:ui && npm run build`.

### Package iteration CLI

The repository includes a dependency-free CLI for the same upload, preparation,
and run APIs used by the interface. Set credentials through the environment so
the password does not enter shell history:

```sh
export LUNAR_URL=http://localhost:8080
export LUNAR_EMAIL=developer@example.org
read -rs LUNAR_PASSWORD && export LUNAR_PASSWORD

python3 scripts/lunar_cli.py cycle ./dist/package.zip inventory \
  --inputs @./inputs/inventory.json
```

`cycle` uploads a new version, prepares its isolated runtime, submits the
workflow, waits for a terminal state, and prints one JSON document containing the
version, preparation, and final run. Progress goes to stderr, so stdout can be
redirected to a result file. It returns a nonzero status for a failed workflow.
Use `--no-wait` to return after submission, `--ai-model-id UUID` for a workflow
that requires a configured model, and `--network-authority` to opt into declared
public network reads when the server allows them.

The individual operations are also available for debugging or scripting:

```sh
python3 scripts/lunar_cli.py upload ./dist/package.zip
python3 scripts/lunar_cli.py prepare VERSION_UUID
python3 scripts/lunar_cli.py workflows VERSION_UUID WORKFLOW_ID
python3 scripts/lunar_cli.py run VERSION_UUID WORKFLOW_ID \
  --inputs '{"count": 41}'
```

`workflows` prints the runnable registrations, including each workflow's expected
`input_schema`. `--inputs` is intentionally required for every run and accepts an
inline JSON object, `@file.json`, or `-` for stdin. The server performs the final
schema validation. For automation, an existing cookie value can replace the
email/password exchange through `LUNAR_SESSION_TOKEN`; the default cookie name is
`report_session` and can be changed with `LUNAR_SESSION_COOKIE_NAME`.

Export ZIP takes a read-only database snapshot and verifies all required file
bytes. It includes current reports and revisions, original provenance, attachments,
section/output lineage and required historical run facts. It excludes accounts,
chats, model secrets, editable templates and unrelated runs. Importing the result
allocates new owner/version IDs; original receipts remain historical evidence.
Imported generated reports stay read-only. Manual report edits preserve history.
The Prism page also exports the currently selected workflow as a scoped evidence
ZIP containing its exact source closure, generated visualization, execution
bindings, run summaries, and stored PROV-JSON/JSON-LD documents. Each export
includes the visualization as both structured JSON and a standalone SVG.

Template placeholders occupy their own line (`{{output_key}}`) and bind to a
compatible completed output in the current version, with both provenance formats.
Template execution does not run workflows. Generated reports and sections retain
frozen template/output lineage. The API and UI expose PROV-JSON and JSON-LD;
missing original formats are reported as unavailable, never fabricated.

HTTP/MCP requests use `X-Lunar-Package-Version` or `package_version_id` in protected
links. The Home page provides the selected MCP URL. Stdio requires explicit
`LUNAR_STDIO_USER_ID` and `LUNAR_STDIO_VERSION_ID` and returns publication as
unavailable. See [selection and export contracts](backend/domain_packages/SELECTION.md)
and [worker boundary](backend/domain_packages/worker/README.md).

## Backup, restore and recovery

PostgreSQL contains resource/report content, lineage and file receipts; package
storage contains runtime trees, local datasets, attachments and run artifacts.
Back up both at one quiescent application checkpoint. A database dump alone cannot
restore required bytes. Keep authentication/encryption secrets separately and
retain the worker base/dependency lock declarations.

New checkpoints record their original storage root. Restore verifies each native
run's canonical owned path before rebasing it to the new root, preserving artifact
downloads and subsequent exports. Older checkpoints without this metadata retain
their original path binding and should be restored at the original storage path.

Run the operator script on the Docker host with permission to read/write all package
files (use `sudo` on Linux). It stops the API and only workers mounting this
installation, copies both stores, verifies a SHA-256 inventory, and resumes the
API. A failed backup retains a private `.partial` directory for inspection and
restarts the API; only the final checkpoint name denotes success.

```sh
python3 scripts/installation_backup.py backup /safe/backups/lunar-2026-09-10 --project-name lunar
```

Restore into a fresh Compose project/database and an empty package directory.
Use the same authentication/encryption secrets and worker image as the original;
set the new absolute package path in its env file. Start **only** its database first:

```sh
docker compose --env-file app/restore.env -p lunar-restored -f app/docker-compose.yml up -d --wait db
python3 scripts/installation_backup.py restore /safe/backups/lunar-2026-09-10 --project-name lunar-restored --env-file app/restore.env
```

Restore verifies all checkpoint files before changing the target, refuses existing
package files or public database tables, and starts the API only after both stores
are restored. On a restore failure the API stays stopped; inspect the failure and
retry using another fresh database and empty directory. Never mix checkpoints.
Backups include private reports, session records and encrypted model credentials;
keep their parent directory private and retain the encryption key separately.
Add `--compose-file app/docker-compose.cloud.yml` for the cloud installation.

 Imports/exports use
private workspaces with PostgreSQL session leases. Leases use the same database
as the installation and do not depend on shared-filesystem lock support. Startup cleans abandoned workspaces and reconciles
staging publication, while preserving complete ready versions. Queued/running
jobs abandoned by a stopped API become failed with partial observed provenance.
No imported historical run is resumed automatically.

## Local development and verification

The Docker app defaults to `ENVIRONMENT=production`. To enable frontend and
backend hot reload, set `ENVIRONMENT=development` in `app/.env` and
rebuild/recreate both services:

```sh
docker compose --env-file app/.env -f app/docker-compose.yml up -d --build --no-deps backend frontend
```

Open the same URL (default `http://localhost:8080`). Vite picks up changes to
`app/frontend/src`, `public`, `index.html`, and `vite.config.js` from the host and
proxies API requests to the backend container. Uvicorn reloads after changes to
`app/backend`, including its `lunar_planner` module. Rebuild after changing dependencies. Set
`ENVIRONMENT=production` and run the same command to return to the built app.

```sh
uv sync --locked --group mcp-backend
npm --prefix app/frontend ci
uv run --group mcp-backend playwright install chromium
uv run --group mcp-backend pytest
npm --prefix app/frontend test
npm --prefix app/frontend run build
uv run --group mcp-backend pytest --run-expensive tests/planner tests/mcp_backend
uv run --group mcp-backend python planner/testing/verify_module.py
uv run --group mcp-backend pytest app/frontend/tests
```

For local API development, set `DATABASE_URL`, `LUNAR_PACKAGE_STORAGE_ROOT` and
`LUNAR_WORKER_IMAGE`, run migrations from `app/backend`, then start
`uvicorn server:app --host 127.0.0.1 --port 8000` with that directory on
`PYTHONPATH`. `npm --prefix app/frontend run dev` proxies to port 8000; override
`VITE_API_PROXY_TARGET` only for a different local API endpoint.

L2 requires `LUNAR_TEST_DATABASE_URL` pointing to a dedicated test database. E0/E1
require `LUNAR_E2E_DATABASE_URL` ending in `_e2e_test`; fixtures reset its public
schema. Never use a normal application database. E0 also requires a built
`LUNAR_WORKER_IMAGE`, an actual authoring ZIP in `LUNAR_E2E_BIOAGENTS_ZIP`, and an
actual report-inclusive source export in `LUNAR_E2E_BIOAGENTS_REPORT_ZIP`.

```sh
uv run --group mcp-backend pytest app/backend/tests  # with LUNAR_TEST_DATABASE_URL
uv run --group mcp-backend pytest --run-e2e tests/e2e
uv run --group mcp-backend pytest --run-e2e --run-prism-llm-e2e tests/e2e/test_prism_llm_workflows.py
```

E1 requires `LUNAR_E2E_MODEL_PROVIDER`, `LUNAR_E2E_MODEL_ID`, and
`LUNAR_E2E_MODEL_API_KEY`; optional settings are `LUNAR_E2E_MODEL_API_BASE`,
`LUNAR_E2E_MODEL_API_VERSION`, and JSON `LUNAR_E2E_MODEL_CONFIG`. Configure secrets
in the invoking environment or CI secret store. Missing prerequisites fail the
required gate; deterministic E0 provider fixtures are not genuine-provider proof.
For Azure, `LUNAR_E2E_MODEL_API_BASE` is the resource base URL used by the
chat-completions adapter, not a complete `/openai/v1/responses` request URL.
Use the E2E key and API version belonging to that same resource.

BioAgents ZIPs are produced by its retained `scripts/repository/export_domain_package.py`
CLI, with explicit catalog/data roots and, for reports, a read-only PostgreSQL
source connection, one source owner and an artifact root. Current exports bind
execution in PRISM source using `# lunar-runtime:` annotations and contain no
`runtime.workflows` registry. The complete authoring tree is preserved under
`data-sources/bioagents-source`; executable PRISM project copies are linked under
`repository/runtime/prism_flows`. Consumers read the source and dataset roots from
the `bioagents-runtime` resource metadata. Historical ERFL files remain original
source assets, and the original native report/verification hooks remain bound.
Transfer the ZIP only;
Lunar never accesses that checkout, source database, or source artifact directory.

## MCP project compatibility

Open **Packages → Add MCP connection**, select the project adapter and transport,
and provide the server configuration. Discovery reads and converts skills and
workflows without invoking them. **Skills** and **Workflows** group both ZIP
imports and connections by source. Use a runnable connected workflow's **Runs**
tab to enter its source-defined inputs and inspect outputs, receipts and runtime
evidence. Optional inputs can be omitted; nullable inputs can explicitly use null.
Saved run links remain readable after the connection is deleted. **Cancel run**
stops Lunar waiting; the MCP server controls cancellation of its native operation.

In **Chat → Packages**, check the sources available to that conversation and
choose **Save packages**. These choices survive reopening and workspace changes.
Tools remain a separate constraint; a checked source cannot enable a disabled
tool. Unchecked or unavailable sources cannot be invoked by model-supplied IDs.

The local browser/PRISM/MCP acceptance scenarios require the disposable E2E
database and installed browser, but no provider credentials or worker image:

```sh
uv run --group mcp-backend pytest --run-e2e tests/e2e/test_mcp_packages.py
```

They launch genuine stdio and Streamable HTTP fixture servers and use a local
deterministic HTTP model for chat tool selection. They do not execute scientific
workflows from the four companion projects.

Packages can connect to the supported Mathformer, BioAgents, Abducer and RULER
MCP servers. Commands and paths resolve on the backend host/container. Each source
must expose `list_agent_assets` and `read_agent_asset` alongside its native
workflow catalog; Lunar reads all bytes through MCP. Imported and connected
sources retain distinct identities, and chat availability is saved per conversation.
See [source contracts](../docs/mcp-source-contracts.md) for the current conversion
and runtime limits; an inspection graph does not grant execution authority.

The read-only real-project check is opt-in and excluded from default pytest:

```sh
uv run --group mcp-backend pytest --run-e2e tests/e2e/test_project_mcp_catalogs.py
```

The separate native adapter check executes only Mathformer's declared read-only
`repo:status` action, through its actual MCP dispatcher and Lunar PRISM. It rejects
other operations and mutation flags; no scientific workflow is run:

```sh
uv run --group mcp-backend pytest --run-e2e tests/e2e/test_project_mcp_runtime.py
```

Prepare each project's own `.venv` and supported MCP entrypoint. Supply an isolated
`LUNAR_E2E_DATABASE_URL` ending `_e2e_test` for the repository E2E gate. Set
`LUNAR_MCP_PROJECT_ROOTS` to a JSON map of project names to checkout paths when
using different roots. To override transports, commands or environment values,
set `LUNAR_MCP_PROJECT_CONNECTIONS` to a JSON map whose entries contain `config`
and optional `credentials`, using the API connection-create fields. For stdio,
credentials are environment overrides; for HTTP they are request headers. Keep
secrets in the invoking environment or CI secret store.

RULER requires its public PostgreSQL service: in a separate disposable database,
run its `ruler database upgrade` and `ruler database import-workspace --source …`
commands once with `RULER_DATABASE_URL` and `RULER_MCP_WORKSPACE` set. Pass those
same two environment values through the RULER connection's `credentials` map.
Import selects a new workspace and never overwrites existing state. Do not point
RULER at the Lunar E2E database, whose schema application fixtures may reset.
Missing project environments fail explicit runs. The check starts the actual
servers, reconciles full skills/schema/provenance inventories, compiles through
PRISM, and records converted versus unsupported counts. It rejects scientific
workflow execution and cannot establish browser acceptance or native qualification.

## Azure template validation

The fresh-install Azure template uses a Linux VM with Docker and persistent disk
storage. Azure Container Instances cannot expose the Docker API required by the
worker boundary. This is a new deployment design, not a migration of an existing
cloud state. Validation and local container evidence do not establish a cloud
deployment; no automatic Terraform apply is part of the verification pipeline.

```sh
terraform -chdir=app/infra init -backend=false
terraform -chdir=app/infra validate
```

## CI runner contract

`.gitlab-ci.yml` runs L0–L5, image/template checks, E0 and the required E1 gate.
Use a dedicated Linux **shell** runner tagged `lunar-docker-host` with Python 3.13,
uv, Node/npm, Docker/Compose, Terraform and Playwright OS libraries installed.
Its Docker daemon must see the runner's absolute checkout and temporary paths.
Configure dedicated L2/E0 test database URLs, the two exported ZIP paths as supplied
CI inputs, and genuine-provider E1 credentials in protected CI variables. ZIPs
are inputs to Lunar CI; no domain repository is checked out by its jobs. The E2E
resource group serializes schema resets. E1 is required and fails when credentials
are absent. There is no implicit deployment, registry push or Terraform apply job.

## Independent portability verification

Build the ordinary backend/frontend and worker images first, then the test-only
image from this checkout:

```sh
docker build -f scripts/verification.Dockerfile -t lunar-verification:local .
python3 scripts/verify_independent.py --output /tmp/lunar-portability-evidence
```

The runner needs `LUNAR_TEST_DATABASE_URL`, `LUNAR_E2E_DATABASE_URL`,
`LUNAR_WORKER_IMAGE`, and the two ZIP input variables described above. The database
URLs must be reachable **inside Docker**. Set `LUNAR_VERIFICATION_NETWORK` when the
databases live on a private Docker network. Use dedicated disposable databases;
the suites reset their schemas. The runner mounts only a fresh shared input/output
directory and the Docker socket. It copies the ZIPs, records their SHA-256 digests
and the verification image ID, and runs L0–L5/E0 without mounting any checkout or
passing model credentials. Per-gate logs and a result manifest remain in the output
directory. `--gate L0`, `--gate L2` or `--gate E0` can repeat an affected gate.

This offline runner does not satisfy E1. Run the separately configured genuine
provider suite for all 13 scientific workflows; its E0 provider fixtures and 73
package-runtime domain assertions remain separate evidence. Missing or skipped
required E1 cases keep the removal/cutover gate incomplete.
