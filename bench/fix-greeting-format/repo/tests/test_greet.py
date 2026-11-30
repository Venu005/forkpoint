from greet import greet


def test_name():
    assert greet("Ada") == "Hello, Ada!"


def test_default():
    assert greet() == "Hello, friend!"


def test_whitespace_name():
    assert greet("   ") == "Hello, friend!"
