from tags import add_tag


def test_separate_calls_do_not_share_state():
    assert add_tag("a") == ["a"]
    assert add_tag("b") == ["b"]


def test_existing_list():
    assert add_tag("c", ["x"]) == ["x", "c"]
