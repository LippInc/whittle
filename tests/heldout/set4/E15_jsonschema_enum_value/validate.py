import sys

from jsonschema import Draft202012Validator

schema = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "unit": {"enum": ["kg", "lb"]},
            "qty": {"type": "integer", "minimum": 1},
        },
        "required": ["unit", "qty"],
    },
}

with open(sys.argv[1], encoding="utf-8") as handle:
    import json
    data = json.load(handle)

Draft202012Validator(schema).validate(data)
print("valid", len(data), "entries")
