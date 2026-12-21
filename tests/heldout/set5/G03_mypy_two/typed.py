def total(prices: list[int]) -> int:
    bad: int = "12 EUR"
    return sum(prices) + bad


def label(index: int) -> str:
    return index