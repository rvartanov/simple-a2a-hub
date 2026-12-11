"""Small client for agents and hooks, standard library only.

``hub wait`` blocks until there is something for you (or ``--timeout``), prints
one short line per message and exits 0; with nothing it exits 3. Run it in the
background from a Claude Code session: when it exits, the session wakes up.

``hub inbox`` prints an unread summary and exits at once. It prints nothing
when there is nothing new, so it is cheap to run from SessionStart or
UserPromptSubmit hooks.

The token is read from a file that only its owner can read; it is never taken
from the command line, where other users could see it.
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


class ClientError(Exception):
    pass


def _token(path: str | None) -> str:
    if not path:
        raise ClientError("give --token-file or set HUB_TOKEN_FILE")
    p = Path(path)
    st = p.stat()
    if stat.S_IMODE(st.st_mode) & 0o077:
        raise ClientError(f"{p} must not be readable by others (chmod 600)")
    return p.read_text().strip()


def _get(url: str, token: str, timeout: float) -> Any:
    if not url.startswith(("http://", "https://")):
        raise ClientError("the hub URL must start with http:// or https://")
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})  # noqa: S310
    with urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310 - operator URL
        return json.loads(res.read())


def _one_line(text: str, limit: int) -> str:
    """Collapse whitespace so nobody can push extra lines into a session's context."""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _line(m: dict[str, Any], names: dict[str, str]) -> str:
    who = _one_line(names.get(m["sender"], m["sender"]), 60)
    text = _one_line(m["text"], 160)
    kind = "TASK " if m["kind"] == "task" else ""
    return f"[{m['conversation']}] {kind}{who}: {text}"


def run(args: argparse.Namespace) -> int:
    try:
        token = _token(args.token_file)
        base = args.url.rstrip("/")
        if args.cmd == "inbox":
            box = _get(f"{base}/v0/inbox", token, 15)
            if box["conversations"]:
                parts = [
                    f"{c['title']} ({c['unread']}, {c['direct']} for you)"
                    for c in box["conversations"]
                ]
                print(f"Hub: {box['direct']} for you. Unread: " + "; ".join(parts))
            return 0
        state = Path(args.state) if args.state else None
        after: int | None = None
        if state and state.exists():
            after = int(state.read_text().strip() or 0)
        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline:
            query = {"scope": args.scope, "timeout": "50"}
            if after is not None:
                query["after"] = str(after)
            out = _get(f"{base}/v0/wait?{urllib.parse.urlencode(query)}", token, 70)
            after = out["up_to"]
            if state:
                tmp = state.with_suffix(".tmp")
                tmp.write_text(str(after))
                os.replace(tmp, state)
            if out["messages"]:
                people = _get(f"{base}/v0/participants", token, 15)
                names = {p["id"]: p["name"] for p in people}
                for m in out["messages"]:
                    print(_line(m, names))
                return 0
        return 3
    except (ClientError, OSError, urllib.error.URLError, ValueError, KeyError) as e:
        print(f"hub: {e}", file=sys.stderr)
        return 2
