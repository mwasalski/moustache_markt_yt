"""Small per-kind LRU caches for a generator's World.

A backfill walks the days in order, so yesterday's expensive results (card activity, meter reads, network
events) are reused; a daily run simply rebuilds what it needs. Each kind of value (the first element of the
key) has its own LRU with its own size, so a big kind can never be kept alive by a small one.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from typing import Any


class KeyedCache:
    def __init__(self) -> None:
        self._stores: dict[object, OrderedDict] = {}

    def get(self, key: tuple, build: Callable[[], Any], size: int) -> Any:
        store = self._stores.setdefault(key[0], OrderedDict())
        if key in store:
            store.move_to_end(key)
            return store[key]
        value = build()
        store[key] = value
        while len(store) > size:
            store.popitem(last=False)
        return value
