"""Tests for the S3 download pieces of create_repo.py.

Covers ``RepositoryCreator.parse_s3_url`` (``versionId`` parsing),
``RepositoryCreator._download_s3_object`` (``get_object`` with an optional
``VersionId``, the size cap, and closing the body), and
``RepositoryCreator._s3_access_denied_sentence``.

No AWS or network access: the S3 client and the response body are fakes.
"""

import os
import sys
from unittest import mock
from unittest.mock import MagicMock

import botocore.exceptions
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'cli'))

import create_repo  # noqa: E402
from create_repo import RepositoryCreator, _S3_DOWNLOAD_CHUNK_BYTES  # noqa: E402
from lib.gh_utils import DownloadSizeExceededError  # noqa: E402
from tests.s3_fakes import FakeBody as SharedFakeBody  # noqa: E402

BUCKET = "starters"
KEY = "apps/web.zip"
CAP = 10


class FakeBody:
    """Stand-in for the botocore ``StreamingBody`` returned by ``get_object``."""

    def __init__(self, chunks, error_after=None):
        self._chunks = chunks
        self._error_after = error_after
        self.close = MagicMock()
        self.iter_chunks_calls = []

    def iter_chunks(self, chunk_size=1024):
        self.iter_chunks_calls.append(chunk_size)
        for index, chunk in enumerate(self._chunks):
            yield chunk
        if self._error_after is not None:
            raise self._error_after


def make_client(body, content_length=None):
    """Build a mock S3 client whose ``get_object`` returns ``body``."""
    client = MagicMock()
    response = {'Body': body}
    if content_length is not None:
        response['ContentLength'] = content_length
    client.get_object.return_value = response
    return client


def make_creator():
    return RepositoryCreator.__new__(RepositoryCreator)


# ---------------------------------------------------------------------------
# parse_s3_url
# ---------------------------------------------------------------------------

class TestParseS3Url:
    @pytest.mark.parametrize("url, expected_version", [
        ("s3://bucket/path/app.zip", None),
        ("s3://bucket/path/app.zip?versionId=abc", "abc"),
        ("s3://bucket/path/app.zip?versionId=abc&other=1", "abc"),
        ("s3://bucket/path/app.zip?versionId=", None),
        ("s3://bucket/path/app.zip?versionId=first&versionId=second", "first"),
    ])
    def test_version_id(self, url, expected_version):
        bucket, key, version_id = make_creator().parse_s3_url(url)
        assert bucket == "bucket"
        assert key == "path/app.zip"
        assert version_id == expected_version


# ---------------------------------------------------------------------------
# _download_s3_object
# ---------------------------------------------------------------------------

class TestDownloadS3Object:
    def test_version_id_not_sent_when_none(self, tmp_path):
        client = make_client(FakeBody([b"abc"]))
        RepositoryCreator._download_s3_object(
            client, BUCKET, KEY, None, str(tmp_path / "source.zip"), CAP)
        client.get_object.assert_called_once_with(Bucket=BUCKET, Key=KEY)

    def test_version_id_sent_when_given(self, tmp_path):
        client = make_client(FakeBody([b"abc"]))
        RepositoryCreator._download_s3_object(
            client, BUCKET, KEY, "v1", str(tmp_path / "source.zip"), CAP)
        client.get_object.assert_called_once_with(
            Bucket=BUCKET, Key=KEY, VersionId="v1")

    def test_content_length_over_cap_fails_before_reading_or_creating_file(self, tmp_path):
        zip_path = tmp_path / "source.zip"
        body = FakeBody([b"abc"])
        client = make_client(body, content_length=CAP + 1)

        with pytest.raises(DownloadSizeExceededError):
            RepositoryCreator._download_s3_object(
                client, BUCKET, KEY, None, str(zip_path), CAP)

        assert body.iter_chunks_calls == []
        assert not zip_path.exists()
        body.close.assert_called_once()

    def test_body_over_cap_raises_and_over_cap_chunk_not_written(self, tmp_path):
        zip_path = tmp_path / "source.zip"
        body = FakeBody([b"x" * CAP, b"y"])
        client = make_client(body)

        with pytest.raises(DownloadSizeExceededError):
            RepositoryCreator._download_s3_object(
                client, BUCKET, KEY, None, str(zip_path), CAP)

        assert zip_path.read_bytes() == b"x" * CAP
        body.close.assert_called_once()

    def test_body_of_exactly_cap_succeeds(self, tmp_path):
        zip_path = tmp_path / "source.zip"
        body = FakeBody([b"x" * 4, b"y" * 6])
        client = make_client(body, content_length=CAP)

        RepositoryCreator._download_s3_object(
            client, BUCKET, KEY, None, str(zip_path), CAP)

        assert zip_path.read_bytes() == b"x" * 4 + b"y" * 6
        assert body.iter_chunks_calls == [_S3_DOWNLOAD_CHUNK_BYTES]
        body.close.assert_called_once()

    def test_body_closed_when_iter_chunks_raises(self, tmp_path):
        body = FakeBody([b"abc"], error_after=OSError("connection reset"))
        client = make_client(body)

        with pytest.raises(OSError, match="connection reset"):
            RepositoryCreator._download_s3_object(
                client, BUCKET, KEY, None, str(tmp_path / "source.zip"), CAP)

        body.close.assert_called_once()


# ---------------------------------------------------------------------------
# _s3_access_denied_sentence
# ---------------------------------------------------------------------------

class TestS3AccessDeniedSentence:
    def test_anonymous_sentence_when_public(self):
        sentence = RepositoryCreator._s3_access_denied_sentence(BUCKET, True)
        assert sentence == (
            f"Access denied when using anonymous access for bucket '{BUCKET}'. "
            "The bucket may not be public or may require authentication.")

    def test_authenticated_sentence_when_not_public(self):
        sentence = RepositoryCreator._s3_access_denied_sentence(BUCKET, False)
        assert sentence == (
            f"Access denied when using authenticated access for bucket '{BUCKET}'. "
            "Check your permissions or try using anonymous access.")


# ---------------------------------------------------------------------------
# Download failures through _download_and_extract_into (7.1 to 7.5)
# ---------------------------------------------------------------------------

S3_SOURCE = f"s3://{BUCKET}/{KEY}"
GITHUB_SOURCE = "https://github.com/o/r/archive/refs/heads/main.zip"
DOWNLOAD_CAP = 278_921_216  # default max_total_bytes plus 16 MiB
OVER_CAP_TEXT = (
    f"Source zip download exceeds the size limit of {DOWNLOAD_CAP} bytes "
    "(repositories.source_limits.max_total_bytes plus 16 MiB)")
GENERIC_DOWNLOAD_TEXT = (
    "Could not download the source zip. Check logs for more information. "
    "No repository was created.")
ACCESS_KEY_ID = "AKIAIOSFODNN7EXAMPLE"


class Reported:
    """Collects the ``Colorize.error`` lines and the ``Log.error`` lines."""

    def __init__(self, error_lines, log_error):
        self._error_lines = error_lines
        self._log_error = log_error

    @property
    def console(self):
        """list: The ``Colorize.error`` lines, in call order."""
        return [call.args[0] for call in self._error_lines.call_args_list]

    @property
    def logged(self):
        """list: The ``Log.error`` lines, in call order."""
        return [call.args[0] for call in self._log_error.call_args_list]


@pytest.fixture
def reported():
    """Patch output so error lines are plain text and can be read back.

    Yields:
        Reported: Console and log error lines captured while the test runs.
    """
    with mock.patch.object(create_repo.click, "echo"), \
            mock.patch.object(create_repo.Colorize, "error",
                              side_effect=lambda text: text) as error_lines, \
            mock.patch.object(create_repo.Colorize, "output_with_value",
                              side_effect=lambda text, value: f"{text} {value}"), \
            mock.patch.object(create_repo, "Log") as log:
        yield Reported(error_lines, log.error)


@pytest.fixture
def zip_spy():
    """Patch ``zipfile.ZipFile`` in ``create_repo`` with a spy.

    Yields:
        MagicMock: The spy. A download failure must leave it uncalled.
    """
    with mock.patch.object(create_repo.zipfile, "ZipFile") as spy:
        yield spy


def make_download_creator(source_type="s3", is_public=False):
    """Build a creator wired to fake S3 clients, with repository deletion mocked."""
    creator = RepositoryCreator.__new__(RepositoryCreator)
    creator.provider = 'codecommit'
    creator.source_type = source_type
    creator.source = S3_SOURCE if source_type == 's3' else GITHUB_SOURCE
    creator.s3_client = MagicMock()
    creator.s3_client_anonymous = MagicMock()
    creator.is_bucket_public = MagicMock(return_value=is_public)
    creator._delete_codecommit_repository = MagicMock()
    return creator


def client_error(code, message="boom"):
    return botocore.exceptions.ClientError(
        {'Error': {'Code': code, 'Message': message}}, 'GetObject')


def run_and_expect_exit(creator, tmp_path):
    """Run the step, require ``SystemExit(1)``, and require no repository deletion."""
    with pytest.raises(SystemExit) as exc_info:
        creator._download_and_extract_into(str(tmp_path))
    assert exc_info.value.code == 1
    creator._delete_codecommit_repository.assert_not_called()


class TestS3ClientErrors:
    @pytest.mark.parametrize("code", ["AccessDenied", "403"])
    @pytest.mark.parametrize("is_public", [True, False])
    def test_access_denied_prints_hint_for_the_client_used(
            self, tmp_path, reported, zip_spy, code, is_public):
        creator = make_download_creator(is_public=is_public)
        client = creator.s3_client_anonymous if is_public else creator.s3_client
        client.get_object.side_effect = client_error(code)

        run_and_expect_exit(creator, tmp_path)

        hint = RepositoryCreator._s3_access_denied_sentence(BUCKET, is_public)
        expected = (f"Could not download the source zip from S3 bucket '{BUCKET}' "
                    f"({code}). {hint} No repository was created.")
        assert reported.console == [expected]
        assert hint.startswith(
            "Access denied when using anonymous access" if is_public
            else "Access denied when using authenticated access")
        assert len(reported.logged) == 1
        assert reported.logged[0].startswith(
            f"Could not download the source zip from S3 bucket '{BUCKET}' ({code}). {hint}")
        zip_spy.assert_not_called()

    def test_no_such_key_prints_line_without_hint(self, tmp_path, reported, zip_spy):
        creator = make_download_creator()
        creator.s3_client.get_object.side_effect = client_error("NoSuchKey")

        run_and_expect_exit(creator, tmp_path)

        assert reported.console == [
            f"Could not download the source zip from S3 bucket '{BUCKET}' "
            "(NoSuchKey). No repository was created."]
        assert "Access denied" not in reported.console[0]
        zip_spy.assert_not_called()


class TestOtherDownloadFailures:
    def test_endpoint_connection_error_prints_generic_line(self, tmp_path, reported, zip_spy):
        creator = make_download_creator()
        creator.s3_client.get_object.side_effect = botocore.exceptions.EndpointConnectionError(
            endpoint_url="https://s3.example.invalid")

        run_and_expect_exit(creator, tmp_path)

        assert reported.console == [GENERIC_DOWNLOAD_TEXT]
        assert len(reported.logged) == 1
        assert reported.logged[0].startswith("Could not download the source zip: ")
        zip_spy.assert_not_called()

    def test_github_failure_prints_generic_line(self, tmp_path, reported, zip_spy):
        creator = make_download_creator("github")

        with mock.patch.object(create_repo.GitHubUtils, "download_zip_from_url",
                               side_effect=Exception("Failed to download ZIP file: timed out")):
            run_and_expect_exit(creator, tmp_path)

        assert reported.console == [GENERIC_DOWNLOAD_TEXT]
        zip_spy.assert_not_called()


class TestDownloadSizeExceeded:
    def test_s3_content_length_over_cap_prints_cap_line(self, tmp_path, reported, zip_spy):
        creator = make_download_creator()
        body = SharedFakeBody(b"")
        creator.s3_client.get_object.return_value = {
            'Body': body, 'ContentLength': DOWNLOAD_CAP + 1}

        run_and_expect_exit(creator, tmp_path)

        assert reported.console == [f"{OVER_CAP_TEXT}. No repository was created."]
        assert reported.logged == [OVER_CAP_TEXT]
        body.close.assert_called_once()
        zip_spy.assert_not_called()

    def test_github_size_error_prints_cap_line_and_passes_cap(self, tmp_path, reported, zip_spy):
        creator = make_download_creator("github")

        with mock.patch.object(create_repo.GitHubUtils, "download_zip_from_url",
                               side_effect=DownloadSizeExceededError(DOWNLOAD_CAP)) as download:
            run_and_expect_exit(creator, tmp_path)

        download.assert_called_once_with(
            GITHUB_SOURCE, str(tmp_path / "source.zip"), max_bytes=DOWNLOAD_CAP)
        assert reported.console == [f"{OVER_CAP_TEXT}. No repository was created."]
        assert reported.logged == [OVER_CAP_TEXT]
        zip_spy.assert_not_called()

    def test_cap_follows_max_total_bytes_override(self, tmp_path, reported, zip_spy):
        creator = make_download_creator()
        creator.source_limits = {
            'max_members': 10, 'max_member_bytes': 10, 'max_total_bytes': 1000}
        cap = 1000 + create_repo.SOURCE_ZIP_DOWNLOAD_MARGIN_BYTES
        creator.s3_client.get_object.return_value = {
            'Body': SharedFakeBody(b""), 'ContentLength': cap + 1}

        run_and_expect_exit(creator, tmp_path)

        assert f"size limit of {cap} bytes" in reported.console[0]


class TestKeyboardInterrupt:
    def test_s3_keyboard_interrupt_propagates(self, tmp_path, reported, zip_spy):
        creator = make_download_creator()
        creator.s3_client.get_object.side_effect = KeyboardInterrupt

        with pytest.raises(KeyboardInterrupt):
            creator._download_and_extract_into(str(tmp_path))

        assert reported.console == []
        zip_spy.assert_not_called()
        creator._delete_codecommit_repository.assert_not_called()

    def test_github_keyboard_interrupt_propagates(self, tmp_path, reported, zip_spy):
        creator = make_download_creator("github")

        with mock.patch.object(create_repo.GitHubUtils, "download_zip_from_url",
                               side_effect=KeyboardInterrupt):
            with pytest.raises(KeyboardInterrupt):
                creator._download_and_extract_into(str(tmp_path))

        assert reported.console == []
        zip_spy.assert_not_called()
        creator._delete_codecommit_repository.assert_not_called()


class TestRedaction:
    """Requirement 7.5 (SEC-REQUIREMENTS-REQ-7-EC-532-1-1)."""

    def test_github_failure_log_has_no_url_credentials_or_token(
            self, tmp_path, reported, zip_spy):
        creator = make_download_creator("github")
        error = Exception(
            "Failed to download ZIP file: 404 Client Error: Not Found "
            "for url: https://u:p@github.com/o/r.zip?token=SECRET")

        with mock.patch.object(create_repo.GitHubUtils, "download_zip_from_url",
                               side_effect=error):
            run_and_expect_exit(creator, tmp_path)

        assert len(reported.logged) == 1
        line = reported.logged[0]
        assert "u:p" not in line
        assert "SECRET" not in line
        assert "github.com/o/r.zip" in line
        for console_line in reported.console:
            assert "u:p" not in console_line
            assert "SECRET" not in console_line

    def test_s3_client_error_log_redacts_access_key_id(self, tmp_path, reported, zip_spy):
        creator = make_download_creator()
        creator.s3_client.get_object.side_effect = client_error(
            "InvalidAccessKeyId", f"The key {ACCESS_KEY_ID} does not exist")

        run_and_expect_exit(creator, tmp_path)

        assert len(reported.logged) == 1
        assert ACCESS_KEY_ID not in reported.logged[0]
        assert "***" in reported.logged[0]
        assert all(ACCESS_KEY_ID not in line for line in reported.console)
