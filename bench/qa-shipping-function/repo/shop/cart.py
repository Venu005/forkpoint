from shop.pricing import shipping_cost


def checkout_total(subtotal: float, weight_kg: float) -> float:
    return round(subtotal + shipping_cost(weight_kg), 2)
