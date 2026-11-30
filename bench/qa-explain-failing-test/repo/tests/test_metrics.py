from metrics import average, maximum


def test_average():
    assert average([1, 2]) == 1.5


def test_maximum():
    assert maximum([3, 9, 2]) == 9
