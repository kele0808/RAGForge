"""Real SDK serialization and bounded streaming without a network request."""

from hashlib import sha256
from io import BytesIO

import pytest

from rag.store.jobs import ApprovedSource


def test_versioned_read_and_close(monkeypatch):
    boto3 = pytest.importorskip("boto3")
    from botocore.response import StreamingBody
    from botocore.stub import Stubber

    from rag.ingest.object_source import open_store, read_version

    client = boto3.client(
        "s3",
        region_name="us-east-1",
        aws_access_key_id="fake",
        aws_secret_access_key="fake",
    )
    stream = BytesIO(b"text")
    monkeypatch.setattr(boto3, "client", lambda *a, **kw: client)
    record = ApprovedSource(
        "archive", "k", "v1", "x.md", sha256(b"text").hexdigest(), "unused"
    )
    with Stubber(client) as stub, open_store() as store:
        stub.add_response(
            "get_object",
            {"Body": StreamingBody(stream, 4), "ContentLength": 4, "VersionId": "v1"},
            {"Bucket": "archive", "Key": "k", "VersionId": "v1"},
        )
        assert read_version(store, record) == b"text"
        assert stream.closed
        stub.assert_no_pending_responses()
