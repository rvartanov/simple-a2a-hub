"""Command line for the local operator: set up the hub and run the API.

Whoever can run this against the database file is the local operator and has
full control; that is the same power file access already gives. Tokens are
printed once and should go straight into a secrets store.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
import threading
from collections.abc import Sequence
from pathlib import Path
from socketserver import ThreadingMixIn
from typing import Any
from urllib.parse import unquote
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from hub import client, wake
from hub.api import make_app
from hub.model import Kind, Layer, Role
from hub.mvd import Proofs
from hub.service import LOCAL_OPERATOR, Hub, HubError
from hub.store import SchemaTooNewError, connect

DEFAULT_DB = os.environ.get("HUB_DB", "hub.db")


class _ThreadingServer(ThreadingMixIn, WSGIServer):
    """One thread per request, at most MAX_WORKERS at a time. When all are busy,
    new connections get a short 503 instead of another thread."""

    daemon_threads = True
    MAX_WORKERS = 128

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._workers = threading.BoundedSemaphore(self.MAX_WORKERS)

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self._workers.acquire(blocking=False):
            with contextlib.suppress(OSError):
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\n"
                    b"Retry-After: 5\r\nConnection: close\r\n\r\n"
                )
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._workers.release()


class _QuietHandler(WSGIRequestHandler):
    timeout = 60  # a client that stops sending is dropped (slow requests)

    def log_message(self, format: str, *args: object) -> None:
        # Log method, path and status only; never headers (tokens) or bodies.
        path = self.path.split("?")[0]
        if unquote(path).startswith("/v0/beacon/"):
            path = "/v0/beacon/…"  # the path is the secret
        sys.stderr.write(f"{self.command} {path} {args[1] if len(args) > 1 else ''}\n")


def _hub(db: str) -> Hub:
    return Hub(connect(Path(db)))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hub", description="Simple A2A Hub")
    parser.add_argument("--db", default=DEFAULT_DB, help="database file (env HUB_DB)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="create or migrate the database")

    p = sub.add_parser("participant", help="add a participant")
    p.add_argument("name")
    p.add_argument("--kind", choices=[k.value for k in Kind], required=True)
    p.add_argument("--role", choices=[r.value for r in Role], default="member")

    d = sub.add_parser("domain", help="add a domain")
    d.add_argument("name")

    g = sub.add_parser("grant", help="set a participant's layer in a domain")
    g.add_argument("domain")
    g.add_argument("name")
    g.add_argument("layer", choices=["none", "view", "advise", "manage"])

    t = sub.add_parser("token", help="issue a token (printed once)")
    t.add_argument("name")
    t.add_argument("--label", required=True)
    t.add_argument("--days", type=int, default=90)

    lk = sub.add_parser("link", help="make a secret sign-in link for a participant (printed once)")
    lk.add_argument("name")
    lk.add_argument(
        "--base",
        default=os.environ.get("HUB_PUBLIC_URL"),
        help="the hub's https address (or set HUB_PUBLIC_URL)",
    )
    lk.add_argument("--days", type=int, default=7)

    r = sub.add_parser("revoke", help="revoke a token by id")
    r.add_argument("token_id")

    ml = sub.add_parser("mvd-link", help="let an MVD role act as an agent here (ADR 0004)")
    ml.add_argument("name", help="the agent participant")
    ml.add_argument("--subject", required=True, help="the role's id at the hub (from the log)")
    ml.add_argument("--role", required=True, help="the role's name in MVD")

    b = sub.add_parser("block", help="block a participant")
    b.add_argument("name")

    s = sub.add_parser("serve", help="run the HTTP API")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8470)
    s.add_argument("--no-webhooks", action="store_true", help="do not send webhook wake-ups")

    ex = sub.add_parser("handbook-export", help="render the handbook to files (values filled in)")
    ex.add_argument("out", help="new or empty folder")
    ex.add_argument("--no-values", action="store_true", help="keep the {{placeholders}}")

    im = sub.add_parser("handbook-import", help="import Markdown files from a Git checkout")
    im.add_argument("src", help="a Git checkout")
    im.add_argument("--prefix", default="", help="put the pages under this path")
    im.add_argument("--only", default="", help="only this folder of the checkout")
    im.add_argument("--no-history", action="store_true", help="only the current text")
    im.add_argument("--author", required=True, help="participant recorded as the writer")
    im.add_argument(
        "--scrub",
        action="append",
        default=[],
        help="file of literal<TAB>{{placeholder}} lines, applied to every version",
    )
    im.add_argument(
        "--values", action="append", default=[], help="file of key=value lines for the values list"
    )

    w = sub.add_parser("webhook", help="set or clear a participant's webhook")
    w.add_argument("name")
    w.add_argument("--url")
    w.add_argument("--clear", action="store_true")

    wr = sub.add_parser("wake-routes", help="list everyone's wake routes, or approve one")
    wr.add_argument("--approve", metavar="ROUTE_ID")
    wr.add_argument(
        "--add-push",
        nargs=2,
        metavar=("NAME", "URL"),
        help="give a person an ntfy-style push route (direct messages, quiet hours held)",
    )
    wr.add_argument("--secret-file", help="file with the bearer token for --add-push")

    cr = sub.add_parser("conv-rename", help="rename a conversation")
    cr.add_argument("conversation")
    cr.add_argument("title")
    ca = sub.add_parser("conv-archive", help="archive (or --undo: restore) a conversation")
    ca.add_argument("conversation")
    ca.add_argument("--undo", action="store_true")
    cn = sub.add_parser(
        "conv-new", help="start a conversation like another (same domain, kind, members)"
    )
    cn.add_argument("like")
    cn.add_argument("title")
    cm = sub.add_parser("conv-move", help="move messages to another conversation")
    cm.add_argument("target")
    cm.add_argument("messages", nargs="+", help="message ids")

    for cmd, desc in (
        ("wait", "client: wait for messages for you, print a short summary, exit"),
        ("inbox", "client: print unread summary (for hooks); prints nothing when empty"),
    ):
        c = sub.add_parser(cmd, help=desc)
        c.add_argument("--url", default=os.environ.get("HUB_URL", "http://127.0.0.1:8470"))
        c.add_argument(
            "--token-file",
            default=os.environ.get("HUB_TOKEN_FILE"),
            help="file holding the token (mode 0600)",
        )
        if cmd == "wait":
            c.add_argument("--scope", choices=["direct", "all"], default="direct")
            c.add_argument("--timeout", type=int, default=3600, help="give up after seconds")
            c.add_argument("--state", help="file that remembers where we were")

    args = parser.parse_args(argv)
    try:
        return _run(args)
    except SchemaTooNewError as e:
        print(
            f"hub: {e}; use the newer build or restore the backup from before the upgrade",
            file=sys.stderr,
        )
        return 1
    except HubError as e:
        print(f"error: {e.message}", file=sys.stderr)
        return 2


def _run(args: argparse.Namespace) -> int:
    if args.cmd in ("wait", "inbox"):
        return client.run(args)
    if args.cmd == "serve":
        _hub(args.db).conn.close()  # create or migrate once, before serving
        proofs = Proofs.from_env()  # MVD proofs (ADR 0004) when HUB_MVD_ISSUER is set
        app = make_app(
            lambda: Hub(connect(Path(args.db)), proofs=proofs),
            public_url=os.environ.get("HUB_PUBLIC_URL"),
        )
        if not args.no_webhooks:
            wake.start_thread(lambda: _hub(args.db))
        with make_server(
            args.host, args.port, app, server_class=_ThreadingServer, handler_class=_QuietHandler
        ) as server:
            print(f"hub listening on {args.host}:{args.port}", file=sys.stderr)
            server.serve_forever()
        return 0

    hub = _hub(args.db)
    op = LOCAL_OPERATOR
    if args.cmd == "init":
        print("database ready")
    elif args.cmd == "participant":
        created = hub.create_participant(op, args.name, Kind(args.kind), Role(args.role))
        print(created.id)
    elif args.cmd == "domain":
        hub.create_domain(op, args.name)
    elif args.cmd == "grant":
        layer = {
            "none": Layer.NONE,
            "view": Layer.VIEW,
            "advise": Layer.ADVISE,
            "manage": Layer.MANAGE,
        }[args.layer]
        hub.grant(op, args.domain, hub.find_participant(args.name).id, layer)
    elif args.cmd == "token":
        tid, token = hub.issue_token(op, hub.find_participant(args.name).id, args.label, args.days)
        print(f"token id: {tid}", file=sys.stderr)
        print(token)
    elif args.cmd == "link":
        if not args.base or not args.base.startswith(
            ("https://", "http://127.0.0.1", "http://localhost")
        ):
            print("give --base https://… or set HUB_PUBLIC_URL", file=sys.stderr)
            return 2
        tid, token = hub.issue_token(op, hub.find_participant(args.name).id, "link", args.days)
        print(f"token id: {tid} (revoke it to end the link)", file=sys.stderr)
        print(f"{args.base.rstrip('/')}/#join={token}")
    elif args.cmd == "mvd-link":
        tid = hub.link_mvd(op, hub.find_participant(args.name).id, args.subject, args.role)
        print(f"link token id: {tid} (revoke it to end the link)")
    elif args.cmd == "revoke":
        hub.revoke_token(op, args.token_id)
    elif args.cmd == "conv-rename":
        hub.rename_conversation(op, args.conversation, args.title)
    elif args.cmd == "conv-archive":
        hub.archive_conversation(op, args.conversation, archived=not args.undo)
    elif args.cmd == "conv-new":
        print(hub.new_conversation_like(op, args.like, args.title).id)
    elif args.cmd == "conv-move":
        print(hub.move_messages(op, args.messages, args.target))
    elif args.cmd == "handbook-export":
        from hub import export

        got = export.render(hub, op, Path(args.out), with_values=not args.no_values)
        print(f"{got['pages']} pages, {got['registers']} registers")
        if got["missing"]:
            print("no value for: " + ", ".join(got["missing"]), file=sys.stderr)
    elif args.cmd == "handbook-import":
        from hub import importer

        got = importer.run(
            hub,
            op,
            Path(args.src),
            args.prefix,
            args.only,
            history=not args.no_history,
            author=args.author,
            scrub=[p for f in args.scrub for p in importer.read_scrub(Path(f))],
        )
        from hub import export

        for f in args.values:
            for k, v in importer.read_values(Path(f)).items():
                export.set_value(hub, op, k, v)
        print(f"{len(got['imported'])} pages imported")
        for r in got["refused"]:
            print(f"left out {r['file']}: {r['why']}", file=sys.stderr)
    elif args.cmd == "wake-routes":
        if args.approve:
            wake.approve_route(hub, op, args.approve)
        if args.add_push:
            pname, url = args.add_push
            secret = Path(args.secret_file).read_text().strip() if args.secret_file else None
            pid = hub.find_participant(pname).id
            route, _ = wake.add_route(
                hub, op, "push", url, pid=pid, label="telefoon", secret=secret
            )
            if route["status"] != "active":
                wake.approve_route(hub, op, route["id"], url)
        for r in wake.list_routes(hub, op, "*"):
            print(
                f"{r['id']}  {r['participant_name']:<16} {r['kind']:<15} {r['status']:<8}"
                f" {r['scope']:<6} {r['label'] or '-'}  {r['last_error'] or ''}"
            )
    elif args.cmd == "webhook":
        pid = hub.find_participant(args.name).id
        if args.clear:
            hub.set_wake(op, pid, clear_webhook=True)
        elif args.url:
            secret = hub.set_wake(op, pid, webhook_url=args.url)
            print("webhook secret (shown once):", file=sys.stderr)
            print(secret)
    elif args.cmd == "block":
        hub.set_active(op, hub.find_participant(args.name).id, False)
    hub.conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
