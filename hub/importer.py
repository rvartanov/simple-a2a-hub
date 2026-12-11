"""Import Markdown files from a Git checkout into the handbook.

Each file becomes a page; with history, every commit that changed the file
becomes a version (oldest first), its date and subject kept in the reason.
Files that fail the privacy check are reported and left out.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from hub import handbook, privacy
from hub.model import Participant
from hub.service import Hub, HubError

SKIP = ("AGENTS.md", "CLAUDE.md", "CHANGELOG.md", "SECURITY.md")


def page_path(rel: str, prefix: str = "") -> str:
    """``services/hub.md`` -> ``services/hub``; ``x/README.md`` -> ``x``."""
    parts = [p.lower().replace("_", "-").replace(".", "-") for p in rel[:-3].split("/")]
    if parts[-1] == "readme":
        parts = parts[:-1] or ["readme"]
    path = "/".join([*(prefix.strip("/").split("/") if prefix else []), *parts])
    return re.sub(r"-+", "-", path)


def _git(src: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed git arguments, no shell
        ["git", "-C", str(src), *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _versions(src: Path, rel: str, history: bool) -> list[tuple[str, str]]:
    """(reason, body) for each version of a file, oldest first."""
    if not history:
        return [("imported", (src / rel).read_text(encoding="utf-8"))]
    out = []
    log = _git(src, "log", "--follow", "--format=%H%x1f%aI%x1f%s", "--", rel).splitlines()
    for line in reversed(log):
        sha, when, subject = line.split("\x1f", 2)
        try:
            body = _git(src, "show", f"{sha}:{rel}")
        except subprocess.CalledProcessError:
            continue  # renamed: the old name holds this version
        out.append((f"imported from git {sha[:10]} ({when[:10]}): {subject}"[:500], body))
    return out or [("imported", (src / rel).read_text(encoding="utf-8"))]


def _scrub(text: str, pairs: list[tuple[str, str]]) -> str:
    # Longest literal first, so a host name is replaced before its domain.
    for literal, placeholder in sorted(pairs, key=lambda p: -len(p[0])):
        text = text.replace(literal, placeholder)
    return text


def read_scrub(path: Path) -> list[tuple[str, str]]:
    """Lines ``literal<TAB>{{placeholder}}``."""
    pairs = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            literal, _, placeholder = line.partition("\t")
            if literal and placeholder:
                pairs.append((literal, placeholder.strip()))
    return pairs


def read_values(path: Path) -> dict[str, str]:
    """Lines ``key=value``."""
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def run(
    hub: Hub,
    actor: Participant,
    src: Path,
    prefix: str = "",
    only: str = "",
    history: bool = True,
    skip: tuple[str, ...] = SKIP,
    author: str | None = None,
    scrub: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Import every tracked ``*.md`` under ``only`` (a folder in ``src``).

    ``author`` (a participant id or name) is recorded as the writer of the
    imported versions; by default the actor."""
    hub._require(actor.active and actor.role.value == "trusted", "only trusted imports")
    author_id = hub.resolve_participant(actor, author) if author else actor.id
    files = [
        f
        for f in _git(src, "ls-files", "--", f"{only.strip('/')}/*.md" if only else "*.md").split(
            "\n"
        )
        if f and Path(f).name not in skip
    ]
    done: list[str] = []
    refused: list[dict[str, str]] = []
    for rel in sorted(files):
        path = handbook.check_path(
            page_path(rel[len(only.strip("/")) + 1 :] if only else rel, prefix)
        )
        meta = handbook._meta(hub, path)
        if meta is not None:
            refused.append({"file": rel, "why": f"page {path} exists"})
            continue
        versions = [(r, _scrub(b, scrub or [])) for r, b in _versions(src, rel, history)]
        problems = sorted({p for _, body in versions for p in privacy.findings(body)})
        if problems:
            refused.append({"file": rel, "why": "holds " + ", ".join(problems)})
            continue
        meta = {"version": 0, "class": handbook._default_class(path), "owner": None, "domain": None}
        base = 0
        try:
            with hub._tx() as c:
                last = None
                for reason, body in versions:
                    if body == last or not body.strip():
                        continue
                    base, _ = handbook._save(
                        hub, c, author_id, actor.token, meta, path, body, base, reason, None
                    )
                    last = body
                hub._audit(actor, "handbook.import", path, f"{base} versions from {rel}")
        except HubError as e:
            refused.append({"file": rel, "why": e.message})
            continue
        done.append(path)
    return {"imported": done, "refused": refused}
