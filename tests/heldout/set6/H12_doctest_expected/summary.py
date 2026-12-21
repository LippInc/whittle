def summarize(text):
    words = text.split()
    joined = ", ".join(words)
    shown = joined[:10]
    return f"{shown} ({len(words)} words)"
