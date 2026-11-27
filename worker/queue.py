"""Redis / RQ connection helpers."""

from __future__ import annotations

import functools

from redis import Redis
from rq import Queue

from core.settings import get_settings


@functools.cache
def get_redis() -> Redis:
    return Redis.from_url(get_settings().redis_url)


def get_queue(*, is_async: bool = True) -> Queue:
    settings = get_settings()
    return Queue(settings.queue_name, connection=get_redis(), is_async=is_async)
