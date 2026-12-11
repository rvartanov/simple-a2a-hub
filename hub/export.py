"""Render the handbook to plain files for readers without a hub account.

Pages become Markdown files with ``{{placeholders}}`` filled in from the
values list; registers become Markdown tables plus JSON. The output folder
must be new or empty; a sync script copies it into place.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from hub import registers
from hub.model import Participant
from hub.service import Hub, Invalid, _now

_PLACEHOLDER = re.compile(r"\{\{\s*([a-z][a-z0-9_.-]*)\s*\}\}", re.I)
_VALUE_KEY = re.compile(r"^[a-z0-9_.-]{1,64}$", re.I)
MAX_VALUE = 2000


def _may_see_values(actor: Participant) -> bool:
    return actor.active and not actor.delegated and actor.role.value in ("admin", "trusted")


def list_values(hub: Hub, actor: Participant) -> list[dict[str, Any]]:
    hub._require(_may_see_values(actor), "only admin and trusted see the values")
    rows = hub.conn.execute(
        "SELECT key, value, updated_by, updated_at FROM hb_value ORDER BY key"
    ).fetchall()
    return [dict(r) for r in rows]


def set_value(hub: Hub, actor: Participant, key: str, value: str | None) -> dict[str, Any]:
    """Set or (value None) remove a value. Secrets do not belong here."""
    hub._require(_may_see_values(actor), "only admin and trusted set values")
    if not _VALUE_KEY.match(key or ""):
        raise Invalid("a value key is letters, digits, '.', '-' or '_'")
    with hub._tx() as c:
        if value is None:
            c.execute("DELETE FROM hb_value WHERE key = ?", (key,))
            hub._audit(actor, "handbook.value.remove", key, "")
        else:
            if not isinstance(value, str) or len(value) > MAX_VALUE or "\n" in value:
                raise Invalid(f"a value is one line of at most {MAX_VALUE} characters")
            c.execute(
                "INSERT INTO hb_value (key, value, updated_by, updated_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value,"
                " updated_by = excluded.updated_by, updated_at = excluded.updated_at",
                (key, value, actor.id, _now(hub.clock)),
            )
            # The audit log names the key, never the value.
            hub._audit(actor, "handbook.value.set", key, "")
    return {"key": key, "set": value is not None}


def fill(text: str, values: dict[str, str], missing: set[str]) -> str:
    def sub(m: re.Match[str]) -> str:
        if m.group(1) in values:
            return values[m.group(1)]
        missing.add(m.group(1))
        return m.group(0)

    return _PLACEHOLDER.sub(sub, text)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, 0o640)
    os.replace(tmp, path)


def _cell(v: Any) -> str:
    if isinstance(v, list):
        v = ", ".join(str(x) for x in v)
    return str(v if v is not None else "").replace("|", "\\|").replace("\n", " ")


def render(hub: Hub, actor: Participant, out: Path, with_values: bool = True) -> dict[str, Any]:
    """Write every current page and register into ``out`` (new or empty).

    Without values the placeholders stay, for a copy kept outside the machine."""
    hub._require(_may_see_values(actor), "only admin and trusted export the handbook")
    if out.exists() and any(out.iterdir()):
        raise Invalid(f"{out} is not empty")
    out.mkdir(parents=True, exist_ok=True)
    values = (
        {r["key"]: r["value"] for r in hub.conn.execute("SELECT key, value FROM hb_value")}
        if with_values
        else {}
    )
    names = {r["id"]: r["name"] for r in hub.conn.execute("SELECT id, name FROM participant")}
    missing: set[str] = set()
    pages = hub.conn.execute(
        "SELECT v.path, v.body, v.version, v.created_at FROM hb_page p"
        " JOIN hb_version v ON v.path = p.path AND v.version = p.version ORDER BY v.path"
    ).fetchall()
    for p in pages:
        _write(out / f"{p['path']}.md", fill(p["body"], values, missing))
    regs = registers.list_registers(hub, actor)
    for r in regs:
        reg = registers.read_register(hub, actor, r["name"])
        fields = [f["name"] for f in reg["fields"]]
        rows = []
        for e in reg["entries"]:
            data = {
                k: ([names.get(x, x) for x in v] if isinstance(v, list) else names.get(v, v))
                if any(
                    f["name"] == k and "participant" in (f["type"], f.get("of"))
                    for f in reg["fields"]
                )
                else v
                for k, v in e["data"].items()
            }
            rows.append({"key": e["key"], "version": e["version"], **data})
        lines = [
            f"# {reg['title']}",
            "",
            reg["about"],
            "",
            "| key | " + " | ".join(fields) + " |",
            "| --- |" + " --- |" * len(fields),
        ]
        lines += ["| " + " | ".join(_cell(x.get(k)) for k in ["key", *fields]) + " |" for x in rows]
        _write(
            out / "registers" / f"{r['name']}.md", fill("\n".join(lines) + "\n", values, missing)
        )
        _write(
            out / "registers" / f"{r['name']}.json",
            fill(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", values, missing),
        )
    log = hub.conn.execute(
        "SELECT author, kind, text, page, created_at FROM hb_log"
        " WHERE kind = 'decision' OR seq > (SELECT coalesce(max(seq), 0) - 500 FROM hb_log)"
        " ORDER BY seq DESC"
    ).fetchall()
    lines = ["# Log", "", "Decisions, and the last 500 lines, newest first.", ""]
    lines += [
        f"- {x['created_at'][:16].replace('T', ' ')} · {names.get(x['author'], x['author'])}"
        f" · {x['kind']}{' · ' + x['page'] if x['page'] else ''}: {x['text']}"
        for x in log
    ]
    _write(out / "hub-log.md", fill("\n".join(lines) + "\n", values, missing))
    return {
        "pages": len(pages),
        "registers": len(regs),
        "missing": sorted(missing) if with_values else [],
    }
