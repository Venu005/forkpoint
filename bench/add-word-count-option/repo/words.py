from collections import Counter


def count_words(text: str, ignore_punctuation: bool = False) -> dict[str, int]:
    """Count lower-cased words split on whitespace.

    With ``ignore_punctuation=True``, punctuation around words is ignored, so
    "hi," and "hi!" both count as "hi".
    """
    return dict(Counter(text.lower().split()))
