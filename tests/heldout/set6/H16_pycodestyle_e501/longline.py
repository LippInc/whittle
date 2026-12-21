"""Storefront receipt formatting helpers."""

HEADER = "STORE RECEIPT"
FOOTER = "THANK YOU"


def line_for(label, amount):
    # build a single receipt row with a fixed-width label column
    row = label.ljust(12) + "|" + str(amount).rjust(6) + " EUR " + "paid in full!!!!"
    return row


def total(a, b):
    return a + b


total_offset=1
