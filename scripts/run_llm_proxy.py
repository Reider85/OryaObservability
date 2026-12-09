#!/usr/bin/env python3
"""Run the OryaObservability LLM proxy as a standalone process."""

from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path

from agent_obs.observability import ObservabilitySDK


def load_env(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key and key not in os.environ:
            os.environ[key] = value.strip().strip('"').strip("'")


async def serve() -> None:
    async with ObservabilitySDK([], config={}):
        await asyncio.Event().wait()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--env-file",
        default="infra/.env",
        help="env file to load (existing process env wins)",
    )
    args = parser.parse_args()
    load_env(Path(args.env_file))
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
