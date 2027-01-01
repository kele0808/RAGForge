"""Read only an approved S3 object version, with a bounded response body."""

from contextlib import closing
from hashlib import sha256
from pathlib import Path
from typing import Protocol

from rag.ingest.formats import InvalidDocument
from rag.ingest.parser import file_limit, valid_upload_name
from rag.store.jobs import ApprovedSource


class VersionStore(Protocol):
    def get_object(self, *, Bucket: str, Key: str, VersionId: str) -> dict: ...


class StorageUnavailable(Exception):
    """Dependency failed before any paid work. Resume only after lease expiry."""


def read_version(storage: VersionStore, record: ApprovedSource) -> bytes:
    try:
        return _read(storage, record)
    except InvalidDocument:
        raise
    except Exception:
        raise StorageUnavailable from None


def _read(storage: VersionStore, record: ApprovedSource) -> bytes:
    if not valid_upload_name(record.source) or record.version_id.strip().lower() in {
        "",
        "null",
    }:
        raise InvalidDocument("Invalid registration")
    budget = file_limit(Path(record.source).suffix.lower())
    response = storage.get_object(
        Bucket=record.bucket, Key=record.object_key, VersionId=record.version_id
    )
    with closing(response["Body"]) as body:
        length = response.get("ContentLength")
        if (
            response.get("VersionId") != record.version_id
            or type(length) is not int
            or not 0 < length <= budget
        ):
            raise InvalidDocument("Invalid object version or length")
        raw = body.read(budget + 1)
    if len(raw) != length or sha256(raw).hexdigest() != record.raw_digest:
        raise InvalidDocument("Source verification failed")
    return raw


def open_store():
    """Keep the SDK optional for API deployments. Close its HTTP pool on exit."""
    import boto3
    from botocore.config import Config

    config = Config(
        connect_timeout=5, read_timeout=15, retries={"total_max_attempts": 1}
    )
    return closing(boto3.client("s3", config=config))
