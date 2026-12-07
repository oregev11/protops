"""Durations typed on the command line: `90`, `90s`, `30m`, `2h` (`run wait --timeout`,
`runner run --wait`), and shown back (`format_duration`). In protops-core so the CLI, the runner and the
server read them the same way."""

import re

_DURATION = re.compile(r"^(\d+)([smh]?)$")


def parse_duration(text: str) -> int:
    """Seconds in `90`, `90s`, `30m` or `2h`; `ValueError` otherwise.

    Example:
        >>> parse_duration("30m"), parse_duration("2h"), parse_duration("45")
        (1800, 7200, 45)
    """
    match = _DURATION.match(text.strip())
    if match is None:
        raise ValueError(f"bad duration {text!r}: expected a number with s, m or h (30m, 2h)")
    return int(match[1]) * {"": 1, "s": 1, "m": 60, "h": 3600}[match[2]]


def format_duration(seconds: float) -> str:
    """`372` → `'6m 12s'`; `3725` → `'1h 02m 05s'`; under a minute → `'59s'`, under a second → `'<1s'`."""
    if 0 < seconds < 1:
        return "<1s"   # a sub-second run is not "0s"
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m {s:02d}s"
    if m:
        return f"{m}m {s:02d}s"
    return f"{s}s"
