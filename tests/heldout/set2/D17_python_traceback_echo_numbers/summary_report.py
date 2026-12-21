def normalize_tag(raw):
    cleaned = raw.strip().lower()
    if not cleaned:
        return "default"
    return cleaned.replace(" ", "_")


def sum_positive(items):
    total = 0
    for val in items:
        if val > 0:
            total += val
    return total


def format_percent(part, whole):
    if whole <= 0:
        return "0%"
    pct = (part * 100) // whole
    return f"{pct}%"


tag = normalize_tag("  North Region ")
counts = [15, -4, 25, 0, 10]
active_total = sum_positive(counts)
ratio_label = format_percent(active_total, 200)

headline = "Batch 2026 [" + tag.upper() + " / " + ratio_label + "]: " + (active_total + 100) + " records"
print(headline)
