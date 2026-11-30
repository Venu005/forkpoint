class LRUCache:
    """A fixed-capacity cache that evicts the least recently used key.

    ``get`` returns None for missing keys. Both ``get`` and ``put`` count as a use.
    A capacity below 1 raises ValueError.
    """

    def __init__(self, capacity: int):
        raise NotImplementedError

    def get(self, key):
        raise NotImplementedError

    def put(self, key, value) -> None:
        raise NotImplementedError

    def __len__(self) -> int:
        raise NotImplementedError
