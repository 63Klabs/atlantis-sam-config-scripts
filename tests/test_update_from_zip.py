"""Unit tests for the extraction helpers in cli/update.py.

Feature: update-py-always-exits-with-status-0-even-when
Covers _get_extraction_failure_lines() and update_from_zip(). These tests need no AWS,
git, or network access.

Requirements: 6.1 to 6.5, 6.7, 10.5
"""
import importlib
import shlex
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
        lines = update._get_extraction_failure_lines(2, ['docs', 'cli'], False, Path('/srv/repo'))

        assert lines == [
            'Failed to extract 2 file(s) from the zip.',
            'To restore the working tree, run: git -C /srv/repo checkout -- docs cli',
            "Then run 'git -C /srv/repo status' to find new untracked files added by the update.",
        ]

    def test_one_target_dir_names_only_that_directory(self):
        lines = update._get_extraction_failure_lines(1, ['cli'], False, Path('/srv/repo'))

        assert len(lines) == 3
        assert lines[1] == 'To restore the working tree, run: git -C /srv/repo checkout -- cli'

    def test_dryrun_gives_count_line_only(self):
        lines = update._get_extraction_failure_lines(3, ['docs', 'cli'], True, Path('/srv/repo'))

        assert lines == ['Failed to extract 3 file(s) from the zip.']

    def test_root_with_space_is_quoted_with_shlex_quote(self):
        root = Path('/srv/my repo')
        quoted_root = shlex.quote(str(root))

        lines = update._get_extraction_failure_lines(2, ['docs', 'cli'], False, root)

        assert quoted_root == "'/srv/my repo'"
        assert lines == [
            'Failed to extract 2 file(s) from the zip.',
            f'To restore the working tree, run: git -C {quoted_root} checkout -- docs cli',
            f"Then run 'git -C {quoted_root} status' to find new untracked files added by the update.",
        ]


class TestResolveMemberPath:
    """_resolve_member_path() returns a contained destination or raises ValueError."""

    @pytest.fixture
    def base_dir(self, tmp_path):
        base = (tmp_path / 'root' / 'cli').resolve()
        base.mkdir(parents=True)
        return base

    def test_contained_name_returns_resolved_destination(self, base_dir):
        destination = update._resolve_member_path(base_dir, 'lib/a.py')

        assert destination == base_dir / 'lib' / 'a.py'

    def test_empty_name_returns_the_base_directory(self, base_dir):
        assert update._resolve_member_path(base_dir, '') == base_dir

    @pytest.mark.parametrize('relative_name', [
        '../cli-other/x.py',  # sibling that shares the base name prefix
        '../../evil.py',      # above the repository root
        '/etc/x.py',          # absolute name discards the base
    ])
    def test_name_outside_base_raises_value_error(self, base_dir, relative_name):
        with pytest.raises(ValueError, match='Attempted path traversal in zip file'):
            update._resolve_member_path(base_dir, relative_name)

    def test_symlink_inside_base_pointing_outside_raises_value_error(self, base_dir, tmp_path):
        outside = (tmp_path / 'outside').resolve()
        outside.mkdir()
        try:
            (base_dir / 'link').symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            pytest.skip('symlinks are not supported on this platform')

        with pytest.raises(ValueError, match='Attempted path traversal in zip file'):
            update._resolve_member_path(base_dir, 'link/x.py')


class TestEscapeMemberName:
    """_escape_member_name() makes a member name safe to print and log."""

    def test_ordinary_name_is_returned_as_repr(self):
        assert update._escape_member_name('cli/lib/a.py') == "'cli/lib/a.py'"

    def test_control_character_is_escaped_not_raw(self):
        escaped = update._escape_member_name('cli/x\x1b[31m.py')

        assert '\\x1b' in escaped
        assert '\x1b' not in escaped

    def test_long_name_is_cut_to_200_characters_ending_with_ellipsis(self):
        escaped = update._escape_member_name('a' * 500)

        assert len(escaped) == 200
        assert escaped.endswith('...')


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
    """Write a zip in tmp_path/zips with the given member names and return its path.

    The zip lives outside both the repository root and the current directory used by
    the ``console`` fixture, so those trees only hold what update_from_zip() writes.
    """
    zip_path = tmp_path / 'zips' / 'update.zip'
    zip_path.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(zip_path, 'w') as zip_file:
        for name in members:
            zip_file.writestr(name, 'content of ' + name)
    return str(zip_path)


def _error_lines(console_mock):
    """Return the messages passed to ConsoleAndLog.error()."""
    return [call.args[0] for call in console_mock.error.call_args_list]


def _tree(path):
    """Return every file and directory under path as a sorted list of relative paths."""
    return sorted(str(p.relative_to(path)) for p in Path(path).rglob('*'))


@pytest.fixture
def root(tmp_path):
    """The fake repository root: tmp_path/root (resolved)."""
    directory = tmp_path / 'root'
    directory.mkdir()
    return directory.resolve()


@pytest.fixture
def cwd(tmp_path):
    """The current directory during the test: tmp_path/cwd, separate from the root."""
    directory = tmp_path / 'cwd'
    directory.mkdir()
    return directory


@pytest.fixture
def console(monkeypatch, root, cwd):
    """Patch Git.get_repo_root() to the fake root, run in cwd, and mock ConsoleAndLog."""
    monkeypatch.setattr(update.Git, 'get_repo_root', staticmethod(lambda: root))
    monkeypatch.chdir(cwd)
    mock = MagicMock()
    monkeypatch.setattr(update, 'ConsoleAndLog', mock)
    return mock


class TestUpdateFromZip:
    """update_from_zip() counts per-file failures and returns False on any."""

    def test_all_members_extracted_returns_true(self, tmp_path, root, console):
        zip_path = _make_zip(tmp_path, ['cli/a.py', 'docs/b.md'])
        manager = _make_manager(['docs', 'cli'])

        assert manager.update_from_zip(zip_path) is True
        assert (root / 'cli' / 'a.py').read_text() == 'content of cli/a.py'
        assert (root / 'docs' / 'b.md').read_text() == 'content of docs/b.md'
        assert _error_lines(console) == []

    def test_one_traversal_member_returns_false_and_is_not_written(self, tmp_path, root, console):
        zip_path = _make_zip(tmp_path, ['cli/a.py', 'cli/../../evil.py'])
        manager = _make_manager(['cli'])

        assert manager.update_from_zip(zip_path) is False
        errors = _error_lines(console)
        assert 'Failed to extract 1 file(s) from the zip.' in errors
        assert not (tmp_path.parent / 'evil.py').exists()
        assert not (tmp_path / 'evil.py').exists()
        # The valid member is still extracted.
        assert (root / 'cli' / 'a.py').exists()

    def test_two_traversal_members_are_counted_as_two(self, tmp_path, console):
        zip_path = _make_zip(tmp_path, ['cli/../../e1.py', 'docs/../../e2.md'])
        manager = _make_manager(['docs', 'cli'])

        assert manager.update_from_zip(zip_path) is False
        assert 'Failed to extract 2 file(s) from the zip.' in _error_lines(console)
        assert not (tmp_path.parent / 'e1.py').exists()
        assert not (tmp_path.parent / 'e2.md').exists()

    def test_restore_text_names_both_target_dirs(self, tmp_path, root, console):
        zip_path = _make_zip(tmp_path, ['cli/../../evil.py'])
        manager = _make_manager(['docs', 'cli'], dryrun=False)

        assert manager.update_from_zip(zip_path) is False
        errors = _error_lines(console)
        quoted_root = shlex.quote(str(root))
        assert f'To restore the working tree, run: git -C {quoted_root} checkout -- docs cli' in errors
        assert f"Then run 'git -C {quoted_root} status' to find new untracked files added by the update." in errors

    def test_restore_text_names_only_the_single_target_dir(self, tmp_path, root, console):
        zip_path = _make_zip(tmp_path, ['cli/../../evil.py'])
        manager = _make_manager(['cli'], dryrun=False)

        assert manager.update_from_zip(zip_path) is False
        quoted_root = shlex.quote(str(root))
        assert f'To restore the working tree, run: git -C {quoted_root} checkout -- cli' in _error_lines(console)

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

    def test_skipped_extension_is_not_a_failure(self, tmp_path, root, console):
        zip_path = _make_zip(tmp_path, ['cli/a.py', 'cli/image.png'])
        manager = _make_manager(['cli'])

        assert manager.update_from_zip(zip_path) is True
        assert (root / 'cli' / 'a.py').exists()
        assert not (root / 'cli' / 'image.png').exists()
        assert not any('Failed to extract' in line for line in _error_lines(console))

    def test_file_that_is_not_a_zip_returns_false(self, tmp_path, console):
        not_a_zip = tmp_path / 'not-a-zip.zip'
        not_a_zip.write_text('this is plain text')
        manager = _make_manager(['cli'])

        assert manager.update_from_zip(str(not_a_zip)) is False
        errors = _error_lines(console)
        assert any(line.startswith('Error updating from zip:') for line in errors)
        assert not any('Failed to extract' in line for line in errors)


def _logged_lines(console_mock):
    """Return every message passed to ConsoleAndLog.info() and ConsoleAndLog.error()."""
    calls = console_mock.info.call_args_list + console_mock.error.call_args_list
    return [call.args[0] for call in calls]


class TestUpdateFromZipDirectories:
    """update_from_zip() anchors on the repository root and creates directories only for written files.

    Requirements: 1.1 to 1.3, 2.3 to 2.5, 3.1 to 3.4, 4.2, 5.2, 10.2
    """

    def test_normal_run_writes_nested_members_under_root_and_nothing_under_cwd(
            self, tmp_path, root, cwd, console):
        zip_path = _make_zip(tmp_path, ['cli/lib/sub/a.py', 'docs/b.md'])
        manager = _make_manager(['docs', 'cli'])

        assert manager.update_from_zip(zip_path) is True
        assert (root / 'cli' / 'lib' / 'sub' / 'a.py').read_text() == 'content of cli/lib/sub/a.py'
        assert (root / 'docs' / 'b.md').read_text() == 'content of docs/b.md'
        assert _tree(cwd) == []

    def test_dryrun_creates_no_directory_and_no_file_under_root_or_cwd(
            self, tmp_path, root, cwd, console):
        zip_path = _make_zip(tmp_path, [
            'cli/lib/sub/a.py',
            'docs/b.md',
            'cli/img/p.png',
            'cli/../cli-other/x.py',
        ])
        manager = _make_manager(['docs', 'cli'], dryrun=True)
        root_before = _tree(root)
        cwd_before = _tree(cwd)

        assert manager.update_from_zip(zip_path) is False
        assert _tree(root) == root_before == []
        assert _tree(cwd) == cwd_before == []

    def test_member_skipped_by_extension_creates_no_directory(self, tmp_path, root, console):
        zip_path = _make_zip(tmp_path, ['cli/img/p.png'])
        manager = _make_manager(['cli'])

        assert manager.update_from_zip(zip_path) is True
        assert not (root / 'cli' / 'img').exists()
        assert _tree(root) == []

    def test_member_above_the_root_creates_no_directory(self, tmp_path, root, cwd, console):
        zip_path = _make_zip(tmp_path, ['cli/../../evil.py'])
        manager = _make_manager(['cli'])

        assert manager.update_from_zip(zip_path) is False
        assert 'Failed to extract 1 file(s) from the zip.' in _error_lines(console)
        assert _tree(root) == []
        assert _tree(cwd) == []
        assert not (tmp_path / 'evil.py').exists()

    @pytest.mark.parametrize('dryrun', [False, True], ids=['normal', 'dryrun'])
    def test_sibling_prefix_members_are_failures_and_directories_are_not_created(
            self, tmp_path, root, console, dryrun):
        zip_path = _make_zip(tmp_path, ['cli/../cli-other/x.py', 'docs/../docs2/y.md'])
        manager = _make_manager(['docs', 'cli'], dryrun=dryrun)

        assert manager.update_from_zip(zip_path) is False
        assert 'Failed to extract 2 file(s) from the zip.' in _error_lines(console)
        assert not (root / 'cli-other').exists()
        assert not (root / 'docs2').exists()
        assert _tree(root) == []

    def test_absolute_relative_name_is_one_failure(self, tmp_path, root, cwd, console):
        zip_path = _make_zip(tmp_path, ['cli//etc/x.py'])
        manager = _make_manager(['cli'])

        assert manager.update_from_zip(zip_path) is False
        errors = _error_lines(console)
        assert 'Failed to extract 1 file(s) from the zip.' in errors
        assert any('Attempted path traversal in zip file' in line for line in errors)
        assert _tree(root) == []
        assert _tree(cwd) == []

    def test_run_from_cli_subdirectory_writes_the_same_paths_and_no_nested_cli(
            self, tmp_path, root, console, monkeypatch):
        (root / 'cli').mkdir()
        monkeypatch.chdir(root / 'cli')
        zip_path = _make_zip(tmp_path, ['cli/lib/a.py', 'docs/b.md'])
        manager = _make_manager(['docs', 'cli'])

        assert manager.update_from_zip(zip_path) is True
        assert (root / 'cli' / 'lib' / 'a.py').exists()
        assert (root / 'docs' / 'b.md').exists()
        assert not (root / 'cli' / 'cli').exists()
        assert not (root / 'cli' / 'docs').exists()
        assert _tree(root) == ['cli', 'cli/lib', 'cli/lib/a.py', 'docs', 'docs/b.md']

    def test_control_character_in_member_name_is_escaped_in_messages(self, tmp_path, root, console):
        zip_path = _make_zip(tmp_path, [
            'cli/x\x1b[31m.py',        # would extract
            'cli/skip\x1b.png',        # skipped by extension
            'cli/../../fail\x1b.py',   # rejected
        ])
        manager = _make_manager(['cli'], dryrun=True)

        assert manager.update_from_zip(zip_path) is False
        messages = _logged_lines(console)
        member_lines = [
            line for line in messages
            if line.startswith(('Would extract', 'Skipping file', 'Failed to extract '))
            and 'file(s)' not in line
        ]
        assert len(member_lines) == 3
        for line in member_lines:
            assert '\\x1b' in line
            assert '\x1b' not in line

    def test_control_character_in_top_directory_is_escaped_in_zipped_dir_output(
            self, tmp_path, root, console, capsys):
        zip_path = _make_zip(tmp_path, ['repo\x1b[31m-1.0/cli/a.py'])
        manager = _make_manager(['cli'])
        manager.src_type = 'github'

        assert manager.update_from_zip(zip_path) is True
        zipped_dir_lines = [
            line for line in capsys.readouterr().out.splitlines()
            if line.startswith('Zipped dir:')
        ]
        assert len(zipped_dir_lines) == 1
        assert '\\x1b' in zipped_dir_lines[0]
        assert '\x1b' not in zipped_dir_lines[0]
        extracted_lines = [
            line for line in _logged_lines(console) if line.startswith('Extracted directory:')
        ]
        assert len(extracted_lines) == 1
        assert '\\x1b' in extracted_lines[0]
        assert '\x1b' not in extracted_lines[0]
        assert (root / 'cli' / 'a.py').exists()

    def test_empty_directory_entry_is_not_created_and_is_not_a_failure(self, tmp_path, root, console):
        zip_path = _make_zip(tmp_path, ['cli/', 'cli/empty/', 'cli/a.py'])
        manager = _make_manager(['cli'])

        assert manager.update_from_zip(zip_path) is True
        assert not (root / 'cli' / 'empty').exists()
        assert (root / 'cli' / 'a.py').exists()
        assert _tree(root) == ['cli', 'cli/a.py']
        assert not any('Failed to extract' in line for line in _error_lines(console))

    def test_root_with_space_and_traversal_member_prints_the_restore_text(
            self, tmp_path, console, monkeypatch):
        spaced_root = tmp_path / 'my root'
        spaced_root.mkdir()
        spaced_root = spaced_root.resolve()
        monkeypatch.setattr(update.Git, 'get_repo_root', staticmethod(lambda: spaced_root))
        zip_path = _make_zip(tmp_path, ['cli/a.py', 'cli/../../evil.py'])
        manager = _make_manager(['docs', 'cli'])

        assert manager.update_from_zip(zip_path) is False
        quoted_root = shlex.quote(str(spaced_root))
        assert quoted_root.startswith("'")
        assert _error_lines(console)[-3:] == [
            'Failed to extract 1 file(s) from the zip.',
            f'To restore the working tree, run: git -C {quoted_root} checkout -- docs cli',
            f"Then run 'git -C {quoted_root} status' to find new untracked files added by the update.",
        ]
        assert (spaced_root / 'cli' / 'a.py').exists()
