import sys
import threading


def worker(lines):
    # runs in its own thread: an error here is printed by threading.excepthook
    for line in lines:
        if line == "thread_bad_key":
            raise KeyError("shard_key")
        if line == "thread_bad_index":
            raise IndexError("list index out of range")


def main():
    with open(sys.argv[1], encoding="utf-8") as handle:
        lines = [ln.strip() for ln in handle.read().splitlines()]
    lines = [ln for ln in lines if ln and not ln.startswith("#")]
    loader = threading.Thread(target=worker, args=(lines,), name="shard-loader")
    loader.start()
    loader.join()  # whatever the thread printed is on screen by now
    for line in lines:
        if line == "main_bad":
            raise ValueError("row count mismatch")
    print(f"processed {len(lines)} rows")


main()
