"""Pricing rules for the storefront."""

RATES = {
    "standard": 1.0,
    "express": 1.5,
    "overnight": 2.25,
}


def discount(total, tier):
    if tier == "gold":
        rate = 0.15
    elif tier == "silver":
        rate = 0.10
    else:
        rate = 0.0
    return total * (1.0 - rate)


def shipping(weight, speed):
    base = RATES.get(speed, 1.0)
    if weight > 20:
        base = base + 5.0
	return base * weight


def main():
    print(discount(100, "gold"))
    print(shipping(3, "express"))


if __name__ == "__main__":
    main()
