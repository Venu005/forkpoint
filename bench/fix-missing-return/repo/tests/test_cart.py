from cart import total_price


def test_total():
    items = [{"price": 2.5, "quantity": 4}, {"price": 0.99}]
    assert total_price(items) == 10.99


def test_empty():
    assert total_price([]) == 0
