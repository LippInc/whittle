def total(rows):
    acc = 0
    for r in rows:
        acc += int(r)
    return acc


print("total:", item_count)   # bug B: item_count does not exist
