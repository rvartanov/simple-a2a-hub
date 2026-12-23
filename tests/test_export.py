from __future__ import annotations

import json
from pathlib import Path

import pytest

from hub import export
from hub import handbook as hb
from hub import registers as rg
from hub.cli import main
from hub.service import Forbidden, Invalid
from tests.conftest import World


def test_values_are_for_admin_and_trusted(world: World) -> None:
    export.set_value(world.hub, world.admin, "host", "box-one")
    assert export.list_values(world.hub, world.trusted)[0]["value"] == "box-one"
    with pytest.raises(Forbidden):
        export.list_values(world.hub, world.ops)
    with pytest.raises(Invalid):
        export.set_value(world.hub, world.admin, "bad key", "x")
    row = world.hub.conn.execute(
        "SELECT target, detail FROM audit WHERE action = 'handbook.value.set'"
    ).fetchone()
    assert row["target"] == "host" and not row["detail"]  # never the value
    export.set_value(world.hub, world.admin, "host", None)
    assert export.list_values(world.hub, world.admin) == []


def test_render(world: World, tmp_path: Path) -> None:
    hub, admin = world.hub, world.admin
    export.set_value(hub, admin, "host", "box-one")
    hb.write(hub, admin, "services/hub", "# Hub\n\nRuns on {{host}} and {{ port }}.\n", 0)
    rg.put_entry(
        hub,
        admin,
        "components",
        "hub",
        {"purpose": "a | b", "status": "present", "owner": admin.id},
        0,
    )
    hb.log(hub, admin, "decision", "Maintainer: values stay off the pages.")
    out = tmp_path / "out"
    got = export.render(hub, admin, out)
    assert got["pages"] == 1 and got["missing"] == ["port"]
    assert (out / "services/hub.md").read_text() == "# Hub\n\nRuns on box-one and {{ port }}.\n"
    table = (out / "registers/components.md").read_text()
    assert "| hub | a \\| b |" in table and "Admin Bot" in table
    assert json.loads((out / "registers/components.json").read_text())[0]["owner"] == "Admin Bot"
    assert oct((out / "services/hub.md").stat().st_mode)[-3:] == "640"
    assert "decision: Maintainer: values stay off the pages." in (out / "hub-log.md").read_text()
    with pytest.raises(Invalid):
        export.render(hub, admin, out)  # not empty
    with pytest.raises(Forbidden):
        export.render(hub, world.ops, tmp_path / "other")


def test_cli(world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    hb.write(world.hub, world.admin, "readme", "# Readme\n\n{{nope}}\n", 0)
    assert main(["--db", str(world.db), "handbook-export", str(tmp_path / "x")]) == 0
    out = capsys.readouterr()
    assert "1 pages" in out.out and "nope" in out.err


def test_render_without_values(world: World, tmp_path: Path) -> None:
    export.set_value(world.hub, world.admin, "host", "box-one")
    hb.write(world.hub, world.admin, "readme", "# R\n\n{{host}}\n", 0)
    got = export.render(world.hub, world.admin, tmp_path / "o", with_values=False)
    assert got["missing"] == [] and "{{host}}" in (tmp_path / "o/readme.md").read_text()
