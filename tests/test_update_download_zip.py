"""Unit tests for UpdateManager.download_zip() in cli/update.py.
Feature: update-py-always-exits-with-status-0-even-when
Covers the temporary file handling in download_zip() and, through it,
_remove_temp_zip(). A temporary file exists after a call only when its path
is returned. Each test points tempfile.tempdir at a fresh directory under
tmp_path, so nothing lands in the system temporary directory. These tests
need no AWS, git, or network access.
Requirements: 5.4, 10.1, 10.9
"""
import importlib
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import botocore.exceptions
import click
import pytest
import requests

# Add cli directory to path for imports
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'cli'))

update = importlib.import_module('update')

GITHUB_SOURCE = 'https://github.com/63klabs/atlantis-sam-config-scripts/archive/refs/heads/main.zip'
S3_SOURCE = 's3://63klabs/atlantis/utilities/v2/config_cli.zip?versionId=abc'
ZIP_BYTES = b'PK\x05\x06' + b'\x00' * 18  # an empty zip archive


@pytest.fixture
def temp_dir(tmp_path, monkeypatch):
    """Point tempfile at a fresh, empty directory under tmp_path."""
    directory = tmp_path / 'tempdir'
    directory.mkdir()
    monkeypatch.setattr(tempfile, 'tempdir', str(directory))
    return directory


@pytest.fixture
def log_mock(monkeypatch):
    """Patch update.Log and update.ConsoleAndLog, and return the Log mock."""
    mock_log = MagicMock()
    monkeypatch.setattr(update, 'Log', mock_log)
    monkeypatch.setattr(update, 'ConsoleAndLog', MagicMock())
    return mock_log


def _build_manager(src_type, source, src_ver='commit:latest', s3_client=None):
    """Build an UpdateManager without running __init__ (no settings, no AWS)."""
    manager = update.UpdateManager.__new__(update.UpdateManager)
    manager.src_type = src_type
    manager.source = source
    manager.src_ver = src_ver
    manager.s3_client = s3_client
    return manager


def _messages(mock_method):
    """Return the first positional argument of every call to a mocked log method."""
    return [str(call.args[0]) for call in mock_method.call_args_list]


def test_github_download_fails_returns_false_and_removes_temp_file(temp_dir, log_mock, capsys):
    """Validates: Requirements 5.4, 10.9"""
    with patch('requests.get', side_effect=requests.ConnectionError('no network')):
        result = _build_manager('github', GITHUB_SOURCE).download_zip()

    assert result is False
    assert list(temp_dir.iterdir()) == []
    assert any(
        'removed after the download did not complete' in message
        for message in _messages(log_mock.info)
    )
    log_mock.warning.assert_not_called()
    # Removing the file adds no console output
    assert 'Temporary zip file' not in capsys.readouterr().out


def test_s3_download_fails_returns_false_and_removes_temp_file(temp_dir, log_mock):
    """Validates: Requirements 5.4, 10.9"""
    s3_client = MagicMock()
    s3_client.get_object.side_effect = botocore.exceptions.ClientError(
        {'Error': {'Code': 'AccessDenied', 'Message': 'Access Denied'}}, 'GetObject')

    result = _build_manager('s3', S3_SOURCE, src_ver='v0.0.23', s3_client=s3_client).download_zip()

    assert result is False
    s3_client.get_object.assert_called_once_with(
        Bucket='63klabs', Key='atlantis/utilities/v2/config_cli.zip', VersionId='abc')
    assert list(temp_dir.iterdir()) == []


def test_interrupted_download_reraises_and_removes_temp_file(temp_dir, log_mock):
    """Validates: Requirements 5.4, 10.9"""
    with patch('requests.get', side_effect=KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            _build_manager('github', GITHUB_SOURCE).download_zip()

    assert list(temp_dir.iterdir()) == []


def test_github_download_succeeds_returns_path_of_file_with_content(temp_dir, log_mock):
    """Validates: Requirements 5.4, 10.9"""
    response = SimpleNamespace(content=ZIP_BYTES, raise_for_status=lambda: None)
    with patch('requests.get', return_value=response) as get_mock:
        result = _build_manager('github', GITHUB_SOURCE).download_zip()

    get_mock.assert_called_once_with(GITHUB_SOURCE)
    returned = Path(result)
    assert returned.parent == temp_dir
    assert returned.suffix == '.zip'
    assert returned.read_bytes() == ZIP_BYTES
    assert list(temp_dir.iterdir()) == [returned]


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX file modes do not apply on Windows')
def test_github_download_temp_zip_is_owner_only_and_has_unpredictable_name(temp_dir, log_mock):
    """Validates: Requirements 6.4, SEC-REQUIREMENTS-REQ-9-SEM-377-1"""
    response = SimpleNamespace(content=ZIP_BYTES, raise_for_status=lambda: None)
    paths = []
    try:
        with patch('requests.get', return_value=response):
            for _ in range(2):
                paths.append(Path(_build_manager('github', GITHUB_SOURCE).download_zip()))

        assert paths[0] != paths[1]
        for path in paths:
            assert path.parent == Path(tempfile.gettempdir())
            assert path.stat().st_mode & 0o777 == 0o600
    finally:
        for path in paths:
            path.unlink(missing_ok=True)

    assert list(temp_dir.iterdir()) == []


def test_local_source_returns_path_and_creates_no_temp_file(temp_dir, log_mock, tmp_path):
    """Validates: Requirements 5.4, 10.9"""
    local_zip = tmp_path / 'local' / 'update.zip'
    local_zip.parent.mkdir()
    local_zip.write_bytes(ZIP_BYTES)

    result = _build_manager('local', str(local_zip)).download_zip()

    assert result == str(local_zip)
    assert list(temp_dir.iterdir()) == []


def test_invalid_local_path_raises_usage_error_and_creates_no_temp_file(
        temp_dir, log_mock, tmp_path):
    """Validates: Requirements 5.4, 10.9"""
    missing_zip = tmp_path / 'missing.zip'

    with pytest.raises(click.UsageError, match='Invalid local path'):
        _build_manager('local', str(missing_zip)).download_zip()

    assert list(temp_dir.iterdir()) == []


def test_invalid_source_type_raises_usage_error_and_creates_no_temp_file(temp_dir, log_mock):
    """Validates: Requirements 5.4, 10.9"""
    manager = _build_manager('ftp', 'ftp://example.com/update.zip', src_ver='v0.0.23')

    with pytest.raises(click.UsageError, match='Invalid source/ver combo'):
        manager.download_zip()

    assert list(temp_dir.iterdir()) == []


def test_removal_error_is_logged_as_warning_and_result_stays_false(temp_dir, log_mock):
    """Validates: Requirements 5.4, 10.9"""
    with patch('requests.get', side_effect=requests.ConnectionError('no network')), \
            patch.object(update.os, 'remove', side_effect=PermissionError('Access is denied')):
        result = _build_manager('github', GITHUB_SOURCE).download_zip()

    assert result is False
    warnings = _messages(log_mock.warning)
    assert len(warnings) == 1
    assert 'Could not remove temporary zip file' in warnings[0]
    # The file could not be removed, so it is the one the warning names
    leftover = list(temp_dir.iterdir())
    assert len(leftover) == 1
    assert str(leftover[0]) in warnings[0]


def test_missing_file_at_removal_logs_no_warning_and_result_stays_false(temp_dir, log_mock):
    """Validates: Requirements 5.4, 10.9"""
    with patch('requests.get', side_effect=requests.ConnectionError('no network')), \
            patch.object(update.os, 'remove', side_effect=FileNotFoundError('gone')):
        result = _build_manager('github', GITHUB_SOURCE).download_zip()

    assert result is False
    log_mock.warning.assert_not_called()
