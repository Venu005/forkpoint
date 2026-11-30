import pytest

from stack import Stack


def test_push_pop_order():
    s = Stack()
    s.push(1)
    s.push(2)
    assert s.pop() == 2
    assert s.pop() == 1


def test_peek_does_not_remove():
    s = Stack()
    s.push("a")
    assert s.peek() == "a"
    assert len(s) == 1


def test_empty():
    s = Stack()
    assert s.is_empty()
    with pytest.raises(IndexError, match="pop from empty stack"):
        s.pop()
    with pytest.raises(IndexError, match="peek at empty stack"):
        s.peek()


def test_instances_are_independent():
    a, b = Stack(), Stack()
    a.push(1)
    assert b.is_empty()
