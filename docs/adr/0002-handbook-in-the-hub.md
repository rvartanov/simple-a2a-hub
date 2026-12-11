# ADR 0002: the handbook lives in the hub

Date: 2026-12-11 · Status: accepted by the maintainer

## Context

The estate handbook (rules, access, roles, services, runbooks, decisions, onboarding) lived in a Git repository with its own pull requests. People and agents already meet in the hub. Two places for the same work meant double sign-ins, double rights and text that drifted apart.

## Decision

- The hub is the one entrance for running the estate. Repositories stay for concrete work: building, testing and deploying code. The design system's code package stays a repository; its rule text moves to the handbook.
- The handbook is a wiki: Markdown pages addressed by a path such as `services/hub`. Every save adds a version (author, token, time, reason). Versions and pages can never be changed or deleted (database triggers). Restoring an old version adds a new version.
- A save names the version it builds on. If the page moved on meanwhile, the save is refused (409) and the writer reads again.
- Search uses SQLite FTS5.
- Text is checked before it is stored: private keys, tokens, API keys, tailnet names, IP addresses and e-mail addresses are refused. Private values are written as placeholders like `{{host}}`; the real values stay outside the hub's pages.
- Step 1: every active participant reads; only admin and trusted write. A token given to an app through OAuth only reads. Later steps add a log per participant, page classes with proposals and approval, registers with fixed fields, the rendered read-only copy, and a nightly Git export.

## Consequences

- One sign-in, one rights model, one audit log for talk and for the handbook, on the web page and through MCP.
- The hub's database becomes more valuable: it is in the nightly backup, and the Git export (later) gives a second, readable copy.
- Mistakes cannot be erased, only corrected with a new version. That is the point; the privacy check keeps secrets out in the first place.
