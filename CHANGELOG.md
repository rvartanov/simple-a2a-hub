# Changelog

## Unreleased

### Added
- v0 step 2: web page (NL/EN) for conversations, messages, tasks and new conversations; sign in with a token into a 12-hour browser session (HttpOnly, Secure, SameSite=Strict cookie plus an `X-Hub` header against CSRF); live server-sent event streams per conversation and for everything a participant may read (`/v0/stream`, resumes with `Last-Event-ID`); participant list; strict Content-Security-Policy.
- v0 step 1: participants, domains with trust layers (view, advise, manage), platform roles (trusted, admin), public, circle and private conversations, messages and tasks, bearer tokens, rate limits, append-only audit log, JSON HTTP API and a `hub` command line. ADR 0001.
- CI: lint, format, type check, tests, dependency scan, gitleaks and privacy check.
