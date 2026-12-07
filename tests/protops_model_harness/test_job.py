"""Job: cursor paging and done/error semantics, no HTTP."""

import threading

import pytest

from protops_model_harness.job import Job

from .mock_adapter import ScoreLengthAdapter, records, wait_until


def run_to_end(adapter, n: int) -> Job:
    job = Job(total_expected=n)
    job.run(adapter.score, records(n), {})
    return job


def test_pages_through_all_items_by_cursor():
    job = run_to_end(ScoreLengthAdapter(), 5)

    first = job.page(0, limit=2)
    assert [r.item_id for r in first.items] == ["s0", "s1"]
    assert first.next_cursor == "2"
    assert not first.done

    second = job.page(2, limit=10)
    assert [r.item_id for r in second.items] == ["s2", "s3", "s4"]
    assert second.done
    assert (second.produced_count, second.total_expected) == (5, 5)


def test_not_done_while_adapter_still_running():
    adapter = ScoreLengthAdapter(hold_after=2)
    job = Job(total_expected=None)
    worker = threading.Thread(target=job.run, args=(adapter.score, records(4), {}))
    worker.start()
    try:
        wait_until(lambda: job.page(0, 10).produced_count == 2)
        page = job.page(0, 10)
        assert page.produced_count == 2 and not page.done
    finally:
        adapter.gate.set()
        worker.join()
    assert job.page(2, 10).done


def test_adapter_failure_keeps_produced_items_and_records_error():
    job = run_to_end(ScoreLengthAdapter(fail_after=2), 5)

    page = job.page(0, 10)
    assert [r.item_id for r in page.items] == ["s0", "s1"]
    assert not page.done  # a failed run is never done, even when fully paged out
    assert not job.page(2, 10).done
    assert job.failed and job.error == "RuntimeError: boom"


@pytest.mark.parametrize("cursor", [-1, 6])
def test_rejects_out_of_range_cursor(cursor):
    job = run_to_end(ScoreLengthAdapter(), 5)
    with pytest.raises(ValueError):
        job.page(cursor, 10)


def test_polling_frees_acknowledged_items():
    job = run_to_end(ScoreLengthAdapter(), 5)
    job.page(3, 10)

    assert job.buffered == 2  # s0..s2 handed over and freed
    page = job.page(3, 10)  # same cursor again: still served
    assert [r.item_id for r in page.items] == ["s3", "s4"]
    assert page.produced_count == 5
    with pytest.raises(ValueError):
        job.page(2, 10)


def test_base_exception_in_adapter_is_a_failure_not_done():
    class ExitsEarly:
        def load(self): ...

        def run_batch(self, items, params):
            yield items[0]
            raise SystemExit(3)

    job = Job(total_expected=2)
    job.run(ExitsEarly().run_batch, records(2), {})
    assert job.error == "SystemExit: 3"


def test_non_record_output_is_a_clear_run_error():
    class YieldsDicts:
        def load(self): ...

        def run_batch(self, items, params):
            yield {"sequence": "MK"}

    job = Job(total_expected=1)
    job.run(YieldsDicts().run_batch, records(1), {})
    assert job.error == "TypeError: run_batch yielded dict, expected SequenceRecord"  # names the task method
    assert job.page(0, 10).produced_count == 0
