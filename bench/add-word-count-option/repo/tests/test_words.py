from words import count_words


def test_default_keeps_punctuation():
    assert count_words("Hi hi, HI") == {"hi": 2, "hi,": 1}


def test_ignore_punctuation():
    assert count_words("Hi, hi! hello.", ignore_punctuation=True) == {"hi": 2, "hello": 1}


def test_only_punctuation_tokens_are_dropped():
    assert count_words("wait - what?", ignore_punctuation=True) == {"wait": 1, "what": 1}
