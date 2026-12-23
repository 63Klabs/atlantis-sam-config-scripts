"""Tests for the download cap and timeouts in cli/lib/gh_utils.py.

``requests.get`` is patched in ``lib.gh_utils`` with a fake response that has
``headers``, ``iter_content``, ``raise_for_status``, and ``close``. No network,
AWS, or git process is used.

Feature: create-repo-py-zip-source-hardening
"""

import os
import sys
import tempfile
from unittest.mock import MagicMock, patch

import pytest
import requests
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

# Add cli/ to path so lib.gh_utils resolves its ``lib.logger`` import
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'cli'))

from lib.gh_utils import (  # noqa: E402
    REQUEST_TIMEOUT_SECONDS,
    DownloadSizeExceededError,
    GitHubUtils,
)

URL = "https://u:p@github.com/acme/secret-repo/archive/refs/heads/main.zip?token=SECRET"
MAX_BYTES = 100


class FakeResponse:
    """Stand-in for a streamed ``requests`` response."""

    def __init__(self, chunks=(), headers=None):
        self.headers = headers if headers is not None else {}
        self._chunks = list(chunks)
        self.iter_content = MagicMock(side_effect=self._iter_content)
        self.raise_for_status = MagicMock()
        self.close = MagicMock()

    def _iter_content(self, chunk_size=1):
        for chunk in self._chunks:
            yield chunk


def _chunks_of(total, size=30):
    """Split ``total`` bytes of data into chunks of at most ``size`` bytes."""
    data = b'x' * total
    return [data[i:i + size] for i in range(0, total, size)]


@pytest.fixture
def temp_dir(tmp_path, monkeypatch):
    """Point the temp directory at an empty directory so leftovers are visible."""
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path))
    return tmp_path


class TestTimeouts:
    """Both requests.get calls pass the (connect, read) timeout."""

    def test_timeout_constant_value(self):
        assert REQUEST_TIMEOUT_SECONDS == (10, 60)

    def test_download_zip_from_url_passes_timeout(self, tmp_path):
        response = FakeResponse([b'abc'])
        with patch('lib.gh_utils.requests.get', return_value=response) as mock_get:
            GitHubUtils.download_zip_from_url(URL, str(tmp_path / 'a.zip'))
        assert mock_get.call_args.kwargs['timeout'] == (10, 60)

    def test_get_latest_release_passes_timeout(self):
        response = MagicMock()
        response.json.return_value = {'tag_name': 'v1.2.3'}
        with patch('lib.gh_utils.requests.get', return_value=response) as mock_get:
            tag = GitHubUtils.get_latest_release('acme', 'app')
        assert tag == 'v1.2.3'
        assert mock_get.call_args.kwargs['timeout'] == (10, 60)


class TestNoCap:
    """With max_bytes=None the body is written as served."""

    def test_body_written_as_served_and_path_returned(self, tmp_path):
        zip_path = tmp_path / 'a.zip'
        body = [b'PK\x03\x04', b'\x00\xff' * 5000]
        response = FakeResponse(body, headers={'Content-Length': '999999999'})
        with patch('lib.gh_utils.requests.get', return_value=response):
            result = GitHubUtils.download_zip_from_url(URL, str(zip_path))
        assert result == str(zip_path)
        assert zip_path.read_bytes() == b''.join(body)
        response.close.assert_called_once()

    def test_temp_file_created_when_no_path_given(self, temp_dir):
        response = FakeResponse([b'abc'])
        with patch('lib.gh_utils.requests.get', return_value=response):
            result = GitHubUtils.download_zip_from_url(URL)
        assert os.path.dirname(result) == str(temp_dir)
        assert result.endswith('.zip')
        with open(result, 'rb') as f:
            assert f.read() == b'abc'


class TestContentLengthOverCap:
    """A declared length over the cap is rejected before any body is read."""

    def test_caller_path_raises_before_iter_content_and_leaves_no_file(self, tmp_path):
        zip_path = tmp_path / 'a.zip'
        response = FakeResponse([b'x'], headers={'Content-Length': str(MAX_BYTES + 1)})
        with patch('lib.gh_utils.requests.get', return_value=response):
            with pytest.raises(DownloadSizeExceededError):
                GitHubUtils.download_zip_from_url(URL, str(zip_path), max_bytes=MAX_BYTES)
        response.iter_content.assert_not_called()
        assert not zip_path.exists()
        response.close.assert_called_once()

    def test_temp_file_raises_before_iter_content_and_leaves_no_file(self, temp_dir):
        response = FakeResponse([b'x'], headers={'Content-Length': str(MAX_BYTES + 1)})
        with patch('lib.gh_utils.requests.get', return_value=response):
            with pytest.raises(DownloadSizeExceededError):
                GitHubUtils.download_zip_from_url(URL, max_bytes=MAX_BYTES)
        response.iter_content.assert_not_called()
        assert list(temp_dir.iterdir()) == []

    def test_declared_length_at_cap_is_accepted(self, tmp_path):
        zip_path = tmp_path / 'a.zip'
        response = FakeResponse(_chunks_of(MAX_BYTES), headers={'Content-Length': str(MAX_BYTES)})
        with patch('lib.gh_utils.requests.get', return_value=response):
            GitHubUtils.download_zip_from_url(URL, str(zip_path), max_bytes=MAX_BYTES)
        assert zip_path.stat().st_size == MAX_BYTES


class TestCountingFallback:
    """A missing or unparsable Content-Length falls back to counting bytes."""

    @pytest.mark.parametrize('headers', [{}, {'Content-Length': 'abc'}])
    def test_over_cap_body_raises_when_length_unusable(self, tmp_path, headers):
        zip_path = tmp_path / 'a.zip'
        response = FakeResponse(_chunks_of(MAX_BYTES + 1), headers=headers)
        with patch('lib.gh_utils.requests.get', return_value=response):
            with pytest.raises(DownloadSizeExceededError):
                GitHubUtils.download_zip_from_url(URL, str(zip_path), max_bytes=MAX_BYTES)
        response.iter_content.assert_called_once()
        assert not zip_path.exists()

    @pytest.mark.parametrize('headers', [{}, {'Content-Length': 'abc'}])
    def test_within_cap_body_succeeds_when_length_unusable(self, tmp_path, headers):
        zip_path = tmp_path / 'a.zip'
        response = FakeResponse(_chunks_of(MAX_BYTES), headers=headers)
        with patch('lib.gh_utils.requests.get', return_value=response):
            GitHubUtils.download_zip_from_url(URL, str(zip_path), max_bytes=MAX_BYTES)
        assert zip_path.stat().st_size == MAX_BYTES


class TestBodyOverCap:
    """A body of max_bytes + 1 raises and cleans up; exactly max_bytes succeeds."""

    def test_caller_path_removed_and_response_closed(self, tmp_path):
        zip_path = tmp_path / 'a.zip'
        response = FakeResponse(_chunks_of(MAX_BYTES + 1))
        with patch('lib.gh_utils.requests.get', return_value=response):
            with pytest.raises(DownloadSizeExceededError):
                GitHubUtils.download_zip_from_url(URL, str(zip_path), max_bytes=MAX_BYTES)
        assert not zip_path.exists()
        response.close.assert_called_once()

    def test_temp_file_removed_and_response_closed(self, temp_dir):
        response = FakeResponse(_chunks_of(MAX_BYTES + 1))
        with patch('lib.gh_utils.requests.get', return_value=response):
            with pytest.raises(DownloadSizeExceededError):
                GitHubUtils.download_zip_from_url(URL, max_bytes=MAX_BYTES)
        assert list(temp_dir.iterdir()) == []
        response.close.assert_called_once()

    def test_over_cap_chunk_is_not_written(self, tmp_path):
        """The chunk that would cross the cap is never written."""
        zip_path = tmp_path / 'a.zip'
        sizes_at_removal = []
        real_unlink = os.unlink

        def spy_unlink(path):
            sizes_at_removal.append(os.path.getsize(path))
            real_unlink(path)

        response = FakeResponse([b'x' * 60, b'x' * 60])
        with patch('lib.gh_utils.requests.get', return_value=response):
            with patch('lib.gh_utils.os.unlink', side_effect=spy_unlink):
                with pytest.raises(DownloadSizeExceededError):
                    GitHubUtils.download_zip_from_url(
                        URL, str(zip_path), max_bytes=MAX_BYTES)
        assert sizes_at_removal == [60]
        assert not zip_path.exists()

    def test_body_of_exactly_max_bytes_succeeds(self, tmp_path):
        zip_path = tmp_path / 'a.zip'
        response = FakeResponse(_chunks_of(MAX_BYTES))
        with patch('lib.gh_utils.requests.get', return_value=response):
            result = GitHubUtils.download_zip_from_url(URL, str(zip_path), max_bytes=MAX_BYTES)
        assert result == str(zip_path)
        assert zip_path.stat().st_size == MAX_BYTES
        response.close.assert_called_once()

    @settings(max_examples=50, deadline=None,
              suppress_health_check=[HealthCheck.function_scoped_fixture])
    @given(body_size=st.integers(0, 300), cap=st.integers(1, 300))
    def test_property_accepted_exactly_when_body_within_cap(self, tmp_path, body_size, cap):
        """Property: a body is accepted exactly when its size is within the cap."""
        zip_path = tmp_path / 'p.zip'
        response = FakeResponse(_chunks_of(body_size, size=37))
        with patch('lib.gh_utils.requests.get', return_value=response):
            if body_size <= cap:
                GitHubUtils.download_zip_from_url(URL, str(zip_path), max_bytes=cap)
                assert zip_path.stat().st_size == body_size
            else:
                with pytest.raises(DownloadSizeExceededError):
                    GitHubUtils.download_zip_from_url(URL, str(zip_path), max_bytes=cap)
                assert not zip_path.exists()
        if zip_path.exists():
            zip_path.unlink()


class TestExceptionShape:
    """The size error is not wrapped and never contains the URL."""

    def test_error_type_attribute_and_message(self, tmp_path):
        response = FakeResponse(_chunks_of(MAX_BYTES + 1))
        with patch('lib.gh_utils.requests.get', return_value=response):
            with pytest.raises(DownloadSizeExceededError) as excinfo:
                GitHubUtils.download_zip_from_url(
                    URL, str(tmp_path / 'a.zip'), max_bytes=MAX_BYTES)
        error = excinfo.value
        assert type(error) is DownloadSizeExceededError
        assert error.max_bytes == MAX_BYTES
        message = str(error)
        assert message == f"download exceeds the size limit of {MAX_BYTES} bytes"
        for fragment in ('github.com', 'u:p', 'SECRET', 'secret-repo', 'http'):
            assert fragment not in message


class TestRequestFailuresStillWrapped:
    """Timeouts and connection errors keep the existing wrapped message."""

    @pytest.mark.parametrize('error', [
        requests.exceptions.Timeout('timed out'),
        requests.exceptions.ConnectionError('connection refused'),
    ])
    def test_wrapped_exception_and_temp_file_removed(self, temp_dir, error):
        with patch('lib.gh_utils.requests.get', side_effect=error):
            with pytest.raises(Exception) as excinfo:
                GitHubUtils.download_zip_from_url(URL, max_bytes=MAX_BYTES)
        assert type(excinfo.value) is Exception
        assert str(excinfo.value).startswith('Failed to download ZIP file: ')
        assert str(error) in str(excinfo.value)
        assert list(temp_dir.iterdir()) == []

    def test_http_error_still_wrapped_and_response_closed(self, tmp_path):
        response = FakeResponse()
        response.raise_for_status.side_effect = requests.exceptions.HTTPError('404 Not Found')
        with patch('lib.gh_utils.requests.get', return_value=response):
            with pytest.raises(Exception, match='Failed to download ZIP file: 404 Not Found'):
                GitHubUtils.download_zip_from_url(URL, str(tmp_path / 'a.zip'))
        response.close.assert_called_once()
