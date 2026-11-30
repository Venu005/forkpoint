from convert import c_to_f, f_to_c


def test_freezing():
    assert c_to_f(0) == 32


def test_boiling():
    assert c_to_f(100) == 212


def test_round_trip():
    assert round(f_to_c(c_to_f(37)), 6) == 37
