from text import is_palindrome


def test_simple():
    assert is_palindrome("level")


def test_case():
    assert is_palindrome("Racecar")


def test_sentence():
    assert is_palindrome("A man, a plan, a canal: Panama")


def test_not_palindrome():
    assert not is_palindrome("hello")


def test_empty():
    assert is_palindrome("")
