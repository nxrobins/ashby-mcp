# Ashby MCP Server

Connect an MCP client to the [Ashby recruiting API](https://developers.ashbyhq.com/) over local stdio or authenticated HTTP with server-sent events (SSE). Start with a dedicated, read-only Ashby key. **Upgrading from 0.1?** Review the [breaking changes](CHANGELOG.md) and follow the [migration guide](MIGRATION.md) before restarting a deployment.

## What's included

58 tools across candidates, jobs, applications, interviews, projects, sourcing and custom fields. The catalog has 35 reads and 23 writes. Discovery and execution both enforce the current session's permissions. Ashby checks the upstream key separately.

| Workflow | Where to start |
| --- | --- |
| Explore a pipeline | `list_jobs` defaults to open jobs. Use `list_applications` with a job ID, then `list_application_history` for all stage visits. |
| Compare sources | `get_job_funnel` counts unique applications reaching each stage by source. It sums elapsed seconds for completed visits only. |
| Review a candidate | `search_candidates` and `get_candidate` show `doNotContact`. Resume handles identify files. The server cannot read resume contents. |
| Prepare outreach | Require `get_outreach_context` immediately before drafting. Stop if it fails. It checks current status and returns up to ten recent, explicitly non-private notes. Never quote internal feedback. There is no email-sending tool. |
| Inspect interviews | `get_interview` describes the interview type. Use `list_interview_schedules` then `list_interview_events` for times and interviewer counts. Restrict `list_application_feedback` with `fields`, e.g. `["id","submittedAt"]`. |
| Find identifiers | Use `list_archive_reasons`, `list_sources`, `list_locations`, `list_departments`, `list_users`, `list_hiring_team_roles` and `list_interview_stages`. Stage groups are organization-wide. |
| Set a custom field | Find the field with `list_custom_fields`. Inspect `get_custom_field` for stored codes and archived options, following `nextOptionOffset` with `optionOffset`. Submit the stored value. |

## Install for a local client

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and Git. Use a reviewed commit and the committed lockfile. Set `ASHBY_MCP_REVISION` to that full commit SHA before running these commands.

```bash
git clone https://github.com/nxrobins/ashby-mcp.git
cd ashby-mcp
git checkout --detach "${ASHBY_MCP_REVISION:?Set a reviewed commit SHA}"
uv sync --frozen --no-dev
```

For Claude Code, register the absolute executable path in the project that needs Ashby. Inject secrets only into the MCP child process. This example uses the [1Password CLI](https://developer.1password.com/docs/cli/secrets-environment-variables/) with a protected file containing `ASHBY_API_KEY=op://vault/item/field` and `ASHBY_READ_ONLY=1`. Replace the secret reference and paths with yours.

```bash
claude mcp add --scope local ashby -- op run --env-file="$HOME/.config/ashby/refs.env" -- /absolute/path/ashby-mcp/.venv/bin/ashby-mcp
```

Other clients can launch the same executable using stdio. Keep literal keys out of command lines, client configuration and version control. For local development only, the checkout can load a private `.env` based on [the template](.env.example). Set `PYTHON_DOTENV_DISABLED=1` to disable this. Restart the client, inspect its tools, then call `list_jobs` with `{"limit":1}` using a key with `jobsRead`.

## Choose scopes and identities

Issue a separate Ashby credential and run a separate instance for each trust boundary. Give each key only the [Ashby permissions](https://developers.ashbyhq.com/docs/authentication) needed for its workflows.

| Workflow | Example read scopes | Additional scopes for writes |
| --- | --- | --- |
| Jobs | `jobsRead` | `jobsWrite` |
| Candidates, applications, stage history, feedback | `candidatesRead` | `candidatesWrite` |
| Interview plans, schedules and events | `interviewsRead` | `interviewsWrite` for scheduling |
| Sources, archive reasons and custom field definitions | `hiringProcessMetadataRead` | `hiringProcessMetadataWrite` to create a definition, `candidatesWrite` to set a value |
| Locations, departments, users and hiring team roles | `organizationRead` | None for discovery |
| Project lists | `projectsRead` or `candidatesRead` | Check the specific operation before attaching candidates |

**One server uses one Ashby key.** MCP roles limit the tools and returned fields. They do not enforce per-job authorization. Even restricted reports can contain names. See [security and data handling](SECURITY.md).

| Identity | Capabilities |
| --- | --- |
| `reporter` or shared HTTP token | 30 reads with restricted fields. No note listing, outreach context, application feedback, user list, client identifiers or writes. |
| `recruiter` | Recruiting reads and eligible writes. No client IP/user-agent records, anonymization or custom field creation. |
| `admin` or local stdio actor `local` | Full catalog subject to read-only settings, approval and file policy. |

## Host a reporting service

Use [render.yaml](render.yaml) or set `MCP_TRANSPORT=http` and start `uv run --no-sync ashby-mcp` after the frozen install. The blueprint uses Render's uv and [.python-version](.python-version). It enables read-only mode. Configure `ASHBY_API_KEY` and a random `MCP_BEARER_TOKEN` as secrets. HTTP startup requires a nonblank Ashby key. Use at least 32 printable ASCII characters without spaces for each bearer token. Generate independent random values, for example with `openssl rand -hex 32`.

- For per-user access, supply `MCP_USERS` as a secret JSON object keyed by an operator-assigned ID. Each entry has `role` and `token`. For example, `{"alex":{"role":"reporter","token":"<replace with unique random token>"}}` illustrates the shape. Remove the shared token when individual attribution matters. Restart all instances to revoke or rotate a token.
- `MCP_HOST` defaults to `127.0.0.1`. Port precedence is `MCP_PORT`, `PORT`, then `8000`. Use TLS at the public ingress. Preserve the Host and Authorization headers, disable SSE buffering and route both halves of each session to the same instance.
- Loopback and `RENDER_EXTERNAL_HOSTNAME` are allowed hosts. List other exact hostnames, with port where applicable, in `MCP_ALLOWED_HOSTS` separated by commas. Clients without Origin are supported. List any trusted browser origins explicitly in `MCP_ALLOWED_ORIGINS`. Authentication covers both `/sse` and `/messages/`. The service limits concurrent connections to 64. The optional `MCP_ALLOW_INSECURE=1` escape is for isolated loopback tests only.
- `/healthz` checks process liveness. `/readyz` checks configured key presence. Neither contacts Ashby. During rollout, connect with a real reporting token, make a least-privilege read such as `list_jobs` with limit 1, verify the expected result, and confirm that sensitive tools are absent. A 401 suggests a token issue. An upstream 403 usually indicates a missing Ashby scope.

For [Claude custom connectors](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp), an organization owner or authorized administrator adds the remote connector at `https://<your-host>/sse` and manages access. Choose API key authentication sent as `Authorization: Bearer <token>`. Use an MCP token here. Keep the Ashby key on the server. Members connect through their connector settings. If the client only supports a single shared credential, use a reporter token. Local Cowork sessions can use a local MCP server where supported.

## Enable a write deliberately

By default, a fresh install exposes reads only. HTTP defaults to `ASHBY_READ_ONLY=1`. Local stdio also hides writes until an approval store is configured. For writes use an isolated Unix host and dedicated key. Configure `ASHBY_READ_ONLY=0` and `ASHBY_APPROVAL_DB` as an absolute SQLite path in a private, writable directory. For HTTP also configure named users. Keep the operator terminal, database, server credentials and server filesystem inaccessible to the model and its other tools.

1. Review the proposed actor, tool, target and exact arguments in a trusted channel. Save just the arguments as a protected JSON file. A note might use `{"candidateId":"<id>","note":"Follow up next week","isPrivate":true,"sendNotifications":false}`.
2. On the trusted host with the same settings, run `.venv/bin/ashby-approve local create_candidate_note < approval-request.json`. Replace `local` with the authenticated user ID for HTTP. Check the displayed request and type `APPROVE` at the operator terminal only if correct. Securely dispose of the request file.
3. Invoke that tool once with those arguments within five minutes. The approval is consumed atomically before the request. Edits, expiry and replay require a new approval. **If the result is ambiguous, inspect the record in Ashby before another attempt.** The connector never retries a write.

For uploads, also configure `ASHBY_UPLOAD_DIR` as an absolute, dedicated staging directory outside the database directory. Both transports restrict uploads to regular, single-link files within the staging directory, up to 10 MiB. The operator must check the displayed SHA-256 against the intended file. Approval binds the file bytes too. Remove staged files after use.

## Read complete results

- Follow `nextCursor` with the same filters and original sync token, even after an empty filtered page. Save the new sync token from the final page. Treat warnings, truncation, missing history or errors as incomplete evidence. Search results may be capped. Use paginated lists for totals.
- The text budget is 64 KiB per call. `list_all_candidates` stops at whole pages, up to 50 pages of 100. It returns the count for that batch and a continuation cursor when incomplete. Continue using `list_candidates`. Use `countOnly=true` to omit rows. If a page is too large, reduce `limit` or the requested fields.
- `get_job_funnel` accepts `jobId` and optional creation bounds `createdAfter` and `createdBefore` in epoch milliseconds. It rejects incomplete reports, more than 100 applications, more than ten pages per traversal or a run over 90 seconds. Narrow the interval if necessary. Stage re-entry counts once towards reach and every completed visit towards duration. Open visits add no duration. Missing sources are grouped as `unattributed`.
- Markdown is the default. Tables and embedded histories are previews. `ASHBY_OUTPUT=json` returns the filtered JSON envelope as text and MCP `structuredContent`. It can include sensitive fields for privileged roles.

## Compatibility and maintenance

| Component | Target |
| --- | --- |
| Python | 3.10+ with CI on 3.10 and 3.11. Render uses 3.11. |
| MCP Python SDK | 1.30.0 through 1.x. Stdio and HTTP/SSE. |
| Ashby | `Ashby-Version: 2026-01-01`, with a [local snapshot](openapi.json) of the endpoints used by this connector |
| Operator CLI and staged files | Unix controlling terminal and directory file descriptor support |

```bash
uv lock --check
uv sync --frozen --group dev
uv run --no-sync ruff check
uv run --no-sync ruff format --check
uv run --no-sync pytest
uv build
uvx --from dist/*.whl ashby-mcp </dev/null
```

The wheel smoke check resolves compatible dependency ranges. Use the frozen checkout for repeatable deployments. The default suite uses synthetic data and loopback servers. To deliberately exercise read-only live checks, export a dedicated sandbox `ASHBY_TEST_API_KEY` through your secret manager and run `uv run --no-sync pytest --live -m live`. [Model evaluations](evals/README.md) are separate and billable.

The default suite also runs [six mutation tests](tests/test_mutations.py). Each checks that a specific regression in a temporary copy of the package triggers the expected test failure. If a refactor changes a targeted expression, update its replacement pair and run `uv run --no-sync pytest tests/test_mutations.py`.

[CI](.github/workflows/ci.yml) checks the lock, installation, lint, tests and all locked dependency groups. A weekly and manual job also checks the published schema.

### Change a tool

[The catalog](src/ashby/catalog.yaml) defines each tool's route, effect, input schema, help text and Markdown fields. Each `route` lists the tool name, effect, endpoint, result label and optional multipart field, in that order. A `null` endpoint marks a report that calls other routes. In `properties`, a plain string is the description of a string parameter. Use JSON Schema for other types or constraints. Shared YAML anchors cover pagination, nested inputs and common columns.

The server loads this bundled file once. It closes input objects to unexpected fields and uses the declared effect for MCP annotations and retry policy. Only `read` allows retries. Keep the HTTP wire examples independent of the catalog and review role restrictions and output fields whenever a route changes.

[The snapshot](openapi.json) keeps every referenced endpoint and its transitive schema dependencies for offline testing. Use the [full published specification](https://developers.ashbyhq.com/openapi/ashby-api.json) to discover new endpoints. After changing a route or upgrading the API version, refresh and review the local snapshot.

```bash
curl -fsSL https://developers.ashbyhq.com/openapi/ashby-api.json -o /tmp/ashby-api.json
uv run --frozen python scripts/refresh_openapi.py /tmp/ashby-api.json
uv run --frozen pytest tests/test_spec_alignment.py
```

Before a release, update the package version and lock, review [notices](NOTICE.md), run CI and tag the reviewed commit `vX.Y.Z`. Record the full SHA alongside deployment settings. Upgrade by repeating the frozen installation at that SHA and running the reporting smoke check.

**Rolling back to 0.1.0?** Isolate clients and set `ASHBY_READ_ONLY=1` before starting the old server. Its shared HTTP token can expose sensitive reads even with writes disabled. Follow the [rollback steps](MIGRATION.md#roll-back) to restore the previous access controls, health checks and JSON parser before reconnecting clients.

Based on [Nicolas Thouzeau's mcp-ashby](https://github.com/thnico/mcp-ashby). See [LICENSE](LICENSE) and [NOTICE.md](NOTICE.md).
