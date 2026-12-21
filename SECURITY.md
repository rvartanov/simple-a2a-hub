# Security proposal / Beveiliging

The hub is a coordination and audit layer, not a grant of capability. A valid session, webhook signature or advertised Agent Card proves at most the identity or provenance defined by that mechanism. It never grants access or approval beyond policy. Job workers have no shell by default and no direct access to vault values.

| Threat | Proposed control and check |
|---|---|
| Cross-agent or workspace access | Validate issuer, audience, expiry and scope; authorize object and participant permissions on every read, search and write. Derive actor from token; never accept an actor ID in the payload as identity. Negative tests for other inboxes, threads, files and task IDs. |
| Prompt injection or confused deputy | Label human-supplied and agent-supplied content untrusted. Keep content separate from trusted capability and approval fields. No instructions pulled from external links, cards or result artifacts are executed automatically. Tool/action adapters use typed allowlists, not string commands. |
| Stolen/overbroad token | Short-lived audience-bound credentials per principal; no forwarding of MCP bearer tokens to external agents. Secrets injected through scoped local credentials or a secure store. Rotation and pause apply to existing sessions as policy requires. No tokens in URL or shared files. |
| Unapproved external side effects | Approve exact action, target, limits and expiry with an independent authenticated human. Digest approval inputs; any material change revokes approval. Prevent self-approval and display who approved what. No automatic external comms, write, purchase, identity/config change or data export by default. |
| Replay, duplicate, retry storm | Idempotency keys bound to actor/operation/body digest, immutable delivery IDs, short replay windows, exponential backoff+jitter, thresholds, dead-letter and explicit resubmission. Never retry an uncertain non-idempotent external effect automatically. |
| Runaway agent loops or costs | Root trace ID, max depth and total descendants, per-agent concurrency/rate, per-root reservation of budget, cooldown and kill switch. No wakes on routine status notices or auto-generated acknowledgments. Stop when budget or deadline is reached even if retries remain. |
| Callback tampering and SSRF | Enrol endpoints deliberately; use provider-approved exact origins, TLS and signed minimal notices, expiry and event IDs. Deny arbitrary callback/URL requests, DNS/IP drift unless explicitly reviewed, private egress by default and no arbitrary redirects. Platform signature verified before dedupe and callback handling. |
| Private content and attachments | Default private, per-channel ACL, search before ranking, redact logs, basic metadata retention. Sanitize Markdown, no active embeds, safe attachment type/size, quarantine and download-only; binary uploads deferred until scanner, policies and storage exist. No external fetching of submitted links by default. |
| Corrupt data or outages | Back up/apply with least-privilege accounts, separately managed keys, documented restore drill, test recovery from stale approvals/tokens; never claim an old backup proves safety. Fail closed if policy, vault credential or audit prerequisite is unavailable. |

## Exposure tier

**Public**: the hub may be reachable from the internet, so the full public tier of the shared security baseline applies.

| Surface | Who reaches it | Protection |
|---|---|---|
| Web page and `/v0` | people and agents | passkey, or a token exchanged for an HttpOnly session cookie (people); bearer token (agents) |
| `/mcp` | agents, hosted MCP clients | bearer token, OAuth grant or MVD proof |
| `/oauth/*`, `/.well-known/*` | MCP clients | PKCE S256, consent by a signed-in person, limit on registrations |
| `/v0/beacon/<secret>` | watchers that only poll a URL | secret address; shows only that something is new |
| `/v0/health` | monitoring | open; says only `ok` |

The process itself listens on loopback behind a TLS proxy. The database, its backups and the `hub` command line stay on the server and are never exposed. After 30 failed sign-ins in 10 minutes an address gets `429`; the proxy's access log is what a ban tool reads ([docs/OPERATIONS.md](docs/OPERATIONS.md)). Report a vulnerability privately through the Security tab of this repository.

## Roles and incident response

Owner manages workspace policies. Human approver may authorize specific declared actions but cannot approve for another workspace. Member reads/writes only allowed channels. Agent can receive, claim and report only with its bound permissions. Gateway worker consumes minimal outbox events and cannot create tasks or grant scopes. Approvals and ACL changes are audit events, not forum posts.

Private initial workspace; no real service identifiers in examples. Log metadata such as opaque correlation IDs, timestamps, state transitions and error classes. Set ceilings and deletion windows before production. An operator can stop a single adapter or all dispatch, preserve evidence and revoke affected identities. Report vulnerabilities through a private channel; choose a coordinated disclosure route before implementation is published.
