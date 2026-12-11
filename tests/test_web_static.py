"""Static checks on the web page: house style and basic accessibility."""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

from hub.api import _STATIC

WEB = Path(__file__).resolve().parent.parent / "hub" / "web"


class _Collect(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, dict(attrs)))


def _tags(name: str) -> list[tuple[str, dict[str, str | None]]]:
    c = _Collect()
    c.feed((WEB / name).read_text())
    return c.tags


def test_every_static_file_exists() -> None:
    for name, _ in _STATIC.values():
        assert (WEB / name).is_file(), name


def test_design_system_version_is_recorded() -> None:
    text = (WEB / "ds" / "DESIGN-SYSTEM-VERSION").read_text()
    assert re.search(r"^version: \d+\.\d+\.\d+$", text, re.M)
    assert re.search(r"^commit: [0-9a-f]{40}$", text, re.M)
    assert "v" + text.split()[1] in (WEB / "ds" / "tokens.css").read_text()


def test_own_styles_use_tokens_only() -> None:
    css = (WEB / "app.css").read_text()
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgb\(|hsl\(", css), "colours come from tokens"


def test_pages_are_accessible_basics() -> None:
    for page in ("index.html", "oauth.html"):
        tags = _tags(page)
        html = next(a for t, a in tags if t == "html")
        assert html.get("lang"), page
        labelled = {a.get("for") for t, a in tags if t == "label"}
        for t, a in tags:
            if t in ("input", "select", "textarea"):
                assert a.get("id") in labelled or a.get("aria-label"), (page, a)
            if t == "img":
                assert "alt" in a, (page, a)
            if t == "button":
                assert a.get("type") in ("button", "submit"), (page, a)
