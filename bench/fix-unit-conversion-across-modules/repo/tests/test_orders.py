from store.orders import order_shipping


def test_light_order():
    assert order_shipping({"book": 2}) == 4.0          # 0.9 kg


def test_heavier_order():
    assert order_shipping({"lamp": 1, "mug": 1}) == 7.0  # 2.45 kg -> 2 extra kg


def test_exact_kilograms():
    assert order_shipping({"mug": 2, "book": 2, "lamp": 0}) == 5.5  # 1.6 kg
