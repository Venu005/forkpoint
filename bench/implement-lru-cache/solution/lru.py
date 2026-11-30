from collections import OrderedDict


class LRUCache:
    """A fixed-capacity cache that evicts the least recently used key.

    ``get`` returns None for missing keys. Both ``get`` and ``put`` count as a use.
    A capacity below 1 raises ValueError.
    """

    def __init__(self, capacity: int):
        if capacity < 1:
            raise ValueError("capacity must be at least 1")
        self.capacity = capacity
        self._data = OrderedDict()

    def get(self, key):
        if key not in self._data:
            return None
        self._data.move_to_end(key)
        return self._data[key]

    def put(self, key, value) -> None:
        self._data[key] = value
        self._data.move_to_end(key)
        if len(self._data) > self.capacity:
            self._data.popitem(last=False)

    def __len__(self) -> int:
        return len(self._data)
