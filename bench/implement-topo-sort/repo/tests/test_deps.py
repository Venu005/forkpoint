import pytest

from deps import CycleError, build_order


def test_simple_chain():
    assert build_order({"deploy": ["test"], "test": ["build"]}) == ["build", "test", "deploy"]


def test_alphabetical_tie_break():
    deps = {"app": ["lib", "assets"], "lib": ["core"], "assets": []}
    assert build_order(deps) == ["assets", "core", "lib", "app"]


def test_independent_tasks():
    assert build_order({"b": [], "a": [], "c": []}) == ["a", "b", "c"]


def test_cycle():
    with pytest.raises(CycleError) as info:
        build_order({"a": ["b"], "b": ["c"], "c": ["a"], "d": []})
    cycle = info.value.cycle
    assert cycle[0] == cycle[-1]
    assert set(cycle) == {"a", "b", "c"}


def test_self_dependency():
    with pytest.raises(CycleError):
        build_order({"a": ["a"]})
