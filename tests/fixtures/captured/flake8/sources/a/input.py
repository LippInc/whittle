def total(rows):
    acc = 0
    for r in rows:
        acc += int(r)
    return acc


print("total:", totals)   # bug A: totals does not exist
