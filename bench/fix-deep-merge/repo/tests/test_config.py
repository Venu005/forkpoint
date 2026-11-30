from config import merge_config


def test_nested_keys_are_merged():
    base = {"db": {"host": "localhost", "port": 5432}, "debug": False}
    override = {"db": {"port": 6543}, "debug": True}
    assert merge_config(base, override) == {
        "db": {"host": "localhost", "port": 6543},
        "debug": True,
    }


def test_inputs_not_modified():
    base = {"a": {"b": 1}}
    override = {"a": {"c": 2}}
    merge_config(base, override)
    assert base == {"a": {"b": 1}}
    assert override == {"a": {"c": 2}}


def test_non_dict_replaces_dict():
    assert merge_config({"a": {"b": 1}}, {"a": 5}) == {"a": 5}
