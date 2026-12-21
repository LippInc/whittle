import os
import sys


def pack(items):
    return sorted(items, key=wieght)


def total(rows):
    return sum(amunt for amunt in rows)


print(pack([3, 1, 2]), total([1, 2]))
