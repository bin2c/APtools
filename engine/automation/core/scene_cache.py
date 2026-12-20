"""Byte-bounded LRU cache for on-demand decoded grayscale scene references."""

from __future__ import annotations

from collections import OrderedDict
import threading
from typing import Callable

import numpy as np


class SceneCache:
    def __init__(self, *, max_bytes: int = 32 * 1024 * 1024, loader: Callable[[str], np.ndarray | None] | None = None):
        self.max_bytes = max(1, int(max_bytes))
        self.loader = loader
        self._entries: "OrderedDict[str, np.ndarray]" = OrderedDict()
        self._bytes = 0
        self._lock = threading.RLock()
        self._loading: set[str] = set()
        self.hits = 0
        self.misses = 0
        self.evictions = 0
        self.decoded_count = 0
        self.peak_bytes = 0

    @staticmethod
    def _nbytes(array: np.ndarray) -> int:
        return int(getattr(array, "nbytes", 0))

    def get(self, key: str) -> np.ndarray | None:
        with self._lock:
            if key in self._entries:
                self._entries.move_to_end(key)
                self.hits += 1
                return self._entries[key]
            self.misses += 1
            loader = self.loader
        if loader is None:
            return None
        # Decode outside the lock so a slow loader does not block cache hits.
        with self._lock:
            if key in self._loading:
                return None
            self._loading.add(key)
        try:
            array = loader(key)
        finally:
            with self._lock:
                self._loading.discard(key)
        if array is None:
            return None
        with self._lock:
            self.decoded_count += 1
            if key in self._entries:
                self._entries.move_to_end(key)
                return self._entries[key]
            size = self._nbytes(array)
            if size > self.max_bytes:
                return array
            # Make room before inserting so the resident byte total never exceeds the limit.
            while self._entries and self._bytes + size > self.max_bytes:
                _old_key, old = self._entries.popitem(last=False)
                self._bytes -= self._nbytes(old)
                self.evictions += 1
            self._entries[key] = array
            self._bytes += size
            self.peak_bytes = max(self.peak_bytes, self._bytes)
            return array

    def put(self, key: str, array: np.ndarray) -> None:
        if array is None:
            return
        size = self._nbytes(array)
        if size > self.max_bytes:
            return
        with self._lock:
            old = self._entries.pop(key, None)
            if old is not None:
                self._bytes -= self._nbytes(old)
            while self._entries and self._bytes + size > self.max_bytes:
                _k, evicted = self._entries.popitem(last=False)
                self._bytes -= self._nbytes(evicted)
                self.evictions += 1
            self._entries[key] = array
            self._bytes += size
            self.decoded_count += 1
            self.peak_bytes = max(self.peak_bytes, self._bytes)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._bytes = 0

    def stats(self) -> dict:
        with self._lock:
            return {
                "entries": len(self._entries), "bytes": self._bytes, "max_bytes": self.max_bytes,
                "peak_bytes": self.peak_bytes, "hits": self.hits, "misses": self.misses,
                "evictions": self.evictions, "decoded_count": self.decoded_count,
            }
