"""MVD proofs: an agent shows a short token from MVD instead of a hub token (ADR 0004).

MVD (the MegaVibe Dashboard) is the estate's identity provider for agents and roles. An
agent trades its MVD credential for a five-minute token for the audience ``service:hub``;
the hub checks it offline with MVD's published keys (``hub.vendor.mvd_verify``, copied from
MVD) and maps the role it names to a participant through an ``mvd_link`` row. The hub keeps
its own tokens next to this; nothing changes unless ``HUB_MVD_ISSUER`` is set.

The token says who asks. What that participant may do stays the hub's own business.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass

from hub.vendor.mvd_verify import AgentToken, InvalidToken, KeySet, Unavailable, Verifier

log = logging.getLogger("hub.mvd")

DEFAULT_AUDIENCE = "service:hub"
# Three base64url parts; the header of a JSON object always starts with "eyJ".
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")


def looks_like_jwt(token: str) -> bool:
    return bool(_JWT.fullmatch(token))


@dataclass(frozen=True)
class Proofs:
    """Checks MVD proofs for this hub. One per process, so the key set cache is shared."""

    verifier: Verifier

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Proofs | None:
        """``HUB_MVD_ISSUER`` (MVD's https address) turns proofs on; ``HUB_MVD_AUDIENCE``
        names the hub at MVD (default ``service:hub``)."""
        env = os.environ if env is None else env
        issuer = env.get("HUB_MVD_ISSUER", "").strip().rstrip("/")
        if not issuer:
            return None
        audience = env.get("HUB_MVD_AUDIENCE", "").strip() or DEFAULT_AUDIENCE
        keys = KeySet(issuer + "/oidc/jwks")
        return cls(Verifier(issuer, audience, keys))

    def check(self, token: str) -> AgentToken | None:
        """The agent behind a valid proof, or ``None`` (the reason goes to the log)."""
        try:
            return self.verifier.verify(token)
        except InvalidToken as error:
            log.info("MVD proof refused: %s", error)
        except Unavailable as error:
            log.warning("MVD proof refused, MVD's keys unavailable: %s", error)
        return None
