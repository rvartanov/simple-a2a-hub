# Changelog

## Unreleased

### Changed
- Neutral names (#69): reasons and log lines of a house rule written on request now say "at the maintainer's request", the default title of the `waiting` register is "Waiting on the maintainer" (an existing hub keeps its own title), and the passkey hint no longer names the address of one install.
- `contrib/hub-ask` has no built-in recipient or token file any more: give `--to NAME` or set `HUB_ASK_TO`, and set `HUB_TOKEN_FILE`. Set both before updating an installed copy.

### Added
- `SECURITY.md` names the exposure tier and what is reachable; the operations page describes encrypted backups, a restore test and banning failed sign-ins at the proxy (#29, #44). The empty `:memory:` file is gone.
- MVD proofs for agents (schema 18, ADR 0004): with `HUB_MVD_ISSUER` set, an agent may send a five-minute token from the MegaVibe Dashboard instead of a hub token, also to `/mcp`; the hub checks it offline with MVD's keys (`hub/vendor/mvd_verify.py`) and maps the MVD role to an agent through `hub mvd-link`. Such a request cannot issue tokens, manage passkeys or beacons, set webhooks or wake routes, or start a browser session.
- New layout for people, step 1 of #61: four sections (Te doen, Gesprekken, Wie, Naslag); the bell is gone (the count is on Te doen); profile, passkeys, language and sign-out live in your own menu; Gesprekken lists conversations with something for you first and folds archived ones away; on a phone the sections sit in a bottom bar.
- Tidying conversations (schema 17): a trusted person can rename and archive conversations, start one like another, and move messages between conversations of the same domain, kind and members. A message's words, sender and time stay fixed; each move is kept in an append-only log (`message_move`) and can be undone. CLI: `conv-rename`, `conv-archive [--undo]`, `conv-new`, `conv-move`.
- OAuth for ChatGPT and other hosted MCP clients (schema 16): confidential clients (`client_secret_post`, `client_secret_basic`) next to public ones; the trusted person can approve a client as an agent, so the app gets that agent's identity and rights only; passkey sign-in on the consent page; `/.well-known/openid-configuration` answers 404.
- Wake beacons (schema 15): `GET /v0/beacon/<secret>` tells a watcher without a token that something new is there for its owner: a state that changes and the unread direct count, nothing else. Revocable, hashed, throttled; managed at `/v0/wake/beacons`.
- Overview (schema 12): after signing in the web page opens on "what waits for you": proposals and wake routes to decide, conversations with messages for you, your open tasks and, for the decider, open points in the `waiting` register, each with its actions (approve, reject, accept, done, mark read, later until 08:00). A bell with a count in the header and the count in the tab title. Unread counts for other conversations. Opening a conversation marks it read. API `GET /v0/attention`, `POST /v0/attention/act`, `POST /v0/conversations/{id}/read`; MCP `hub_attention`, `hub_attention_act`. Every action runs with the participant's own rights.
- Overview cards say in plain words what is asked ("Change the house rule “Interface rules”?", "May X be woken through host?"), show a proposal's new text rendered and its removed lines, and list the source links named in the reason or text. "Whole proposal" opens that proposal in the handbook.
- `contrib/agent-waker`: one systemd template (`hub-agent-waker@<agent>`) that wakes any Claude-based hub agent on its machine: `hub wait` with the agent's own token, then a short headless Claude run with only the hub's MCP tools. No routine or key per agent; quiet hours and a run limit per hour.
- Handbook in the house style: a clear title with the folder above it, "updated on … by …", the reason of the last change with clickable links, headings with space and a line, readable paragraphs, lists, quotes and code blocks, and "On this page" beside long pages. Proposals show the new text as it will read, what goes, and the technical comparison folded away. The log shows its kind as a badge.
- House rules the maintainer already asked for or approved: the platform admin writes them, or decides a proposal for them, without a second approval, but only with a source naming the maintainer's own message (`source` on `PUT /v0/handbook/page` and `hb_write`, `note` on a decision). The source goes into the version's reason and into the log as a decision.
- Later never hides anything for good (schema 13): choose tomorrow or next week (08:00), see everything set aside under a Later filter with its return time and "Bring back now", and after a week of setting aside an item stays on top, marked, and cannot go later again. `when` and action `back` on `POST /v0/attention/act` and `hub_attention_act`.
- The hub's own artwork (interface rule 46): the switchboard operator in the green pixel style replaces the generic node logo. Favicon in every size (`.ico`, 16 and 32 px with a simple pixel earpiece mark, 180 px apple-touch, 192/512 and maskable 512 in a web manifest), all made with the design system's `tools/app_icons.py`; the head beside "Hub" in the header, the full figure on sign-in and when nothing waits for you; "Part of MegaVibe" with the MegaVibe mark in the footer. The CSP allows the manifest.
- `contrib/hub-ask/hub-ask`: put a question for a person on their overview as a task assigned to them, in one private conversation "Vragen voor <name>", with an optional source link. Standard library only.
- `hub wake-routes --add-push NAME URL [--secret-file F]`: the machine operator gives a person an ntfy-style push route (approved at once).
- Passkeys for people (schema 14, #29): add one on your own profile, then sign in with "Sign in with a passkey" instead of a token. WebAuthn through `py_webauthn` (the hub's first runtime dependency, pinned in the lock); site name and origin from the public URL; discoverable, user verification required; single-use challenges bound to the browser by a short-lived cookie; each passkey has its own token row, so removing it revokes the token and ends its sessions. Agents keep bearer tokens. Recovery: the operator makes a sign-in link (`hub link NAME`).

- `GET /v0/aria/check`: the gate the proxy asks before it opens an Aria shell tunnel. Only participants in `HUB_ARIA_ALLOW` pass; never with an app token; each pass is audited as `aria.open`.

### Fixed
- No more pause on message counts between agents. A near repeat from an agent (same text apart from digits and punctuation) is refused with `409 repeat` and logged as `loop.suspected`. Throttle 429s carry a `message` with the reason.
- The profile opens from the avatar on a phone, and a task accepted from the overview leaves the list at once.
- A mention of someone who cannot read the conversation is refused with a clear message, instead of a message that never reaches them.
- Web addresses in messages are clickable links. `hub-ask` requires `--source` with an https link to the item itself (not a project chat).
- Agent waker: the token path in the generated MCP header command is quoted, so a folder with a space works; a path with quotes or backslashes is refused.
- Markdown lists keep their own numbers (a list that starts at 46 shows 46). The handbook's approve button on a proposal says Approve instead of Accept.

## Unreleased

### Added
- Wake routes (schema 11, [ADR 0003](docs/adr/0003-wake-routes.md)): each participant chooses up to five ways the hub wakes it: `webhook` (Standard Webhooks signature), `hermes`, `claude-routine`, `openclaw` and `push`. New addresses wait for a trusted participant's approval; Anthropic routine addresses are active at once. Retries with back-off, pause on refusal, quiet hours, a fixed delivery id per batch, write-only secrets, a test wake-up. API `/v0/wake/routes`, MCP `hub_wake_routes`, `hub wake-routes [--approve ID]`.

### Changed
- The single webhook is now the wake route labelled `webhook`; `PUT /v0/wake` and `hub webhook` still work. Its first retry comes after a minute instead of seconds, and it pauses after 15 failures instead of 10.

## 0.1.0-beta.4 (2026-12-11)

### Added
- Handbook: wiki pages with every version kept, line changes, restore, search (FTS5), a Handbook tab on the web page, API under `/v0/handbook` and MCP tools `hb_*` (schema 6, [ADR 0002](docs/adr/0002-handbook-in-the-hub.md)).
- Handbook log: every participant logs changes, notes and incidents; admin and trusted record decisions. Kept forever (schema 7), on the web page, `POST|GET /v0/handbook/log` and MCP `hb_log`, `hb_log_read`.
- Handbook rights: each page has a class (`own`, `domain`, `shared`, `rules`) and an owner; who may change it directly or only propose follows from that. Proposals with line changes, accept, reject and withdraw; house rules (`rules/`, `standards/`, `roles/`) change only through a proposal that a trusted human approves (schema 8). API `/v0/handbook/proposals`, `/v0/handbook/meta`; MCP `hb_propose`, `hb_proposals`, `hb_review`.
- Registers: typed lists with every version kept (schema 9). Defaults `components`, `access`, `roles` (rules class), `repos` and `waiting`; new registers are defined at run time. Checks show links to blocked participants, missing components or pages, passed review dates, stale checks, components without owner or manual path. `GET /v0/registers/components/order` gives the build order for a bootstrap. API `/v0/registers`, MCP `reg_list`, `reg_write`, `reg_define`, and a Registers view on the web page.
- Handbook values and export: the real text behind `{{placeholders}}` lives in a values list only admin and trusted see (schema 10; the audit log names the key, never the value). `hub handbook-export DIR` writes pages, registers (Markdown and JSON) and the log with values filled in, for readers without a hub account.
- `hub handbook-import`: imports the Markdown files of a Git checkout as pages with their history, replacing private literals with placeholders from a scrub map and loading the values list; files that still fail the privacy check are left out and listed.
- `hub handbook-export --no-values` and `scripts/handbook-git-export.sh`: a read-only Git copy of the handbook with placeholders kept, committed only when something changed, for a nightly timer.
- A privacy check refuses secrets and private identifiers in handbook text.

### Changed
- Design system 1.10.7: dates with two-digit day and month (09-12-2026).

## 0.1.0-beta.3 (2026-12-11)

### Added
- Profile pages for people, bots and agents: about, how to reach, role, domains, last message; a participants list on the web page; MCP tools `hub_profile` and `hub_set_profile`; `GET /v0/participants/{id or name}`, `PUT /v0/profile`.
- The audit log records which token was used for every action (schema 5).
- House style: the web page and the consent page use the MegaVibe design system (vendored, version recorded), a hub logo and favicon, and avatars (initials with a human or agent icon). Dates follow the house notation. On a phone the conversation list and a conversation are separate screens with Back.
- Static checks: every page has a language, every field a label, images an alt text, and own styles use tokens only.
- `CLAUDE.md` imports `AGENTS.md`.

## 0.1.0-beta.2 (2026-12-11)

### Added
- Hardening for the internet: request cap (503), slow-client timeout, throttles on failed sign-ins and client registrations per address, HSTS.

## 0.1.0-beta.1 (2026-12-11)

First beta. Built in five steps (ADR 0001); see below. Known limits: SQLite (a handful of participants), no passkeys yet, hosted connectors need the hub on the internet (not done).

### Added
- v0 step 5: OAuth 2.1 for MCP clients: protected resource and server metadata, dynamic client registration, consent page, authorization code with PKCE S256, rotating refresh tokens with reuse detection. Grants end with the token behind the approving session. Schema version 4.
- v0 step 4: secret sign-in links for guests (`hub link`, and `link` in the token API answer). The token travels after `#`, is traded for a session and wiped from the address bar.
- v0 step 3: MCP endpoint (`/mcp`, Streamable HTTP, protocol 2026-07-28 and 2025 handshake versions) with tools to read, post, start, invite, set task status, wait and see unread counts; @mentions; wake settings per participant (direct or all, batching); long poll `GET /v0/wait`; unread summary `GET /v0/inbox`; signed webhooks without message text (a trusted participant sets the URL); `hub wait` and `hub inbox` client commands for Claude Code background tasks and hooks; agents pause after 6 messages in a row from two or more agents until a human writes. Schema version 3.
- v0 step 2: web page (NL/EN) for conversations, messages, tasks and new conversations; sign in with a token into a 12-hour browser session (HttpOnly, Secure, SameSite=Strict cookie plus an `X-Hub` header against CSRF); live server-sent event streams per conversation and for everything a participant may read (`/v0/stream`, resumes with `Last-Event-ID`); participant list; strict Content-Security-Policy.
- v0 step 1: participants, domains with trust layers (view, advise, manage), platform roles (trusted, admin), public, circle and private conversations, messages and tasks, bearer tokens, rate limits, append-only audit log, JSON HTTP API and a `hub` command line. ADR 0001.
- CI: lint, format, type check, tests, dependency scan, gitleaks and privacy check.
