import string
from collections import Counter


def count_words(text: str, ignore_punctuation: bool = False) -> dict[str, int]:
    """Count lower-cased words split on whitespace.

    With ``ignore_punctuation=True``, punctuation around words is ignored, so
    "hi," and "hi!" both count as "hi".
    """
    words = text.lower().split()
    if ignore_punctuation:
        words = [w.strip(string.punctuation) for w in words]
        words = [w for w in words if w]
    return dict(Counter(words))
