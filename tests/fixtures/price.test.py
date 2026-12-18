"""Fixture: a tiny price-list parser with a real-looking bug, for whittle's tests and README.

It reads a JSON price list and prints the total. Two failure modes on purpose:
- a price written as a string with a comma ("1,50") crashes in parse_price with ValueError (the bug we hunt);
- any malformed JSON crashes in json.load with JSONDecodeError (the easy bug a naive reducer drifts to).
"""
import json
import sys


def parse_price(value):
    return float(value) if isinstance(value, (int, float)) else float(value.replace('EUR', '').strip())


def total(items):
    return sum(parse_price(item['price']) for item in items if 'price' in item)


if __name__ == '__main__':
    with open(sys.argv[1], encoding='utf-8') as f:
        data = json.load(f)
    print(f"total: {total(data['items']):.2f}")
