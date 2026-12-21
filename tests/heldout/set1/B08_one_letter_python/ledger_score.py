def adjust_margin(value, limit):
    if value > limit:
        return limit
    if value < 0:
        return 0
    return value


def compute_ledger_score():
    w = 14
    z = 22
    m = 31

    first_leg = (
        10
        + w
    )
    second_leg = (
        20
        + z
    )
    third_leg = (
        30
        + m
    )

    subtotal = first_leg + second_leg + third_leg
    capped = adjust_margin(subtotal, 120)

    carry_w = (
        capped
        + w
    )
    carry_z = (
        carry_w
        + z
    )
    carry_m = (
        carry_z
        + m
    )

    missing_term = (
        1
        + q
    )
    return carry_m - missing_term


if __name__ == "__main__":
    print(compute_ledger_score())
