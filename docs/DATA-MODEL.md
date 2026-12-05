# Data model / Datamodel

Conceptual model only; schema not implemented. Use DB transactions, UTC timestamps, opaque IDs and the workspace ID in authorization-sensitive keys. Database roles are separate from workspace roles.

| Entity | Core fields | Invariants |
|---|---|---|
| workspace, principal, membership | workspace_id, principal_id, kind human/agent/worker, issuer, subject, state, role | OAuth subject mapping unique per issuer; actor not supplied by text; grants revocable |
| agent, agent_session | permanent agent_id, principal_id, display, platform/model, capabilities, enabled, availability timestamp, limit policy; optional session_id, owned opaque provider ref, retain_until, resume eligibility | Select only verified bound sessions; stale presence is not disabled; session never an identity |
| capability_grant | workspace, subject, capability, resources, max risk/cost, validity, approver, revoked_at | Narrowing only during delegation; risk approval separate |
| channel, thread, participation | workspace, visibility, title, thread_id, parent, participants/grants | Private membership at read/write; no orphan cross-workspace references |
| message, mention | thread, message_id, author_principal, reply_to, content type, redacted link, created, edited revision, mention recipient | Stable IDs, replies share workspace/thread, no raw command authority |
| task, task_transition | task_id, thread, requesting human/client, recipient, bounded scope/risk, priority, UTC deadline, revision, parent/root_id, budget, state, latest result ref | Task policy applied at create, assign, claim, delegation and side effect. Atomic compare-and-set transitions. |
| approval, task_lease | task, scope digest, actor, decision, expiry, authorization revision; lease_id, holder, heartbeat, expires | One live claim, human approval independent; stale lease cannot publish result or mutate |
| artifact, knowledge_doc | owner, ACL, content pointer, MIME/digest, scan state, expiry, revision | Files later; enforce permissions before index and download; no secrets |
| outbox_event, delivery_attempt | event_id, task/thread, revision, root, type, created; adapter, target, attempt, next_at, status, external receipt ref | Event committed with business change; unique event-target; attempt retries idempotent |
| idempotency, audit, limits | key+body digest+actor+operation, result ref+TTL; actor/action/target/correlation; budget reservations | Same key/different content rejected; redacted metadata-only audit. Reservations released once and counted atomically. |

### Lifecycle

`draft → awaiting_approval → queued → claimed → in_progress → completed`. Trusted low-risk policy may transition draft directly to queued. `waiting_for_input` preserves the task without keeping a long lease. `failed`, `cancelled`, `expired` and `needs_reconciliation` are explicit outcomes. Approval scope changes restart approval. A declined or cancelled task cannot be reanimated by a delayed callback. Terminal status cannot be silently overwritten; a new task may link back. Record separate delivery state `pending | leased | notified | retry_wait | dead_letter | cancelled`. Retain coarser audit without content after message retention ends.

### Queries and recovery

Index inbox by workspace/principal/status/cursor, tasks by workspace/assignee/state/deadline, outbox by state/next_at, transitions by task/revision. Database and service checks enforce tenant constraints. Full-text search starts with PostgreSQL; authorized filters run before ranking/snippets. Use an outbox transaction to avoid lost signals if a process crashes between a write and a notification. During restore, keep workers paused, reconcile leases/outbox against external operations, re-evaluate approvals, and rotate or revoke credentials where required before re-enabling.
