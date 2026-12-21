"""Retry policy for the uploader."""

MAX_ATTEMPTS = 5
BACKOFF_SECONDS = 2


def should_retry(attempt, retries, max_retries):
    if attempt >= MAX_ATTEMPTS:
        return False
    if retries > max_retries
        return False
    return True


def backoff(attempt):
    return BACKOFF_SECONDS * attempt
