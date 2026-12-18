# Changelog

## 0.2.0

**Breaking changes for 0.1.0 users.** Start with the [migration guide](MIGRATION.md) before restarting a deployment. The package now exposes up to 58 tools, with 35 reads and 23 writes. The tools visible to each client depend on its role and server settings.

### Added

- `list_application_history` returns a paginated history of stage visits. `get_job_funnel` groups a job's applications by source and stage, counts each application once per stage and sums time from completed visits. Reports stop if histories are incomplete or the cohort exceeds 100 applications. Narrow the creation window to retry.
- `get_outreach_context` verifies the candidate's current `doNotContact` flag before returning background for a draft. A blocked or unverified status stops the lookup. Only explicitly non-private notes are included.
- Discover IDs with `list_archive_reasons`, `list_locations`, `list_departments`, `list_users` and `list_hiring_team_roles`.
- Named HTTP identities support `reporter`, `recruiter` and `admin` roles. Tool discovery and execution use the same permissions. `/readyz` checks for a configured Ashby key.

### Breaking changes

- Shared HTTP tokens now grant restricted reporting access. HTTP starts read-only, requires an Ashby key and validates the host and browser origin. Bearer tokens require at least 32 printable ASCII characters without spaces.
- Every write requires a private approval database and a five-minute, single-use operator grant for the exact actor, tool and arguments. Uploads also require a dedicated staging directory and approval of the file contents. The connector makes one attempt per write.
- Tool inputs reject unknown fields, including nested fields. Supply `isPrivate` for notes, `sendNotifications` for candidate and application updates, and `startAutomaticActivities` for transfers. Remove the plan ID from `list_interview_stage_groups`.
- Schedule events need increasing timezone-aware start and end times and at least one interviewer with an email. Candidate social links require both type and URL. Custom ranges need a type and ordered bounds. Select fields need options. Check the guide for required IDs, nonblank searches and creation windows. Where supported, set `limit` to 1–100 results per page.
- JSON mode returns a filtered object as plain JSON text and MCP `structuredContent`. Update parsers and pagination handling. Request additional application feedback fields explicitly. Note listings withhold entries with private or unknown visibility.
- The connector targets the Ashby API dated `2026-01-01` and requires MCP Python SDK `>=1.30.0,<2`. Live tests require both `--live` and a separate `ASHBY_TEST_API_KEY`.

**Rollback to 0.1.0 requires isolating clients first.** Set `ASHBY_READ_ONLY=1` before restart. The older shared token can expose sensitive reads to reporters. Restore the previous access boundary, health checks and JSON parser as described in the [rollback steps](MIGRATION.md#roll-back).

### Fixed

- A continuation cursor with a missing or false `moreDataAvailable` now stops the read. Job funnels and candidate exports no longer return partial totals as complete.
- Stage and source changes use Ashby's current operations. Updated field rendering, custom-field option codes and pagination metadata help clients interpret results.
- Read retries are bounded and honor `Retry-After`. Server diagnostics omit raw upstream error bodies. HTTP requests are tied to the identity that opened the session.

### Maintenance

- Updated dependency pins, scheduled contract and dependency checks, frozen and wheel startup checks and synthetic evaluations.

[Changes since 0.1.0](https://github.com/nxrobins/ashby-mcp/compare/7e67e6e9a6989194ad17a4da88ec090e5862b175...v0.2.0) · [Pull request #16](https://github.com/nxrobins/ashby-mcp/pull/16)
