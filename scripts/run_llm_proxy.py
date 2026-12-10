#!/usr/bin/env python3
"""Run the OryaObservability LLM proxy as a standalone process."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
from pathlib import Path

from agent_obs.exporters.langfuse_exporter import LangfuseExporter
from agent_obs.observability import ObservabilitySDK

logger = logging.getLogger(__name__)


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
    exporter = LangfuseExporter.from_env()
    metrics_raw = os.environ.get("AGENT_OBS_METRICS_PORT", "").strip()
    metrics_port = int(metrics_raw) if metrics_raw else None
    sdk = ObservabilitySDK([exporter], config={}, metrics_port=metrics_port)
    try:
        async with sdk:
            await asyncio.Event().wait()
    finally:
        close = getattr(exporter, "close", None)
        if close is not None:
            try:
                await close()
            except Exception:  # pragma: no cover - best-effort teardown
                logger.warning("Exporter close failed", exc_info=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--env-file",
        default="infra/.env",
        help="env file to load (existing process env wins)",
    )
    args = parser.parse_args()
    load_env(Path(args.env_file))
    logging.basicConfig(
        level=os.environ.get("AGENT_OBS_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
