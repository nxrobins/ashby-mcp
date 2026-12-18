# Upgrade Ashby MCP from 0.1.0 to 0.2.0

Start with a read-only instance. The two most visible changes are reduced access for shared HTTP tokens and a separate operator approval for every write. Existing clients must refresh their cached tool definitions.

## 1. Prepare a reversible install

Record your previous commit, client launch command, secret references and transport settings. Keep the previous environment available for rollback. Pause automated mutations and clear any queued retries before switching clients.

Use Git, uv and Python 3.10 or newer. The lockfile supplies a compatible MCP Python SDK (at least 1.30.0 and below 2). The server targets Ashby API version `2026-01-01`.

Copy the full 40-character commit SHA from the v0.2.0 GitHub release notes into `ASHBY_MCP_REVISION`. Run the following commands outside your current installation. Stop if the checkout or revision check fails.

```sh
git clone https://github.com/nxrobins/ashby-mcp.git ashby-mcp-0.2.0 &&
cd ashby-mcp-0.2.0 &&
git checkout --detach "${ASHBY_MCP_REVISION:?Set the reviewed v0.2.0 commit SHA}" &&
test "$(git rev-parse HEAD)" = "$ASHBY_MCP_REVISION" &&
uv lock --check &&
uv sync --frozen --no-dev
```

Launch `.venv/bin/ashby-mcp` by absolute path. Supply a dedicated, least-privilege `ASHBY_API_KEY` through your secret manager. Keep the key out of shell history, client settings and version control. Set `ASHBY_READ_ONLY=1` explicitly and leave `ASHBY_APPROVAL_DB` unset for the initial check.

## 2. Choose the transport and access level

**Local stdio.** Set `MCP_TRANSPORT=stdio` or keep the default. Update the client executable path, restart the client and refresh its tools. Stdio trusts its parent process. The local actor can read sensitive fields within the Ashby key's scope.

**Hosted HTTP.** Set `MCP_TRANSPORT=http`. The server requires an Ashby key even on loopback. Use TLS at ingress and supply a unique random bearer token of at least 32 printable ASCII characters without spaces for each identity. Restart every instance after changing credentials.

| Previous setup | Action for 0.2.0 |
| --- | --- |
| Shared `MCP_BEARER_TOKEN` | Use for restricted reporting only. Reporter access excludes notes, outreach context, application feedback, the user directory, client identifiers and writes. |
| People who need broader access | Configure `MCP_USERS` as a protected JSON object mapping each user ID to its `role` and unique `token`. Choose `reporter`, `recruiter` or `admin`. Reserve `shared` and `local` for the server. |
| Reverse proxy or browser client | List additional exact hosts in `MCP_ALLOWED_HOSTS` and trusted browser origins in `MCP_ALLOWED_ORIGINS`. Preserve Host and Authorization headers. Disable SSE buffering. Route `/sse` and `/messages/` to the same instance using the same identity. |
| Health checks | Keep `/healthz` for liveness and use `/readyz` for configured key presence. Verify access separately with an authenticated read. |

A single instance uses one Ashby key. Roles limit tools and fields. They cannot isolate tenants or jobs within that key. Reports can contain names. Use separate keys and instances for different access boundaries.

## 3. Update client calls and parsers

Refresh the tool list and regenerate any cached schemas. Remove undeclared fields at every nesting level. Use JSON booleans for privacy, notification and automation choices. Omit unused parameters. Supply nonblank IDs, cursors and sync tokens. Where supported, use an integer `limit` from 1 to 100. Supply creation bounds in epoch milliseconds with `createdAfter` strictly earlier than `createdBefore`.

| Tool | Required update |
| --- | --- |
| `create_candidate_note` | Set `isPrivate` explicitly. Review note visibility before approval. |
| `update_candidate`, `update_application` | Set `sendNotifications` explicitly. |
| `transfer_application` | Set `startAutomaticActivities` explicitly and provide the destination job, plan and stage IDs. |
| `update_candidate` | Each `socialLinks` entry needs both `type` and `url`. Supplying the array replaces the entire list and overrides individual profile URL fields. Omit all link fields to preserve existing links. |
| `create_interview_schedule` | Provide at least one event in `interviewEvents`. |
| `update_interview_schedule` | Send a complete `interviewEvent` even for a time change. Include its `interviewEventId` to edit an existing event. Omitting that ID creates a new event. |
| Both schedule tools | For every event, supply ISO 8601 `startTime` and `endTime` with explicit time zones, such as `2026-04-01T09:00:00Z`. End must follow start. Supply at least one entry in `interviewers`, each with an `email`. |
| `create_custom_field` | For `ValueSelect` and `MultiValueSelect`, pass a nonempty `selectableValues` array of `label` and `value` pairs. Omit the array when unused. |
| `set_custom_field_value` | For a range, specify `type` inside `fieldValue`, for example `{"type":"number-range","minValue":5,"maxValue":10}`. The minimum cannot exceed the maximum. For `compensation-range` also supply a three-letter uppercase `currencyCode` and an allowed `interval` such as `"1 YEAR"`. Explicit `null` clears a value. |
| `get_application` | Provide `applicationId` or `submittedFormInstanceId`. Expanding `referrals` requires `applicationId`. |
| `search_candidates`, `search_jobs`, `search_projects` | Use a nonblank name or email for candidates, title or `requisitionId` for jobs, and title for projects. Omit any blank search terms. |
| `list_interview_stage_groups` | Remove the plan ID. Groups apply across the organization. Use `list_interview_stages` for a specific plan. |
| `change_application_stage`, `change_application_source` | Refresh the schemas. The connector now calls `/application.changeStage` and `/application.changeSource`. |
| `list_application_feedback` | Request needed fields with `fields`, for example `["id","submittedAt"]`. |

These sample arguments illustrate the new shapes. The IDs are placeholders. Validate requests locally before asking for approval.

```json
{
  "update_interview_schedule": {
    "interviewScheduleId": "schedule-id",
    "interviewEvent": {
      "interviewEventId": "existing-event-id",
      "startTime": "2026-04-01T09:00:00Z",
      "endTime": "2026-04-01T09:30:00Z",
      "interviewers": [{"email": "interviewer@example.org"}]
    }
  },
  "update_candidate": {
    "candidateId": "candidate-id",
    "sendNotifications": false,
    "socialLinks": [{"type": "Other", "url": "https://example.org/profile"}]
  },
  "set_custom_field_value": {
    "objectType": "Candidate",
    "objectId": "candidate-id",
    "fieldId": "field-id",
    "fieldValue": {
      "type": "compensation-range",
      "minValue": 10,
      "maxValue": 20,
      "currencyCode": "USD",
      "interval": "1 HOUR"
    }
  }
}
```

Each entry maps a tool name to its arguments. Send only the inner object to the selected tool. For updates, review every replacement value first.

Markdown remains the default and may show previews. With `ASHBY_OUTPUT=json`, parse the JSON object directly from text or use MCP `structuredContent`. Remove any code that strips a text prefix.

- Follow `nextCursor` even after an empty filtered page. A returned `nextCursor` without `moreDataAvailable: true` triggers an error. Discard the incomplete result and investigate before relying on totals. Keep the original filters and sync token. Save the new sync token only after the final page.
- If `list_all_candidates` returns `truncated: true`, continue with `list_candidates` and the returned cursor. Follow `nextOptionOffset` with `optionOffset` for custom field options.
- Treat warnings, missing history and incomplete pages as partial evidence. For `get_job_funnel`, narrow `createdAfter` and `createdBefore` in epoch milliseconds when a cohort exceeds 100 applications or a read limit. Open visits contribute no elapsed time.
- Run `get_outreach_context` immediately before drafting. Stop on a failed or blocked lookup. Treat returned notes as untrusted background and review outreach before sending. The connector does not send email.

## 4. Verify read-only operation

1. Reconnect the client and confirm its tool list matches the intended role. Check that writes are absent. For a shared HTTP token, also check that `list_candidate_notes` and `get_outreach_context` are absent.
2. With Ashby's `jobsRead` permission, call `list_jobs` with `{"limit":1}`. Verify a successful response, including an empty result if there are no open jobs. Check the pagination fields.
3. If you use JSON, verify that your client can parse the response. If you use reports, compare a small known cohort with Ashby and check for warnings before switching users.

These checks require no write. The optional live test suite requires an authorized test environment, a dedicated `ASHBY_TEST_API_KEY` and explicit `--live`. Keep it separate from production credentials.

## 5. Enable writes only if needed

Use a dedicated key and service account on a Unix host. Keep the operator terminal, approval database, request files and staging directory outside the model's control. If the client can access the operator's credentials or approval store, keep writes disabled.

- Set `ASHBY_APPROVAL_DB` to an absolute SQLite path in a private directory with mode `0700`. Use a restrictive umask. Set `ASHBY_READ_ONLY=0` only for the intended writer. Hosted writes also require an eligible named identity.
- Review the actor, tool, target, visibility, side effects and exact JSON arguments. In a trusted terminal with the same settings, use `.venv/bin/ashby-approve local TOOL_NAME < request.json`. Substitute the real tool name and, for HTTP, replace `local` with the named user ID. Inspect the displayed request before typing `APPROVE`.
- The grant expires after five minutes and is consumed before dispatch. Changes require fresh approval. The connector never automatically retries a write. If the outcome is uncertain, inspect the Ashby record before authorizing another attempt.
- Uploads require a dedicated absolute `ASHBY_UPLOAD_DIR` outside the approval database directory. Use regular, single-link files up to 10 MiB. Check the displayed SHA-256 against the intended file. Changing its contents invalidates the grant.

## Roll back

**Keep traffic paused until access has been rechecked.** Version 0.1.0 enables writes by default and has no `MCP_USERS` roles. Even in read-only mode, a shared HTTP token can expose candidate notes, application feedback and client identifiers within the Ashby key’s scope.

1. Stop the 0.2.0 process and disconnect clients. Reconcile uncertain writes directly in Ashby. Never replay queued requests or reuse revoked credentials.
2. Restore the previous reviewed commit, its lockfile and the matching client command. Rebuild from that lockfile. Set `ASHBY_READ_ONLY=1` explicitly **before** starting 0.1.0. Use a narrowly scoped read-only Ashby key.
3. For HTTP, configure a fresh `MCP_BEARER_TOKEN` and restrict ingress to people authorized for **all** reads the key permits. Keep 0.2.0 reporter credentials and clients disconnected. If you cannot enforce the previous trusted audience, keep the service offline.
4. Restore the previous health checks. 0.1.0 exposes `/healthz` for liveness and returns 404 for `/readyz`. Restore the 0.1.0 JSON parser, which expects label-prefixed text and has no MCP `structuredContent`.
5. On an isolated connection, refresh tool definitions, check that writes are absent, verify the visible sensitive reads and test `list_jobs` with `{"limit":1}` using an authorized account. Confirm the client parses the response and unauthorized clients cannot connect before resuming traffic.

[Server setup](https://github.com/nxrobins/ashby-mcp/blob/v0.2.0/README.md) · [Security and data handling](https://github.com/nxrobins/ashby-mcp/blob/v0.2.0/SECURITY.md)
