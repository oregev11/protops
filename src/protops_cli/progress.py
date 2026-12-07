"""A sign of life for slow, silent commands: `protops images push` can take minutes with no output."""

import threading
from contextlib import contextmanager
from typing import TextIO


@contextmanager
def dots(out: TextIO, message: str = "", interval: float = 2.0):
    """Print `message`, then one `.` every `interval` seconds while the block runs, and end the line when it is done.
    A block that finishes within one interval prints nothing at all.

    Example:
        >>> with dots(sys.stdout, "pushing"):
        ...     slow_thing()
        pushing.....
    """
    done = threading.Event()
    printed = False

    def tick():
        nonlocal printed
        while not done.wait(interval):
            if not printed and message:
                out.write(message)
            printed = True
            out.write(".")
            out.flush()

    ticker = threading.Thread(target=tick, daemon=True)
    ticker.start()
    try:
        yield
    finally:
        done.set()
        ticker.join()
        if printed:
            out.write("\n")
