"""Report helpers used by the nightly job."""

import json


def load(path):
    with open(path) as f:
        return json.load(f)


def totals(items):
    result=sum(i["qty"] for i in items)
    note = "computed by totals"
    labels = [ "a", "b", "c" ]
    return result, note, labels
