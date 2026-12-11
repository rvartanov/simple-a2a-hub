from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from hub import handbook as hb
from hub import importer
from hub.service import Forbidden
from tests.conftest import World


def git(repo: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603 - fixed git arguments
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],  # noqa: S607
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q")
    (r / "README.md").write_text("# Handbook\n\nStart here.\n")
    (r / "RULES.md").write_text("# Rules\n\n1. Be kind.\n")
    (r / "AGENTS.md").write_text("# Agents\n")
    (r / "services").mkdir()
    (r / "services" / "hub.md").write_text("# Hub\n\nRuns on box-one.\n")
    git(r, "add", ".")
    git(r, "commit", "-q", "-m", "first")
    (r / "services" / "hub.md").write_text("# Hub\n\nRuns on box-one, port 8470.\n")
    (r / "services" / "leak.md").write_text("# Leak\n\nmail someone" + "@" + "private.test\n")
    git(r, "add", ".")
    git(r, "commit", "-q", "-m", "second")
    return r


def test_page_path() -> None:
    assert importer.page_path("services/hub.md") == "services/hub"
    assert importer.page_path("README.md") == "readme"
    assert importer.page_path("onboarding/README.md") == "onboarding"
    assert importer.page_path("RULES.md") == "rules"
    assert importer.page_path("interface-rules.nl.md", "standards/design") == (
        "standards/design/interface-rules-nl"
    )


def test_import_with_history_and_scrub(world: World, repo: Path) -> None:
    got = importer.run(
        world.hub, world.trusted, repo, author=world.admin.id, scrub=[("box-one", "{{host}}")]
    )
    assert got["imported"] == ["readme", "rules", "services/hub"]
    assert got["refused"] == [{"file": "services/leak.md", "why": "holds an e-mail address"}]
    page = hb.read(world.hub, world.viewer, "services/hub")
    assert page["version"] == 2 and page["author"] == world.admin.id
    assert page["body"] == "# Hub\n\nRuns on {{host}}, port 8470.\n"
    assert "second" in page["reason"]
    assert hb.read(world.hub, world.viewer, "rules")["class"] == "rules"
    again = importer.run(world.hub, world.trusted, repo)
    assert again["imported"] == [] and len(again["refused"]) == 4  # pages exist, leak


def test_only_trusted_imports(world: World, repo: Path) -> None:
    with pytest.raises(Forbidden):
        importer.run(world.hub, world.admin, repo)


def test_read_files(tmp_path: Path) -> None:
    (tmp_path / "s.tsv").write_text("# c\nbox-one\t{{host}}\n\nbad line\n")
    (tmp_path / "v.env").write_text("# c\nhost=box-one\n")
    assert importer.read_scrub(tmp_path / "s.tsv") == [("box-one", "{{host}}")]
    assert importer.read_values(tmp_path / "v.env") == {"host": "box-one"}
