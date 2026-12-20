def total(rows):
    acc = 0
    for r in rows:
        acc += int(r)
    return acc


# the same lint error,
# three lines lower,
# in another folder
print("total:", totals)   # bug A: totals does not exist
