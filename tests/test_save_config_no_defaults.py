"""Tests that the interactive save_config() never prompts for or writes defaults.

Feature: config-no-defaults-writes

Covers ``ConfigManager.save_config()`` in cli/config.py. The method is called
directly, as the interactive flow calls it, with ``click.confirm`` and
``click.prompt`` patched to fail. The tests check that:

- no prompt runs
- an existing ``defaults/`` directory is unchanged (path, bytes, and mtime)
- a ``defaults/`` directory that did not exist is still absent
- the output has neither the "Would you like to save this" question nor the
  "Atlantis Configuration Defaults" banner

The tests use a temporary directory as the working directory and need no AWS,
git, or network access.

Requirements: 7.7
"""

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

# Add cli directory to path for imports
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'cli'))

from config import ConfigManager  # noqa: E402

SAVE_QUESTION_TEXT = 'Would you like to save this'
DEFAULTS_BANNER_TEXT = 'Atlantis Configuration Defaults'
TEMPLATE_FILE = 's3://bucket/template.yml?versionId=abc123'


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _snapshot_tree(root):
    """Record relative path, kind, bytes, and mtime in ns for every entry under root.

    Args:
        root (Path): Directory to walk.

    Returns:
        dict: Maps each relative path to a tuple of (kind, content, st_mtime_ns).
            Content is None for directories. The root itself is included as ".".

    Example:
        >>> snapshot = _snapshot_tree(Path('defaults'))
        >>> snapshot['defaults.json'][0]
        'file'
    """
    snapshot = {}
    for path in [root, *sorted(root.rglob('*'))]:
        relative = path.relative_to(root).as_posix()
        content = path.read_bytes() if path.is_file() else None
        kind = 'file' if path.is_file() else 'dir'
        snapshot[relative] = (kind, content, path.stat().st_mtime_ns)
    return snapshot


def _make_config():
    """Return a small configuration dict for save_config().

    Returns:
        dict: Configuration with an 'atlantis' section and one 'dev' deployment.
    """
    return {
        'atlantis': {'deploy': {'parameters': {'template_file': TEMPLATE_FILE}}},
        'deployments': {'dev': {'deploy': {'parameters': {
            'stack_name': 'acme-myapp-dev-pipeline',
            'parameter_overrides': {'Prefix': 'acme', 'ProjectId': 'myapp', 'StageId': 'dev'},
            'tags': [{'Key': 'Environment', 'Value': 'dev'}],
        }}}},
    }


def _make_manager(samconfig_path):
    """Build a ConfigManager without running its constructor.

    Args:
        samconfig_path (Path): Path returned by get_samconfig_file_path().

    Returns:
        ConfigManager: Instance with the attributes save_config() reads.
    """
    manager = ConfigManager.__new__(ConfigManager)
    manager.infra_type = 'pipeline'
    manager.prefix = 'acme'
    manager.project_id = 'myapp'
    manager.stage_id = 'dev'
    manager.profile = 'default'
    manager.template_file = TEMPLATE_FILE
    manager.get_samconfig_file_path = lambda: samconfig_path
    return manager


def _run_save_config(tmp_path, monkeypatch):
    """Call save_config() with prompts patched to fail.

    Args:
        tmp_path (Path): Temporary working directory.
        monkeypatch (pytest.MonkeyPatch): Used to change the working directory.

    Returns:
        tuple: (samconfig_path, mock_confirm, mock_prompt)
    """
    monkeypatch.chdir(tmp_path)
    samconfig_path = tmp_path / 'samconfigs' / 'samconfig-acme-myapp-pipeline.toml'
    manager = _make_manager(samconfig_path)

    with patch('click.confirm', side_effect=AssertionError('prompted')) as mock_confirm, \
         patch('click.prompt', side_effect=AssertionError('prompted')) as mock_prompt:
        manager.save_config(_make_config())

    return samconfig_path, mock_confirm, mock_prompt


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestSaveConfigDoesNotTouchDefaults:
    """Test that save_config() leaves defaults/ alone and asks nothing."""

    def test_existing_defaults_directory_is_unchanged(self, tmp_path, monkeypatch, capsys):
        """An existing defaults/ tree has the same files, bytes, and mtimes afterward."""
        defaults_dir = tmp_path / 'defaults'
        defaults_dir.mkdir()
        (defaults_dir / 'defaults.json').write_bytes(
            b'{"atlantis": {"role_arn": "arn:aws:iam::123456789012:role/known"}}\n'
        )
        (defaults_dir / 'acme-defaults.json').write_bytes(
            b'{"parameter_overrides": {"RolePath": "/acme/"}}\n'
        )
        before = _snapshot_tree(defaults_dir)

        samconfig_path, mock_confirm, mock_prompt = _run_save_config(tmp_path, monkeypatch)

        mock_confirm.assert_not_called()
        mock_prompt.assert_not_called()
        assert samconfig_path.exists()
        assert _snapshot_tree(defaults_dir) == before

        output = capsys.readouterr().out
        assert SAVE_QUESTION_TEXT not in output
        assert DEFAULTS_BANNER_TEXT not in output

    def test_missing_defaults_directory_is_not_created(self, tmp_path, monkeypatch, capsys):
        """A defaults/ directory that did not exist is still absent afterward."""
        assert not (tmp_path / 'defaults').exists()

        samconfig_path, mock_confirm, mock_prompt = _run_save_config(tmp_path, monkeypatch)

        mock_confirm.assert_not_called()
        mock_prompt.assert_not_called()
        assert samconfig_path.exists()
        assert not (tmp_path / 'defaults').exists()

        output = capsys.readouterr().out
        assert SAVE_QUESTION_TEXT not in output
        assert DEFAULTS_BANNER_TEXT not in output

    def test_save_config_reports_the_saved_samconfig(self, tmp_path, monkeypatch, capsys):
        """The run reaches the end of save_config() and reports the saved file."""
        _run_save_config(tmp_path, monkeypatch)

        output = capsys.readouterr().out
        assert 'Configuration saved to' in output
        assert 'samconfig-acme-myapp-pipeline.toml' in output
