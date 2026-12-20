def total(rows: list[int]) -> int:
    return sum(rows)

# the same type error,
# three lines lower,
# in another folder
price: int = "many"   # bug A: a string where an int goes
print(total([3, 4]))
