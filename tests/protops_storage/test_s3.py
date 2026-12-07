"""S3Storage-specific behavior not covered by the shared backend contract."""

import boto3
import pytest
from moto import mock_aws

from protops_storage.backend import StorageObjectNotFoundError
from protops_storage.s3 import S3Storage


@pytest.fixture
def s3_storage(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="protops-test-bucket")
        yield S3Storage("protops-test-bucket", region="us-east-1")


def test_put_returns_an_s3_uri(s3_storage):
    uri = s3_storage.put("structures/abc.pdb", b"data", "chemical/x-pdb")
    assert uri == "s3://protops-test-bucket/structures/abc.pdb"


def test_get_missing_key_raises_storage_object_not_found_error(s3_storage):
    with pytest.raises(StorageObjectNotFoundError):
        s3_storage.get("s3://protops-test-bucket/does/not/exist.pdb")
