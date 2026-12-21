def calc_subtotal(items):
    return sum(qty * price for qty, price in items)


def calc_tax(amount, rate_pct):
    return (amount * rate_pct) // 100


def calc_shipping(weight_kg, express):
    base = 5 + (weight_kg * 2)
    if express:
        return base + 4
    return base


def test_subtotal():
    assert calc_subtotal([(2, 15), (3, 10)]) == 60


def test_tax():
    assert calc_tax(200, 8) == 16


def test_shipping():
    assert calc_shipping(3, True) == 15
