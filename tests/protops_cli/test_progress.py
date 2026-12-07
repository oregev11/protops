"""`dots`: a slow block shows it is alive, a fast one stays silent."""

import io
import time

from protops_cli.progress import dots


def test_a_slow_block_prints_its_message_and_dots_then_ends_the_line():
    out = io.StringIO()
    with dots(out, "pushing", interval=0.01):
        time.sleep(0.1)
    text = out.getvalue()
    assert text.startswith("pushing.") and text.endswith(".\n") and text.count("\n") == 1


def test_a_fast_block_prints_nothing():
    out = io.StringIO()
    with dots(out, "pushing", interval=5):
        pass
    assert out.getvalue() == ""


def test_the_line_is_ended_when_the_block_fails():
    out = io.StringIO()
    try:
        with dots(out, "x", interval=0.01):
            time.sleep(0.05)
            raise ValueError
    except ValueError:
        pass
    assert out.getvalue().endswith("\n")
