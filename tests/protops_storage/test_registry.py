"""get_storage() dispatch — StorageConfig -> the right backend, by name."""

from protops_config.config import StorageConfig
from protops_storage import StorageBackend, get_storage
from protops_storage.local import LocalStorage


def test_get_storage_dispatches_local_target(tmp_path):
    config = StorageConfig(target="local", local_path=str(tmp_path / "storage"))
    backend = get_storage(config)
    assert isinstance(backend, LocalStorage)
    assert isinstance(backend, StorageBackend)


def test_get_storage_reads_config_from_env_by_default(monkeypatch, tmp_path):
    monkeypatch.setenv("STORAGE_TARGET", "local")
    monkeypatch.setenv("STORAGE_LOCAL_PATH", str(tmp_path / "storage"))
    backend = get_storage()
    assert isinstance(backend, LocalStorage)
