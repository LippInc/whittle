default_rate = 0.10
max_retries = 5


def compute_total(amount):
    base = amount * default_rate
    return base + rounding_adjustment


def compute_tax(amount):
    base = amount * legacy_rate
    return base * (1 + vat_bonus)
