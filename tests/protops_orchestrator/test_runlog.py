"""RunLog: one full log per run in protops-storage, named by the run's handle."""

import logging

from protops_orchestrator.runlog import RunLog, log_key
from protops_storage.local import LocalStorage


def a_run(handle: int = 7) -> str:
    return f"RUN-{handle}"


def test_log_key_names_the_file_by_the_runs_handle():
    assert log_key(a_run(7)) == "runs/RUN-7/log.txt"


def test_collects_protops_records_only_while_attached():
    run_log = RunLog(a_run())
    with run_log.attached():
        logging.getLogger("protops_compute.compute").info("retrying /health")
        logging.getLogger("urllib3.connectionpool").warning("not ours")
    logging.getLogger("protops_compute.compute").info("after detach")

    assert len(run_log.lines) == 1 and "INFO protops_compute.compute: retrying /health" in run_log.lines[0]


def test_attached_restores_the_root_level_and_nests_once():
    root, run_log = logging.getLogger(), RunLog(a_run())
    before = root.level
    with run_log.attached(), run_log.attached():
        assert root.handlers.count(run_log) == 1 and root.getEffectiveLevel() <= logging.INFO
        logging.getLogger("protops_orchestrator.x").info("once")
    assert run_log not in root.handlers and root.level == before
    assert len(run_log.lines) == 1


def test_publishing_again_with_nothing_new_uploads_nothing(tmp_path):
    class Counting(LocalStorage):
        puts = 0

        def put(self, key, data, content_type="x"):
            Counting.puts += 1
            return super().put(key, data, content_type)

    storage, run_log = Counting(str(tmp_path)), RunLog("RUN-7")
    with run_log.attached():
        logging.getLogger("protops_orchestrator.x").info("first")
        uri = run_log.publish(storage)
        assert run_log.publish(storage) == uri and Counting.puts == 1      # nothing new: no second upload
        logging.getLogger("protops_orchestrator.x").info("second")
        assert run_log.publish(storage) == uri and Counting.puts == 2      # a new line: uploaded
    assert "second" in storage.get(uri).decode()


def test_publish_writes_everything_to_one_fixed_key(tmp_path):
    storage, run = LocalStorage(str(tmp_path)), a_run(12)
    run_log = RunLog(run)
    with run_log.attached():
        logging.getLogger("protops_orchestrator.x").info("first")
        first_uri = run_log.publish(storage)
        logging.getLogger("protops_orchestrator.x").warning("second")
        second_uri = run_log.publish(storage)

    assert first_uri == second_uri and second_uri.endswith("runs/RUN-12/log.txt")
    text = storage.get(second_uri).decode()
    assert "INFO protops_orchestrator.x: first" in text and "WARNING protops_orchestrator.x: second" in text
