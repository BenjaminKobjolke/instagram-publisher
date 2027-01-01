"""Verify the Ruff complexity limit and its test exemption."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_PRODUCTION_PROBE = "src/instagram_publisher/complexity_probe.py"
_TEST_PROBE = "tests/unit/complexity_probe.py"


@pytest.fixture(params=["project", "analyzer"])
def ruff_selection(request: pytest.FixtureRequest) -> list[str]:
    if request.param == "analyzer":
        rules = json.loads((_PROJECT_ROOT / "code_analysis_rules.json").read_text(encoding="utf-8"))
        return ["--select", ",".join(rules["ruff_analyze"]["select"])]
    return []


@pytest.mark.parametrize(
    ("filename", "branches", "fallback", "expected_codes"),
    [
        pytest.param(_PRODUCTION_PROBE, 9, "False", [], id="production-at-limit"),
        pytest.param(_PRODUCTION_PROBE, 10, "False", ["C901"], id="production-over-limit"),
        pytest.param(_TEST_PROBE, 10, "False", [], id="test-over-limit"),
        pytest.param(_TEST_PROBE, 10, "undefined_name", ["F821"], id="test-still-linted"),
    ],
)
def test_ruff_complexity_policy(
    ruff_selection: list[str], filename: str, branches: int, fallback: str, expected_codes: list[str]
) -> None:
    source = "def probe(ready):\n" + "    if ready:\n        return True\n" * branches + f"    return {fallback}\n"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--no-cache",
            "--output-format=json",
            "--stdin-filename",
            filename,
            *ruff_selection,
            "-",
        ],
        cwd=_PROJECT_ROOT,
        input=source,
        encoding="utf-8",
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == int(bool(expected_codes)), result.stderr or result.stdout
    assert [finding["code"] for finding in json.loads(result.stdout)] == expected_codes
