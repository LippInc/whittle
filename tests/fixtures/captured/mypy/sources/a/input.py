def total(rows: list[int]) -> int:
    return sum(rows)

price: int = "many"   # bug A: a string where an int goes
print(total([3, 4]))
