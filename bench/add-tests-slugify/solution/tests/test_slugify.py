from slugify import slugify


def test_lower_case():
    assert slugify("Hello World") == "hello-world"


def test_punctuation_dropped():
    assert slugify("Hello, World!") == "hello-world"


def test_runs_of_spaces_and_dashes():
    assert slugify("a  -  b") == "a-b"


def test_trimmed():
    assert slugify("  -hi-  ") == "hi"
