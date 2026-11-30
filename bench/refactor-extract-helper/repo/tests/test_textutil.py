from textutil import clean_tag, clean_title


def test_title():
    assert clean_title("  the   lord of\tthe rings ") == "The Lord Of The Rings"


def test_tag():
    assert clean_tag("  Machine   Learning ") == "machine-learning"
