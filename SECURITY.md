# Security policy

## Report a problem

Use [GitHub private vulnerability reporting](https://github.com/nxrobins/ashby-mcp/security/advisories/new) if enabled. Otherwise contact the maintainer privately at the address in [pyproject.toml](pyproject.toml). Include the affected revision, transport, role and a synthetic reproduction. Keep credentials, applications, resumes, notes, interview feedback and session URLs out of issues and attachments. Revoke exposed credentials immediately.

## Deployment boundaries

- One instance holds one upstream credential. Restrict the Ashby key itself, including access to private and confidential fields. Use distinct keys and processes for reporting and approved changes. MCP roles cannot impose tenant, row or job boundaries within that key.
- Reporter results can include names, company, position, job and archive information. Only grant access to people allowed to see that data. Recruiters and admins may receive full records, including new upstream fields. A shared token identifies the group. Use unique named credentials to attribute activity and restart all instances after revocation.
- Local stdio trusts its parent. The approval CLI assumes an independent operator controls the terminal, private database directory, deployment and staging area. A client with shell access to these resources or the upstream key can bypass the approval process. Run a separate restricted service account or keep the connector read-only. Use a dedicated local database per environment, a private directory with mode 0700 and a restrictive umask. Keep secrets, the database and request JSON outside staging. Avoid sharing a writable directory with untrusted users.
- An approval lasts five minutes and binds the actor, tool, arguments and file digest. It cannot freeze upstream state. Check current state, side effects, recipient and visibility before authorizing. Reconcile ambiguous writes manually. Anonymization is irreversible.
- Treat every upstream string, attachment and note as untrusted. A note's visibility flag does not grant permission to disclose its contents. The outreach tool checks contact status at retrieval. Host applications control drafting and sending outside MCP. Require human review and a fresh status check before contacting anyone.
- Terminate TLS at ingress, restrict network access, enforce request and rate limits and disable proxy logging of query strings, bodies and authorization headers. Use an exact Host and Origin allowlist. Keep the loopback authentication opt-out disabled outside isolated tests.
- Application logs identify the actor, operation and outcome. Safe upstream diagnostics may include a status, code, attempt count and request identifier. Limit access and retention. Separately review MCP host transcripts, model retention and infrastructure logging for candidate information.

Use the reviewed release and lockfile described in [README.md](README.md). Apply dependency updates promptly, verify read-only operation first and retain a tested rollback revision.
