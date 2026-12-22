"""Unit tests for the extraction helpers in cli/update.py.

Feature: update-py-always-exits-with-status-0-even-when
Covers _get_extraction_failure_lines() and update_from_zip(). These tests need no AWS,
git, or network access.

Requirements: 6.1 to 6.5, 6.7, 10.5
"""
import importlib
import sys
import zipfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest

# Add cli directory to path for imports
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'cli'))

update = importlib.import_module('update')


class TestGetExtractionFailureLines:
    """_get_extraction_failure_lines() builds the partial-extraction error."""

    def test_two_target_dirs_without_dryrun_gives_count_and_restore_lines(self):
        lines = update._get_extraction_failure_lines(2, ['docs', 'cli'], False)

        assert lines == [
            'Failed to extract 2 file(s) from the zip.',
            'To restore the working tree, run: git checkout -- docs cli',
            "Then run 'git status' to find new untracked files added by the update.",
        ]

    def test_one_target_dir_names_only_that_directory(self):
        lines = update._get_extraction_failure_lines(1, ['cli'], False)

        assert len(lines) == 3
        assert lines[1] == 'To restore the working tree, run: git checkout -- cli'

    def test_dryrun_gives_count_line_only(self):
        lines = update._get_extraction_failure_lines(3, ['docs', 'cli'], True)

        assert lines == ['Failed to extract 3 file(s) from the zip.']


# ---------------------------------------------------------------------------
# update_from_zip()
# ---------------------------------------------------------------------------

UpdateManager = update.UpdateManager


def _make_manager(target_dirs, dryrun=False):
    """Build an UpdateManager without running __init__ (no settings, no AWS)."""
    manager = UpdateManager.__new__(UpdateManager)
    manager.src_type = 'local'
    manager.target_dirs = target_dirs
    manager.dryrun = dryrun
    return manager


def _make_zip(tmp_path, members):
    """Write a zip in tmp_path with the given member names and return its path."""
    zip_path = tmp_path / 'update.zip'
    with zipfile.ZipFile(zip_path, 'w') as zip_file:
        for name in members:
            zip_file.writestr(name, 'content of ' + name)
    return str(zip_path)


def _error_lines(console_mock):
    """Return the messages passed to ConsoleAndLog.error()."""
    return [call.args[0] for call in console_mock.error.call_args_list]


@pytest.fixture
def console(monkeypatch, tmp_path):
    """Run in tmp_path and replace ConsoleAndLog with a mock."""
    monkeypatch.chdir(tmp_path)
    mock = MagicMock()
    monkeypatch.setattr(update, 'ConsoleAndLog', mock)
    return mock


class TestUpdateFromZip:
    """update_from_zip() counts per-file failures and returns False on any."""

    def test_all_members_extracted_returns_true(self, tmp_path, console):
        zip_path = _make_zip(tmp_path, ['cli/a.py', 'docs/b.md'])
        manager = _make_manager(['docs', 'cli'])

        assert manager.update_from_zip(zip_path) is True
        assert (tmp_path / 'cli' / 'a.py').read_text() == 'content of cli/a.py'
        assert (tmp_path / 'docs' / 'b.md').read_text() == 'content of docs/b.md'
        assert _error_lines(console) == []

    def test_one_traversal_member_returns_false_and_is_not_written(self, tmp_path, console):
        zip_path = _make_zip(tmp_path, ['cli/a.py', 'cli/../../evil.py'])
        manager = _make_manager(['cli'])

        assert manager.update_from_zip(zip_path) is False
        errors = _error_lines(console)
        assert 'Failed to extract 1 file(s) from the zip.' in errors
        assert not (tmp_path.parent / 'evil.py').exists()
        assert not (tmp_path / 'evil.py').exists()
        # The valid member is still extracted.
        assert (tmp_path / 'cli' / 'a.py').exists()

    def test_two_traversal_members_are_counted_as_two(self, tmp_path, console):
        zip_path = _make_zip(tmp_path, ['cli/../../e1.py', 'docs/../../e2.md'])
        manager = _make_manager(['docs', 'cli'])

        assert manager.update_from_zip(zip_path) is False
        assert 'Failed to extract 2 file(s) from the zip.' in _error_lines(console)
        assert not (tmp_path.parent / 'e1.py').exists()
        assert not (tmp_path.parent / 'e2.md').exists()

    def test_restore_text_names_both_target_dirs(self, tmp_path, console):
        zip_path = _make_zip(tmp_path, ['cli/../../evil.py'])
        manager = _make_manager(['docs', 'cli'], dryrun=False)

        assert manager.update_from_zip(zip_path) is False
        errors = _error_lines(console)
        assert 'To restore the working tree, run: git checkout -- docs cli' in errors
        assert "Then run 'git status' to find new untracked files added by the update." in errors

    def test_restore_text_names_only_the_single_target_dir(self, tmp_path, console):
        zip_path = _make_zip(tmp_path, ['cli/../../evil.py'])
        manager = _make_manager(['cli'], dryrun=False)

        assert manager.update_from_zip(zip_path) is False
        assert 'To restore the working tree, run: git checkout -- cli' in _error_lines(console)

    def test_dryrun_reports_count_without_restore_lines_and_writes_no_files(self, tmp_path, console):
        zip_path = _make_zip(tmp_path, ['cli/a.py', 'cli/../../evil.py'])
        manager = _make_manager(['cli'], dryrun=True)

        assert manager.update_from_zip(zip_path) is False
        errors = _error_lines(console)
        assert 'Failed to extract 1 file(s) from the zip.' in errors
        assert not any('git checkout' in line for line in errors)
        written = [p for p in tmp_path.rglob('*') if p.is_file() and p.name != 'update.zip']
        assert written == []
        assert not (tmp_path.parent / 'evil.py').exists()

    def test_skipped_extension_is_not_a_failure(self, tmp_path, console):
        zip_path = _make_zip(tmp_path, ['cli/a.py', 'cli/image.png'])
        manager = _make_manager(['cli'])

        assert manager.update_from_zip(zip_path) is True
        assert (tmp_path / 'cli' / 'a.py').exists()
        assert not (tmp_path / 'cli' / 'image.png').exists()
        assert not any('Failed to extract' in line for line in _error_lines(console))

    def test_file_that_is_not_a_zip_returns_false(self, tmp_path, console):
        not_a_zip = tmp_path / 'not-a-zip.zip'
        not_a_zip.write_text('this is plain text')
        manager = _make_manager(['cli'])

        assert manager.update_from_zip(str(not_a_zip)) is False
        errors = _error_lines(console)
        assert any(line.startswith('Error updating from zip:') for line in errors)
        assert not any('Failed to extract' in line for line in errors)

    def test_dryrun_creates_no_directories(self, tmp_path, console):
        zip_path = _make_zip(tmp_path, ['cli/newdir/a.py'])
        manager = _make_manager(['cli'], dryrun=True)

        assert manager.update_from_zip(zip_path) is True
        assert not (tmp_path / 'cli').exists()

    def test_skipped_extension_creates_no_directories(self, tmp_path, console):
        zip_path = _make_zip(tmp_path, ['cli/newdir/image.png'])
        manager = _make_manager(['cli'])

        assert manager.update_from_zip(zip_path) is True
        assert not (tmp_path / 'cli').exists()

    def test_directory_entry_creates_no_directories(self, tmp_path, console):
        zip_path = _make_zip(tmp_path, ['cli/newdir/'])
        manager = _make_manager(['cli'])

        assert manager.update_from_zip(zip_path) is True
        assert not (tmp_path / 'cli').exists()
