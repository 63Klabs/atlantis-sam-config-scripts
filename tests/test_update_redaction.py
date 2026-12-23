"""Unit tests for the redaction helpers in cli/update.py.

Feature: update-py-always-exits-with-status-0-even-when
Covers _redact() and _redacted_traceback(). These tests need no AWS, git, or
network access.

Requirements: SEC-BASELINE-1, SEC-BASELINE-2
"""
import importlib
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

# Add cli directory to path for imports
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'cli'))

update = importlib.import_module('update')

REDACTED = '***'
SECRET = 'S3cr3tValue0123456789'


@pytest.mark.parametrize(
    'template',
    [
        'https://deploy-user:{secret}@github.com/63klabs/repo.zip',
        'https://github.com/o/r.zip?token={secret}',
        'https://github.com/o/r.zip?ref=main&access_token={secret}',
        'https://bucket.s3.amazonaws.com/f.zip?X-Amz-Signature={secret}',
        'https://bucket.s3.amazonaws.com/f.zip?X-Amz-Credential={secret}',
        'https://bucket.s3.amazonaws.com/f.zip?X-Amz-Security-Token={secret}',
    ],
    ids=[
        'url_user_info',
        'token',
        'access_token',
        'x_amz_signature',
        'x_amz_credential',
        'x_amz_security_token',
    ],
)
def test_redact_replaces_secret_in_url(template):
    text = f'404 Client Error: Not Found for url: {template.format(secret=SECRET)}'

    result = update._redact(text)

    assert SECRET not in result
    assert REDACTED in result


def test_redact_keeps_url_structure_when_removing_user_info():
    result = update._redact('https://u:p@github.com/o/r.zip?token=abc')

    assert result == 'https://***@github.com/o/r.zip?token=***'


@pytest.mark.parametrize(
    'secret',
    [
        'AKIAIOSFODNN7EXAMPLE',
        'ghp_' + 'a1B2c3D4e5F6g7H8i9J0k1L2m3N4',
        'github_pat_' + '11ABCDEFG0abcdefghijkl_MNOPQRSTUVWXYZ0123456789',
        'abc.DEF-123_xyz~+/=',
    ],
    ids=['aws_access_key_id', 'github_classic_token', 'github_fine_grained_token', 'bearer_token'],
)
def test_redact_replaces_standalone_token(secret):
    if secret.startswith('abc.'):
        text = f'Request failed with header Authorization: Bearer {secret}'
    else:
        text = f'Request failed using credential {secret} for the call'

    result = update._redact(text)

    assert secret not in result
    assert REDACTED in result


@pytest.mark.parametrize(
    'text',
    [
        's3://63klabs/atlantis/utilities/v2/config_cli.zip?versionId=abc',
        'https://github.com/63klabs/atlantis-sam-config-scripts/archive/refs/tags/v0.0.22.zip',
        str(subprocess.CalledProcessError(1, ['git', 'push', 'origin', 'main'])),
        'Failed to pull changes: Command \'[\'git\', \'pull\']\' returned non-zero exit status 1.',
    ],
    ids=['s3_source_with_version_id', 'github_archive_url', 'called_process_error', 'pull_error_text'],
)
def test_redact_leaves_text_without_secrets_unchanged(text):
    assert update._redact(text) == text


def test_redacted_traceback_removes_secret_from_exception_text():
    try:
        raise ValueError(f'download failed for https://user:{SECRET}@host/x.zip?token={SECRET}')
    except ValueError:
        result = update._redacted_traceback()

    assert 'ValueError' in result
    assert SECRET not in result
    assert REDACTED in result


def _build_github_manager():
    """Build an UpdateManager for a GitHub source without running __init__."""
    manager = update.UpdateManager.__new__(update.UpdateManager)
    manager.src_type = 'github'
    manager.source = 'https://github.com/63klabs/repo/archive/refs/heads/main.zip'
    return manager


def test_download_zip_github_error_is_redacted_in_console_and_log(monkeypatch, tmp_path, capsys):
    """HTTPError text with ?token=secret is redacted in printed and logged output.

    Validates: Requirements 5.3, SEC-BASELINE-1, SEC-BASELINE-2
    """
    import requests
    from unittest.mock import MagicMock

    # Keep the temporary zip that download_zip() creates inside tmp_path
    monkeypatch.setattr(update.tempfile, 'tempdir', str(tmp_path))

    error_text = (
        '404 Client Error: Not Found for url: '
        f'https://github.com/63klabs/repo/archive/main.zip?token={SECRET}'
    )

    def fake_get(url, *args, **kwargs):
        raise requests.exceptions.HTTPError(error_text)

    monkeypatch.setattr(update.requests, 'get', fake_get)
    mock_log = MagicMock()
    monkeypatch.setattr(update, 'Log', mock_log)

    result = _build_github_manager().download_zip()

    assert result is False

    printed = capsys.readouterr().out
    logged = '\n'.join(
        str(call.args[0]) for call in mock_log.error.call_args_list
    )

    assert 'token=***' in printed
    assert 'token=***' in logged
    assert SECRET not in printed
    assert SECRET not in logged
    assert 'HTTPError' in logged  # the redacted traceback is still logged
    # The failed download leaves no temporary zip behind (5.4)
    assert list(tmp_path.glob('*.zip')) == []


def test_download_zip_redacts_source_in_console_and_log(monkeypatch, tmp_path, capsys):
    """The 'Downloading zip file from' lines do not show a ?token= secret.

    Validates: Requirements 7.1, 10.7
    """
    import requests

    # Keep the temporary zip that download_zip() creates inside tmp_path
    monkeypatch.setattr(update.tempfile, 'tempdir', str(tmp_path))

    def fake_get(url, *args, **kwargs):
        raise requests.exceptions.ConnectionError('connection refused')

    monkeypatch.setattr(update.requests, 'get', fake_get)
    mock_log = MagicMock()
    monkeypatch.setattr(update, 'Log', mock_log)

    manager = _build_github_manager()
    manager.source = f'https://github.com/o/r/archive/refs/heads/main.zip?token={SECRET}'

    assert manager.download_zip() is False

    printed = capsys.readouterr().out
    logged = '\n'.join(str(call.args[0]) for call in mock_log.info.call_args_list)

    assert 'Downloading zip file from' in printed
    assert 'Downloading zip file from' in logged
    assert SECRET not in printed
    assert SECRET not in logged
    assert 'token=***' in printed
    assert 'token=***' in logged


def test_get_github_repo_info_redacts_token_in_error(monkeypatch):
    """An invalid GitHub URL holding a token is reported with the token redacted.

    Validates: Requirements 7.2, 10.7
    """
    token = 'ghp_' + 'a' * 36
    mock_console = MagicMock()
    monkeypatch.setattr(update, 'ConsoleAndLog', mock_console)

    with pytest.raises(Exception, match='Invalid GitHub repository URL') as exc_info:
        _build_github_manager().get_github_repo_info(f'https://github.com/{token}')

    assert token not in str(exc_info.value)
    mock_console.error.assert_called_once()
    message = str(mock_console.error.call_args.args[0])
    assert 'Invalid GitHub repository URL' in message
    assert REDACTED in message
    assert token not in message


def test_main_logs_sys_argv_through_redact(monkeypatch):
    """main() writes the argument list to the log with secrets redacted."""
    token = 'ghp_' + 'a1B2c3D4e5' * 4
    argv = ['update.py', '--headless', '--profile', token]
    manager = MagicMock()
    manager.download_zip.return_value = False  # end the run right after startup
    mock_log = MagicMock()
    monkeypatch.setattr(update, 'Log', mock_log)
    monkeypatch.setattr(update, 'ConsoleAndLog', MagicMock())
    monkeypatch.setattr(update.sys, 'argv', argv)
    monkeypatch.setattr(update, 'UpdateManager', MagicMock(return_value=manager))
    monkeypatch.setattr(update.subprocess, 'run', MagicMock())
    assert update.main() == 1
    info_texts = [str(call.args[0]) for call in mock_log.info.call_args_list]
    argv_entries = [text for text in info_texts if 'update.py' in text]
    assert len(argv_entries) == 1
    assert '***' in argv_entries[0]
    assert token not in argv_entries[0]
    assert '--headless' in argv_entries[0]
