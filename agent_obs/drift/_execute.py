"""Async-tolerant wrapper around ``HotStore._execute_clickhouse``.

The real ``HotStore`` method is synchronous (it drives the sync
``clickhouse_driver`` client), but the drift/explainability/calibration code was
written against an async contract and several tests inject an ``AsyncMock``.
This helper awaits the result only when it is awaitable, so both call styles
work without forcing either side to change its contract.
"""

from __future__ import annotations

import inspect
from typing import Any


async def execute_clickhouse(
    hotstore: Any, query: str, params: dict | None = None
) -> list[tuple]:
    result = hotstore._execute_clickhouse(query, params)
    if inspect.isawaitable(result):
        result = await result
    return result
