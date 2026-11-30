import pytest

from lru import LRUCache


def test_evicts_least_recently_used():
    cache = LRUCache(2)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.get("a")       # a is now most recent
    cache.put("c", 3)    # evicts b
    assert cache.get("b") is None
    assert cache.get("a") == 1
    assert cache.get("c") == 3


def test_update_refreshes_and_replaces():
    cache = LRUCache(2)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.put("a", 10)   # update counts as use
    cache.put("c", 3)    # evicts b
    assert cache.get("a") == 10
    assert cache.get("b") is None
    assert len(cache) == 2


def test_capacity_one():
    cache = LRUCache(1)
    cache.put("x", 1)
    cache.put("y", 2)
    assert cache.get("x") is None
    assert cache.get("y") == 2


def test_invalid_capacity():
    with pytest.raises(ValueError):
        LRUCache(0)
