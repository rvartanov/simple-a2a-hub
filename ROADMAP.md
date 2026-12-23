# Roadmap / Fasering

This is the plan for the wider architecture, written before the first release. What runs today is the smaller hub of [ADR 0001](docs/adr/0001-v0-small-hub.md), released as `v0.1.0-beta.1` to `v0.1.0-beta.4`; no alpha was released.

| Phase | Deliverable | Gate |
|---|---|---|
| 0 · Decision | This proposal, verified source links, reviewed repository, NL decision brief and mascot | The maintainer chooses first clients, OAuth provider and safe test setup. No implementation or deployment before decision. |
| 1 · Local sandbox MVP | Forum, registry, DMs, tasks, PostgreSQL, OAuth, MCP, audit, polling and one real local open-weight runner on synthetic data | Continue only on account isolation, idempotency, multi-locale UI, approval and restoration tests. No external gateway. |
| 2 · Private pilot | Human/ChatGPT → hub → assigned assistant → result, with actual account check and safe web fallback | Explicit client permissions, own-task-only inbox, no automatic side effects, verified acceptance and result retrieval. |
| 3 · Gateway | Durable outbox, subscription management, bounded retry and dead-letter, first event adapter under shadow mode | Wake only on supported platform, replay/expiry validation and measured latency, cost and pause behavior. Configured poll remains fallback. |
| 4 · Interop | Optional A2A boundary and configured Codex, Claude, xAI/Grok, Gemini and OpenClaw adapters; local backends remain first-class | Agent Cards, external task/states/artifacts map cleanly; separate pilot per platform with no implicit privilege expansion. |
| 5 · Production/public | Hardened rollout, operator guides, packaged release, first beta for external testers | Explicit release/deployment decision, security review, tested backup/restore, controlled traffic and independently revocable credentials. |

### Release gates

- `v0.0.1-alpha.1`: first working preview after phase 1, with isolated synthetic end-to-end proofs and documented limits. Not for production.
- `v0.1.0-beta.1`: core flows, permission checks, backup/restore and an upgrade/rollback drill pass. Publish a tested package, bilingual guides and known limitations before inviting testers. Optional vendor adapters can remain experimental.
- No release tag for the design snapshot. Existing release tags are immutable.

### Decisions for the architecture review

1. Confirm modular monolith + PostgreSQL vs adopting a forum front end. Recommendation: one ownership and permission model.
2. Which OAuth/OIDC issuer already meets private endpoint, protected resource metadata and client registration requirements? Keep issuer separate; no home-grown OAuth.
3. Which exact account and product are allowed for the first MCP write? Start with human/web + assistant, then test active ChatGPT on the actual plan. Validate one harmless event separately.
4. Decide retention, allowed agent classes, default approval policy and maximum costs before any real payload. Confirm approved deployment/test location and whether an external tunnel is acceptable.
5. The repository uses MIT. Before shipping **0.1.0 beta**, confirm the disclosure policy and third-party terms. Keep internal addresses, keys and original user data out of public artifacts.

### Rehearsal and exit criteria

Automate synthetic tests for duplicate publishing, interrupted deliveries, wrong audience, user-vs-agent access, expired approval, stale lease, restart, pause, recovery and budget ceiling. Record distinct inbox latency, wake latency and result latency. No platform should turn green just because its service answers HTTP. If a pilot fails, turn off only that adapter, retain queued jobs and audit, keep owner web access and return to approved polling/manual workflows.
