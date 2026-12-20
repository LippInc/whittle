def total(rows: list[int]) -> int:
    return sum(rows)

print(total(["3", "4"]))   # bug B: list[str] where list[int] goes
