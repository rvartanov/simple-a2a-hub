"""contrib/hub-ask has no built-in recipient or token file."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parent.parent / "contrib" / "hub-ask" / "hub-ask"


@pytest.mark.parametrize(
    ("env", "missing"),
    [({}, "HUB_ASK_TO"), ({"HUB_ASK_TO": "person-a"}, "HUB_TOKEN_FILE")],
)
def test_asks_for_what_is_missing(env: dict[str, str], missing: str) -> None:
    done = subprocess.run(  # noqa: S603 - fixed program
        [sys.executable, str(TOOL), "May I?", "--source", "https://example.test/1"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 1
    assert missing in done.stderr
