import csv
import sys
import unittest
from pathlib import Path

ORDERS = Path(sys.argv[1])


def total_for(region):
    with ORDERS.open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    return sum(float(r["amount"]) for r in rows if r["region"] == region)


class OrderTotals(unittest.TestCase):
    def test_north_total(self):
        self.assertEqual(total_for("north"), 250.0)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
