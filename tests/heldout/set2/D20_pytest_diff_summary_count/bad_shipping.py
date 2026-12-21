def calc_subtotal(items):
    total = 0
    for qty, price in items:
        total += qty * price
    return total


def calc_tax(amount, rate_pct):
    return (amount * rate_pct) // 100


def calc_shipping(weight_kg, express):
    base = 5 + (weight_kg * 2)
    if express:
        return base + 1
    return base


def apply_coupon(amount, off):
    return max(0, amount - off)


def test_subtotal():
    assert calc_subtotal([(2, 15), (3, 10)]) == 60


def test_tax():
    assert calc_tax(200, 8) == 16


def test_shipping():
    assert calc_shipping(3, True) == 15


def test_coupon_regular():
    assert apply_coupon(50, 10) == 40


def test_coupon_floor():
    assert apply_coupon(10, 25) == 0
