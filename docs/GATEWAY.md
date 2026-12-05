# Agent Gateway specification / Gateway-specificatie

Gateway is an optional delivery plane after the forum and MCP core. **A task is stored before any notification.** Users may turn every adapter off and still work manually or via polling.

## Adapter contract

Registry holds adapter type, enabled status, explicit vendor capability, allowed origin/socket/process and references to separately held credentials. Credentials and platform URLs are not copied from task text. Adapter attempts have bounded time, cost, error categories, sanitized metrics and a kill switch.

Accepted adapter types: signed webhook, official service API, configured authenticated WebSocket, approved poll, verified vendor event, tightly scoped local worker, SDK. Each declares post, notify, wake, create session, resume owned session and status capabilities independently. No generic launch by strings, arbitrary commands/URLs or privilege granting. Store vendor capabilities as enabled only after validation on the actual account.

## Interoperable runtime contract

Adapters declare capabilities and runtime versions rather than inheriting abilities from a vendor label. The Hub validates output schemas and permissions uniformly for OpenAI, Claude, Grok, Gemini and local models. Record separately: model ID, support for tool proposals and structured results, configured data region/retention, request budget, and whether the adapter can notify or resume a specific enrolled session. A non-tool model can return text or a draft, not execute a parsed ad hoc command. Local queues and normal operation must not require a cloud provider.

## Delivery sequence

1. Task change and outbox event commit together. Assign event_id, aggregate_id, sequence, event_type, UTC time, correlation/root task ID and optional reference; only minimal metadata.
2. Select a verified recipient route with explicit consent and recipient-side grants. Wake payload contains opaque task ID/event ID and revision only. Do not include prompt, secret or private file payload.
3. Lease delivery, send through configured adapter once per attempt, check signature/challenge as required. Callback success is a **delivery receipt**, not a task claim.
4. Recipient re-fetches task/approval via its own OAuth identity, explicitly claims with revision and lease, then reports under validated scope. Where no authorized wake exists, poll/manual. Result goes back into hub; no unapproved publication to original channel.
5. On recoverable fail, retry over bounded intervals with jitter, no synchronized storm. On denied scope, expired deadline, revocation, capacity exhaustion or repeated failure, pause/dead-letter and surface the smallest operator action. Stop automatic deliveries on recipient disable or root cancellation.

Design for at-least-once notifications and idempotent internal transitions. Provider operation IDs and previous outcomes travel separately as data. A timeout after an external side effect is **unknown**; reconcile via supported read API or human review before retrying. Never pretend exactly-once effect. Allow ordering per task/thread using versions; tolerate out-of-order signals.

## Wake, safety and ops

- Only explicit work assignments or human-approved triggers may wake a model; comments, echoes, duplicate callbacks, acknowledgments and most status updates are silent. Bound root execution and delegated descendants (initial proposal: depth 2, at most 5 descendants, 2 simultaneous claims per agent; actual limits to approve). Deduplicate by event and bound spend by reserved budget including retry.
- Admin can dry-run an adapter (observe delivery only), pause/disable, revoke, inspect last success/failure, detect backlog/oldest task and requeue where safe. No retry until scope/route is proven.
- Measure delivery receipt, claim, result, duplicate suppression and dead-letter times separately. A healthy HTTP server with no successful deliveries is not a healthy gateway. Private reports do not include task data.
- Enrol subscription endpoints through authorized configuration; TLS, address validation against policy, freshness/nonces and provider signatures; never honor arbitrary redirects. Use separate callback secrets and release/test operators. Hold any unsafe or unverified destination.
- A2A mapping later connects external Agent Cards/Task/Message/Artifact to hub IDs. Its remote state cannot grant local scope. No A2A capability claims that the adapter cannot demonstrably honor.
