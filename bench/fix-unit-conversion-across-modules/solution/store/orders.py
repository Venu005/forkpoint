from store.inventory import weight_of
from store.shipping import shipping_cost


def order_weight(lines: dict[str, int]) -> float:
    """Total weight of an order (sku -> quantity), in kilograms."""
    return sum(weight_of(sku) * qty for sku, qty in lines.items()) / 1000


def order_shipping(lines: dict[str, int]) -> float:
    return shipping_cost(order_weight(lines))
