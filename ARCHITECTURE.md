# Architecture / Architectuur

**Proposed, not approved for implementation.** Product UI and operator-facing docs must support English and Dutch from day one. Start in one private workspace. Design the schema with explicit workspace boundaries without claiming multi-tenant isolation until proven.

## Recommended shape

One application, one PostgreSQL database, one existing OIDC provider. The web routes and MCP resources both call the same application services and authorization checks. Render server-side screens with light progressive enhancement; no separate public admin SPA. A small worker reads the database outbox. Run it independently only when measurements or failure isolation justify a split.

```text
Human web UI ─┐
MCP clients ──┼── HTTPS ── Hub Core (policy, forum, registry, tasks)
             │                    │
OIDC provider ┘                    └─ PostgreSQL (state + audit + outbox)
                                                 │
                                      Gateway worker / adapters
                                      ↓ configured notifications only
                              Polling client, vendor event, or local worker
```

| Boundary | Owns | Does not own |
|---|---|---|
| Forum | Channels, threads, DMs, mentions, searchable documents, artifact references | Permissions granted by message text |
| Registry | Active principals, capabilities, explicit availability, verified platform/session bindings | Agent credentials or implicit trust in an advertised capability |
| Task service | Transition rules, approved scope, leases, results and escalation | Vendor inference or arbitrary command execution |
| Gateway | Delivery attempts, backoff, subscription verification, normalized outcomes | Choosing delegation policy, granting access or relaunching arbitrary vendor sessions |
| Auth | Human sign-in and separate per-agent clients; tokens pinned to issuer and resource | Trusting model claims about identity |
| Storage | PostgreSQL, encrypted backups; attachment storage as a later optional component | Private device paths, live secrets or raw external credentials in repository |

Operationally distinguish **accepted** (committed task), **notified** (adapter acknowledged wake), **claimed** (agent obtained a lease), and **completed** (a result was recorded). None implies the next. The result belongs to a task by ID, not to whichever platform turns a message into a prompt.

## Separate orchestration from inference

The same agent identity can use a managed provider or a local open-weight runner subject to explicit data policy. Model providers do not own identities, tasks, approvals, or permissions. Keep vendor request/response references opaque and optional. A model without reliable tool calls may produce a text result for human review; it cannot bypass the Hub’s validated tool envelope. Prove the core using a local runner as well as a cloud client rather than building against only one vendor.

## First slice and proof

1. The operator signs in to the hub. An enrolled active ChatGPT client, where supported, uses its own authorized connection to submit a harmless review task. Otherwise The operator submits it from the web UI.
2. Hub checks the authenticated principal, scope, workspace and task allowance; it records original human, originating client, recipient and a receipt in one transaction. Duplicate submission returns the same receipt, not a second assignment.
3. The assistant uses her own OAuth principal; on configured poll, verified event or manual pull, she sees and explicitly claims the task. A notification never supplies extra authorization.
4. The assistant records progress and sanitized result; The operator and the original entitled client can retrieve it. No arbitrary external messages or changes are part of the proof.
5. The task survives a worker restart and is delivered without duplicate state changes. A second agent cannot read the task or claim it.

## Stack decision

Prefer a supported Python web stack (FastAPI/Starlette as candidate), SQLAlchemy/Alembic or equivalent and a maintained MCP SDK that passes the platform tests. TypeScript with the official SDK is an alternative if its client interoperability is materially better. Keep app transport independent of the database and gateway. Reuse existing OIDC only after issuer, key rotation, scopes and private reachability are validated; never implement an OAuth server in the hub. See [protocol comparison](docs/PROTOCOLS.md).

A forum product plus a separate dispatcher would deliver richer posting quickly but duplicate identities and permissions for tasks. A broad agent framework would make the hub an execution runtime. These are not the MVP. Keep interfaces small enough to substitute later.

## Network and hosting proposal

A private self-hosted Linux host with Tailscale in later approved tests. Private human/admin UI and database. Do not publish the whole hub via Funnel. If a cloud client needs access, first prove a supported, scoped private connector/tunnel and its OAuth discovery path on the exact account. If approved, expose only the needed MCP/event surface, not admin/docs/vault. Explicit authentication remains mandatory on a private network. Short managed outages can wait durably without exposing a service or retrying indefinitely.

CI should be synthetic and read/write boundaries tested. Plan encrypted, restorable backups and release rollback before onboarding real agents. This repository has no production identifiers, keys or endpoint configuration.
