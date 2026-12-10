"""Helpers for call sites that mix sync and async storage clients.

The SDK's ``HotStore``/``ColdStore`` are synchronous (they drive sync
``clickhouse_driver`` / ``boto3`` clients), while ``WarmStore`` is async. Several
cron/compliance call sites and their tests were written against an async
contract, so a raw ``await`` on a sync method raises "object list can't be used
in 'await' expression". ``maybe_await`` reconciles the two: it awaits the value
only when it is awaitable.
"""

from __future__ import annotations

import inspect
from typing import Any


async def maybe_await(value: Any) -> Any:
    """Return ``value``, awaiting it first if it is awaitable."""
    if inspect.isawaitable(value):
        return await value
    return value
