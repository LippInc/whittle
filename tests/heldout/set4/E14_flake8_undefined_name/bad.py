def pack(items):
    return sorted(items, key=wieght)


def total(rows):
    return sum(quantty for r in rows)


print(pack([3, 1, 2]), total([1, 2]))
