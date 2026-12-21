def apply_flat_rate(subtotal, percent):
    cut = (subtotal * percent) // 100
    return max(0, subtotal - cut)


def apply_loyalty_cap(total, cap):
    if total > cap:
        return cap
    return total


def compute_bundle(prices):
    gross = sum(prices)
    if len(prices) >= 2:
        return gross - 5
    return gross


def test_flat_rate():
    assert apply_flat_rate(200, 10) == 180


def test_tax_zero():
    assert apply_flat_rate(150, 0) == 150


def test_discount():
    assert apply_flat_rate(100, 15) == 85


def test_bundle_discount():
    cart = [40, 50]
    actual = compute_bundle(cart)
    assert actual == 80


def test_loyalty_cap():
    assert apply_loyalty_cap(120, 95) == 95
