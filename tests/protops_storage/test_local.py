"""LocalStorage-specific behavior not covered by the shared backend contract."""

import pytest

from protops_storage.local import LocalStorage


def test_put_rejects_a_key_that_escapes_the_storage_root(tmp_path):
    storage = LocalStorage(str(tmp_path / "storage"))
    with pytest.raises(ValueError, match="escapes"):
        storage.put("../../etc/passwd", b"data", "text/plain")


def test_put_returns_a_key_so_another_root_can_read_the_same_file(tmp_path):
    """The API container and the CLI see one store at different paths: a row written
    through one root must be readable through the other."""
    shared = tmp_path / "shared"
    container_view = LocalStorage(str(shared))

    uri = container_view.put("structures/STR-1.pdb", b"HEADER", "chemical/x-pdb")

    assert uri == "structures/STR-1.pdb"  # a key, not this process's absolute path
    host_view = LocalStorage(str(shared))
    assert host_view.get(uri) == b"HEADER"
    assert host_view.url_for(uri) == f"file://{shared / 'structures/STR-1.pdb'}"


def test_an_absolute_uri_written_before_pro100_still_resolves(tmp_path):
    """Rows stored before the change hold the writer's own path; they keep working in place."""
    storage = LocalStorage(str(tmp_path))
    legacy = tmp_path / "runs" / "RUN-1" / "log.txt"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("orchestrator started")

    assert storage.get(str(legacy)) == b"orchestrator started"
    storage.delete(str(legacy))
    assert not legacy.exists()


def test_get_and_delete_reject_a_key_that_escapes_the_storage_root(tmp_path):
    storage = LocalStorage(str(tmp_path / "storage"))
    for call in (storage.get, storage.delete):
        with pytest.raises(ValueError, match="escapes"):
            call("../../etc/passwd")


def test_a_reader_never_sees_a_half_written_object_while_it_is_rewritten(tmp_path):
    """The run log is rewritten every few seconds while `run logs` reads it: a reader must get the old whole
    object or the new whole one, never an emptied file."""
    import threading

    store = LocalStorage(str(tmp_path))
    store.put("runs/RUN-1/log.txt", b"x" * 200_000)
    stop, seen = threading.Event(), []

    def reader():
        while not stop.is_set():
            seen.append(len(store.get("runs/RUN-1/log.txt")))

    thread = threading.Thread(target=reader)
    thread.start()
    for _ in range(300):
        store.put("runs/RUN-1/log.txt", b"y" * 200_000)
    stop.set()
    thread.join()

    assert seen and set(seen) == {200_000}                         # never 0, never partial
    assert [p.name for p in (tmp_path / "runs/RUN-1").iterdir()] == ["log.txt"]   # no scratch files left behind


def test_a_failed_write_leaves_the_old_object_and_no_scratch_file(tmp_path, monkeypatch):
    store = LocalStorage(str(tmp_path))
    store.put("k", b"old")
    monkeypatch.setattr("os.replace", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        store.put("k", b"new")
    monkeypatch.undo()
    assert store.get("k") == b"old" and [p.name for p in tmp_path.iterdir()] == ["k"]
