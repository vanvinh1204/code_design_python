"""Gọi hàm do app đưa vào (đồng bộ hoặc `async`) từ code `async` của `core_kit.web`."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any

from starlette.concurrency import run_in_threadpool


def is_async_callable(fn: Any) -> bool:
    """`True` với hàm `async def` và với đối tượng có `async def __call__`."""
    return inspect.iscoroutinefunction(fn) or inspect.iscoroutinefunction(
        type(fn).__call__
    )


async def call_maybe_async(fn: Callable[..., Any], *args: Any) -> Any:
    """
    Gọi `fn(*args)` và trả kết quả.

    Hàm `async` thì `await`; hàm đồng bộ thì chạy trong threadpool để không chặn event loop
    (truy vấn CSDL, bcrypt chậm). Hàm đồng bộ trả awaitable thì `await` tiếp.
    """
    if is_async_callable(fn):
        return await fn(*args)
    result = await run_in_threadpool(fn, *args)
    if inspect.isawaitable(result):
        result = await result
    return result
