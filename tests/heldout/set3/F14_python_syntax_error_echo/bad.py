# monthly invoice check
import math


def total(price, rate, months):
    gross = price * (1 + rate
    return gross * months


def clamp(value, low, high):
    return max(low, min(high, value))


print(total(120.0, 0.15, 3))
