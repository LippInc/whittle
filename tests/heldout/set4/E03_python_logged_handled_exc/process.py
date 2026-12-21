import logging
import sys
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(levelname)s:%(name)s:%(message)s")
log = logging.getLogger("ledger")


def load_cache() -> None:
    raise FileNotFoundError("cache.idx missing")


def process(path: str) -> None:
    lines = [ln.strip() for ln in Path(path).read_text(encoding="utf-8").splitlines()]
    if "use_cache" in lines:
        try:
            load_cache()
        except FileNotFoundError:
            log.exception("cache lookup failed, falling back to full scan")

    if "bad_amount" in lines:
        raise ValueError("negative ledger entry")

    if "bad_currency" in lines:
        raise LookupError("unknown currency code")

    print(f"processed {len(lines)} lines")


if __name__ == "__main__":
    process(sys.argv[1])
