import httpx
import pytest
from hf_xet import XetAuthenticationError, XetObjectNotFoundError

from backend.services import saved_papers_bucket_service
from backend.services.paper_bucket_service import PaperBucketError
from backend.services.saved_papers_bucket_service import SavedPapersBucket

CLIENT_ERRORS = [
    XetAuthenticationError("token refresh failed"),
    XetObjectNotFoundError("missing xorb"),
    httpx.ConnectError("connection reset"),
    RuntimeError("upload failed"),
]


class FailingHfApi:
    def __init__(self, error):
        self.error = error

    def create_bucket(self, *_args, **_kwargs):
        raise self.error

    def list_bucket_tree(self, *_args, **_kwargs):
        raise self.error

    def batch_bucket_files(self, *_args, **_kwargs):
        raise self.error


def _bucket(monkeypatch, error):
    monkeypatch.setattr(
        saved_papers_bucket_service, "HfApi", lambda token: FailingHfApi(error)
    )
    return SavedPapersBucket(token="token", username="alice")


@pytest.mark.parametrize("error", CLIENT_ERRORS)
def test_hub_client_errors_become_bucket_errors(monkeypatch, error):
    bucket = _bucket(monkeypatch, error)

    operations = [
        lambda: bucket.initialize(lambda: []),
        bucket.list,
        lambda: bucket.add(42, title="Paper", arxiv_id=None, source_url=None),
        lambda: bucket.remove(42),
    ]
    for operation in operations:
        with pytest.raises(PaperBucketError) as raised:
            operation()
        assert raised.value.__cause__ is error
        assert raised.value.authorization_required is False
