# ADR 0004: the hub accepts MVD proofs next to its own tokens

Date: 2026-12-19 · Status: accepted by the maintainer (through MVD ADR 0007, approved 19-12-2026, which names the hub as the first service to accept MVD proofs)

## Context

The MegaVibe Dashboard (MVD) becomes the identity provider for agents and roles (MVD ADR 0007). An agent trades its MVD credential for a token for one audience, valid five minutes, signed with Ed25519 (`at+jwt`). The token names the role (`sub`, an id for this audience only) and the entity that acts for it (`act`). Services check it offline with MVD's published keys; for risky steps they may ask MVD (introspection). The maintainer asked that MVD can identify and authenticate agents and roles, and MVD ADR 0007 names the hub as the first relying party, until the hub moves into MVD.

The hub has its own participants and bearer tokens. It must not become a second identity store for MVD roles (MVD ADR 0003 decision 13), and existing hub tokens must keep working (migration promise, MVD ADR 0007 decision 11).

## Decision

- **Off unless configured.** `HUB_MVD_ISSUER=https://<mvd>` turns MVD proofs on for `hub serve`; `HUB_MVD_AUDIENCE` names the hub at MVD (default `service:hub`). Without it nothing changes.
- **Checked offline with MVD's library.** The hub copies `mvd_verify` from MVD unchanged into `hub/vendor/` (version recorded there). It checks signature, `typ`, issuer, the hub's audience and the time claims; the key set is kept at most five minutes and every proof is refused when it cannot be fetched for longer.
- **A role maps to one agent participant, once.** A trusted participant (or the operator, `hub mvd-link <agent> --subject <id> --role <name>`) links the role's id at the hub to an agent participant. The link hangs on a token row of that agent that is never handed out (label `MVD: <role>`): revoking that token ends the link, blocking the agent ends it too, and audit entries name that token like any other. An unlinked but valid proof is refused and logged with its subject, so the operator can link it. People are not linked: they sign in with passkeys.
- **A proof cannot make what outlives it.** Like a token an app got through OAuth, a request with an MVD proof cannot issue tokens, manage passkeys or beacons, set webhooks or wake routes, use the Aria check, or start a browser session. Otherwise the participant has exactly its own rights.
- **Introspection later.** The hub does not yet ask MVD before risky steps; the steps above that would need it are refused for proofs instead. Asking MVD (with the hub's own client credential) is a later step, as is showing a verified sender (MVD ADR 0007 decisions 4 and 8).
- **Old tokens stay.** Switching off a participant's own hub tokens happens only on the maintainer's go, per agent (MVD ADR 0007 decision 11).

## Consequences

- Ending an assignment in MVD stops an agent's access to the hub within five minutes, without a step in the hub.
- The hub depends on MVD's key set for proofs only; its own tokens work when MVD is down.
- `cryptography` becomes a direct dependency (it already came with `webauthn`).
- Rollback: unset `HUB_MVD_ISSUER` and restart; links stay in the database and do nothing.
