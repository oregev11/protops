"""AWS S3 StorageBackend target — the remote/cloud target.

No MinIO or other self-hosted S3-compatible service is ever used
— AWS S3 only.
"""

from urllib.parse import urlparse

import boto3
from botocore.exceptions import ClientError

from protops_storage.backend import StorageObjectNotFoundError
from protops_storage.registry import register_backend


def _parse_uri(storage_uri: str) -> tuple[str, str]:
    parsed = urlparse(storage_uri)
    if parsed.scheme != "s3":
        raise ValueError(f"not an s3:// storage_uri: {storage_uri!r}")
    return parsed.netloc, parsed.path.lstrip("/")


class S3Storage:
    def __init__(self, bucket: str, region: str | None = None):
        self._bucket = bucket
        self._client = boto3.client("s3", region_name=region)

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        self._client.put_object(Bucket=self._bucket, Key=key, Body=data, ContentType=content_type)
        return f"s3://{self._bucket}/{key}"

    def get(self, storage_uri: str) -> bytes:
        bucket, key = _parse_uri(storage_uri)
        try:
            response = self._client.get_object(Bucket=bucket, Key=key)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in ("NoSuchKey", "404"):
                raise StorageObjectNotFoundError(storage_uri) from exc
            raise
        return response["Body"].read()

    def delete(self, storage_uri: str) -> None:
        bucket, key = _parse_uri(storage_uri)
        self._client.delete_object(Bucket=bucket, Key=key)

    def url_for(self, storage_uri: str) -> str:
        bucket, key = _parse_uri(storage_uri)
        return self._client.generate_presigned_url(
            "get_object", Params={"Bucket": bucket, "Key": key}, ExpiresIn=3600
        )


register_backend("s3", lambda config: S3Storage(config.s3_bucket, config.s3_region))
