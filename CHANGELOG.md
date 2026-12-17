# Changelog

## 0.2.0 (unreleased)

### Migration from 0.1.0

- Rebuild from the reviewed lockfile. MCP Python SDK 1.30.0 or newer within 1.x is required for SSE session ownership and transport limits. Upgrade any environment pinning an older SDK. The connector selects Ashby API version `2026-01-01`.
- Replace old shared credentials with random tokens of at least 32 characters. A shared HTTP token grants reporting access only. HTTP starts read-only and requires an Ashby key even for local use. Check Host and Origin settings, configure named identities for broader permissions and point readiness checks to `/readyz`.
- All writes require a private approval store and a single-use operator grant. HTTP also requires `ASHBY_READ_ONLY=0` for writes. Both transports require an explicit staging directory for uploads. Follow the [deployment guide](README.md) before enabling changes.
- Refresh cached MCP tool definitions. Unknown fields are rejected recursively. Specify `isPrivate` when creating notes, `sendNotifications` on candidate/application updates and `startAutomaticActivities` on transfer. Use `list_interview_stage_groups` without a plan ID. Stage and source changes use the current Ashby endpoints.
- JSON text contains a filtered JSON object without a prefix and also appears in MCP structured content. Follow cursors, warnings and option offsets. Only explicitly non-private notes are listed. Request additional feedback fields explicitly.
- Live tests require `--live` and the dedicated `ASHBY_TEST_API_KEY` environment variable.

### Additional changes

- Single-attempt writes, bounded read retries, sanitized diagnostics, strict envelopes and connection cleanup.
- Application stage history, job funnel reports, contact checks, five ID discovery tools and corrected field rendering.
- Updated dependency pins, scheduled contract and dependency checks, frozen and wheel smoke tests and a stricter synthetic evaluation suite.
