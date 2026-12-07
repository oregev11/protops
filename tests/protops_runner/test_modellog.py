"""ModelLogPump: a model's output, re-uploaded to one storage key until it stops."""

import threading

from protops_runner.modellog import ModelLogPump, model_log_key
from protops_storage.local import LocalStorage


def test_the_pump_keeps_the_whole_output_and_a_final_upload(tmp_path):
    storage, more = LocalStorage(str(tmp_path)), threading.Event()

    def lines():
        yield "2026-10-08T10:00:00Z starting"
        more.wait(2)
        yield "2026-10-08T10:00:01Z Traceback (most recent call last):"

    pump = ModelLogPump(lines, storage, "runs/RUN-7/SHD-1.model.log", flush_s=60)
    uri = pump.start()
    assert storage.get(uri) == b""   # there from the start, so readers find it
    more.set()
    pump.stop()

    assert storage.get(uri).decode().splitlines() == ["2026-10-08T10:00:00Z starting",
                                                      "2026-10-08T10:00:01Z Traceback (most recent call last):"]


def test_only_the_last_lines_of_a_chatty_model_are_kept(tmp_path):
    storage = LocalStorage(str(tmp_path))
    pump = ModelLogPump(lambda: (f"line {n}" for n in range(10)), storage, "k.log", flush_s=60, max_lines=3)
    pump.start()
    pump.stop()
    assert storage.get("k.log").decode().splitlines() == ["line 7", "line 8", "line 9"]


def test_the_model_log_sits_next_to_the_run_log_named_by_readable_ids():
    assert model_log_key("RUN-7", "SHD-1") == "runs/RUN-7/SHD-1.model.log"
