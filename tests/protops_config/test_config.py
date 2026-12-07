"""Unit tests for the Credentials & config module."""

import pytest

from protops_config.config import DatabaseConfig, MissingConfigError, StorageConfig


def test_database_config_loads_from_env(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg2://u:p@host/db")
    assert DatabaseConfig.from_env().url == "postgresql+psycopg2://u:p@host/db"


def test_database_config_console_url_is_optional(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg2://u:p@host/db")
    monkeypatch.delenv("CONSOLE_DATABASE_URL", raising=False)
    assert DatabaseConfig.from_env().console_url is None

    monkeypatch.setenv("CONSOLE_DATABASE_URL", "postgresql+psycopg2://c:p@host/db")
    assert DatabaseConfig.from_env().console_url == "postgresql+psycopg2://c:p@host/db"


def test_database_config_missing_var_raises_clear_error(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(MissingConfigError, match="DATABASE_URL"):
        DatabaseConfig.from_env()


def test_storage_config_local_target_loads_from_env(monkeypatch):
    monkeypatch.setenv("STORAGE_TARGET", "local")
    monkeypatch.setenv("STORAGE_LOCAL_PATH", "/data/protops-storage")
    config = StorageConfig.from_env()
    assert config.target == "local"
    assert config.local_path == "/data/protops-storage"
    assert config.s3_bucket is None


def test_storage_config_local_target_missing_path_raises(monkeypatch):
    monkeypatch.setenv("STORAGE_TARGET", "local")
    monkeypatch.delenv("STORAGE_LOCAL_PATH", raising=False)
    with pytest.raises(MissingConfigError, match="STORAGE_LOCAL_PATH"):
        StorageConfig.from_env()


def test_storage_config_s3_target_loads_from_env(monkeypatch):
    monkeypatch.setenv("STORAGE_TARGET", "s3")
    monkeypatch.setenv("STORAGE_S3_BUCKET", "protops-bucket")
    monkeypatch.setenv("STORAGE_S3_REGION", "us-east-1")
    config = StorageConfig.from_env()
    assert config.target == "s3"
    assert config.s3_bucket == "protops-bucket"
    assert config.s3_region == "us-east-1"
    assert config.local_path is None


def test_storage_config_s3_target_region_is_optional(monkeypatch):
    monkeypatch.setenv("STORAGE_TARGET", "s3")
    monkeypatch.setenv("STORAGE_S3_BUCKET", "protops-bucket")
    monkeypatch.delenv("STORAGE_S3_REGION", raising=False)
    config = StorageConfig.from_env()
    assert config.s3_region is None


def test_storage_config_s3_target_missing_bucket_raises(monkeypatch):
    monkeypatch.setenv("STORAGE_TARGET", "s3")
    monkeypatch.delenv("STORAGE_S3_BUCKET", raising=False)
    with pytest.raises(MissingConfigError, match="STORAGE_S3_BUCKET"):
        StorageConfig.from_env()


def test_storage_config_missing_target_raises(monkeypatch):
    monkeypatch.delenv("STORAGE_TARGET", raising=False)
    with pytest.raises(MissingConfigError, match="STORAGE_TARGET"):
        StorageConfig.from_env()


def test_storage_config_invalid_target_raises(monkeypatch):
    monkeypatch.setenv("STORAGE_TARGET", "minio")
    with pytest.raises(MissingConfigError, match="local.*s3|s3.*local"):
        StorageConfig.from_env()


def test_protops_user_is_the_env_value_or_the_os_user(monkeypatch):
    import getpass

    from protops_config.config import protops_user

    monkeypatch.setenv("PROTOPS_USER", "dana")
    assert protops_user() == "dana"
    monkeypatch.delenv("PROTOPS_USER")
    assert protops_user() == getpass.getuser()


def test_storage_config_api_target_needs_the_api_url_and_token(monkeypatch):
    monkeypatch.setenv("STORAGE_TARGET", "api")
    monkeypatch.setenv("PROTOPS_API_URL", "http://api:8000")
    monkeypatch.setenv("PROTOPS_API_TOKEN", "prt1.x.y")
    config = StorageConfig.from_env()
    assert (config.target, config.api_url, config.api_token) == ("api", "http://api:8000", "prt1.x.y")
    assert config.local_path is None and config.s3_bucket is None

    monkeypatch.delenv("PROTOPS_API_TOKEN")
    with pytest.raises(MissingConfigError, match="PROTOPS_API_TOKEN"):
        StorageConfig.from_env()
