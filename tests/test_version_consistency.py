"""Keep the shipped version and pyproject.toml in sync."""

from __future__ import annotations

import tomllib
from pathlib import Path

import agent_obs

ROOT = Path(__file__).resolve().parents[1]


def test_package_version_matches_pyproject() -> None:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert agent_obs.__version__ == data["project"]["version"]
