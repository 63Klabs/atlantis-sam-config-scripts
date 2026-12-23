"""Flow tests for the exit status of update.main().

Feature: update-py-always-exits-with-status-0-even-when
Covers main(): 0 when the update was applied (pushed, nothing to commit, or
push declined) and 1 on any failure or cancellation. GitOperationsManager runs
for real against a patched subprocess.run. UpdateManager is always a mock.
These tests need no AWS, git, or network access and rely on the autouse
branch_check fixture in tests/conftest.py.

Requirements: 1.1, 1.3, 1.4, 2.1 to 2.3, 3.1 to 3.5, 4.2 to 4.5, 5.1, 5.2,
6.6, 7.2 to 7.4, 8.1 to 8.4, 10.1 to 10.4, 10.7, 10.8
"""
import importlib
import io
import runpy
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import botocore.exceptions
import click
import pytest
import requests

# Add cli directory to path for imports
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'cli'))

from lib.gitops import Git

update = importlib.import_module('update')
UPDATE_SCRIPT = Path(__file__).resolve().parent.parent / 'cli' / 'update.py'

HEADLESS_ARGV = ['update.py', '--headless']
INTERACTIVE_ARGV = ['update.py']
CHANGED_STATUS = ' M cli/x.py\n'

# Answers for an interactive run that confirms every step
INTERACTIVE_ANSWERS = {
    "Type 'UPDATE'": 'UPDATE',
    'pull latest changes': 'NO',
    'CONTINUE/CANCEL': 'CONTINUE',
    'commit and push': 'YES',
    'commit message': 'chore: update',
}


def _run_main(argv, update_manager=None, construction_error=None):
    """Run update.main() with UpdateManager patched to a mock.

    Args:
        argv: Value for sys.argv, starting with the script name.
        update_manager: The mock returned by UpdateManager(...). A new
            MagicMock when None.
        construction_error: Optional side_effect for the UpdateManager call.

    Returns:
        The value returned by update.main().
    """
    manager = update_manager if update_manager is not None else MagicMock()
    with patch.object(sys, 'argv', argv), \
            patch.object(update, 'UpdateManager', return_value=manager) as manager_class:
        if construction_error is not None:
            manager_class.side_effect = construction_error
        return update.main()


def _prompt_answers(mapping):
    """Build a side_effect for Colorize.prompt.

    Args:
        mapping: Dict of prompt-text substring to answer. An answer that is an
            exception instance is raised.

    Returns:
        A function that returns the answer whose key is a substring of the
        prompt text, and fails the test on an unexpected prompt.
    """
    def side_effect(prompt_text, *args, **kwargs):
        for key, answer in mapping.items():
            if key in prompt_text:
                if isinstance(answer, BaseException):
                    raise answer
                return answer
        pytest.fail(f'Unexpected prompt: {prompt_text}')
    return side_effect


def _git_run(status_stdout='', fail_on=None):
    """Build a side_effect for subprocess.run.

    Args:
        status_stdout: The stdout of ``git status --porcelain``.
        fail_on: Git subcommand (``'pull'``, ``'status'``, ``'add'``,
            ``'commit'``, ``'push'``) that raises CalledProcessError.

    Returns:
        A function that returns an object with ``stdout`` and raises
        CalledProcessError for the first command whose second element equals
        ``fail_on``.
    """
    def side_effect(command, *args, **kwargs):
        if fail_on is not None and command[1] == fail_on:
            raise subprocess.CalledProcessError(1, command)
        return SimpleNamespace(stdout=status_stdout if command[1] == 'status' else '')
    return side_effect


def _spy(monkeypatch, name):
    """Record calls to a real GitOperationsManager method and still run it.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
        name: Name of the GitOperationsManager method.

    Returns:
        A MagicMock that records the call arguments (without ``self``).
    """
    original = getattr(update.GitOperationsManager, name)
    recorder = MagicMock()

    def wrapper(self, *args, **kwargs):
        recorder(*args, **kwargs)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(update.GitOperationsManager, name, wrapper)
    return recorder


def _git_commands(run_mock):
    return [call.args[0][:2] for call in run_mock.call_args_list]


@pytest.fixture
def zip_file(tmp_path):
    path = tmp_path / 'download.zip'
    path.write_bytes(b'zip')
    return path


@pytest.fixture
def manager(zip_file):
    mock = MagicMock()
    mock.download_zip.return_value = str(zip_file)
    mock.update_from_zip.return_value = True
    return mock


@pytest.fixture(autouse=True)
def log_mocks():
    """Keep the log files and the ConsoleAndLog stream out of these tests."""
    with patch.object(update, 'Log') as log, patch.object(update, 'ConsoleAndLog') as console:
        yield SimpleNamespace(log=log, console=console)


@pytest.fixture
def run_mock():
    with patch.object(update.subprocess, 'run', side_effect=_git_run()) as mock:
        yield mock


@pytest.fixture
def prompt_mock():
    with patch.object(update.Colorize, 'prompt',
                      side_effect=_prompt_answers(INTERACTIVE_ANSWERS)) as mock:
        yield mock


@pytest.fixture
def confirm_mock():
    with patch.object(update.click, 'confirm',
                      side_effect=AssertionError('unexpected click.confirm')) as mock:
        yield mock


def _output(capsys):
    captured = capsys.readouterr()
    return captured.out + captured.err


def _assert_cancelled(output, log_mocks):
    assert 'Operation cancelled by user' in output
    assert 'Unexpected error' not in output
    assert 'Update failed!' not in output
    log_mocks.log.info.assert_any_call('Operation cancelled by user')


def _assert_no_traceback_line(output):
    assert not any(line.lstrip().startswith('Traceback') for line in output.splitlines())


class TestMainExitStatus:
    """main() returns 0 for an applied update and 1 for every failure."""

    # ----- Applied update (2.1 to 2.3) -----

    def test_pushed_returns_0(self, manager, run_mock, capsys):
        run_mock.side_effect = _git_run(status_stdout=CHANGED_STATUS)
        assert _run_main(HEADLESS_ARGV, manager) == 0
        output = _output(capsys)
        assert 'Update completed successfully!' in output
        assert 'Changes successfully pushed to repository' in output
        assert 'No changes pushed' not in output
        assert ['git', 'push'] in _git_commands(run_mock)

    def test_nothing_to_commit_returns_0(self, manager, run_mock, capsys):
        assert _run_main(HEADLESS_ARGV, manager) == 0
        assert 'No changes pushed to repository.' in _output(capsys)
        assert ['git', 'commit'] not in _git_commands(run_mock)

    def test_push_declined_returns_0(self, manager, run_mock, prompt_mock, capsys):
        run_mock.side_effect = _git_run(status_stdout=CHANGED_STATUS)
        answers = dict(INTERACTIVE_ANSWERS)
        answers['commit and push'] = 'NO'
        prompt_mock.side_effect = _prompt_answers(answers)
        assert _run_main(INTERACTIVE_ARGV, manager) == 0
        assert 'No changes pushed to repository.' in _output(capsys)
        assert ['git', 'commit'] not in _git_commands(run_mock)

    # ----- Git pull (4.2 to 4.5) -----

    def test_pull_declined_returns_0_without_git_pull(
            self, manager, run_mock, prompt_mock, confirm_mock):
        assert _run_main(INTERACTIVE_ARGV, manager) == 0
        assert ['git', 'pull'] not in _git_commands(run_mock)
        manager.download_zip.assert_called_once()
        confirm_mock.assert_not_called()

    def test_pull_fails_headless_returns_1(self, manager, run_mock, confirm_mock, capsys):
        run_mock.side_effect = _git_run(fail_on='pull')
        assert _run_main(HEADLESS_ARGV, manager) == 1
        assert 'Failed to pull changes:' in _output(capsys)
        manager.download_zip.assert_not_called()
        confirm_mock.assert_not_called()

    def test_pull_fails_interactive_no_returns_1(
            self, manager, run_mock, prompt_mock, confirm_mock, capsys):
        run_mock.side_effect = _git_run(fail_on='pull')
        answers = dict(INTERACTIVE_ANSWERS)
        answers['pull latest changes'] = 'YES'
        prompt_mock.side_effect = _prompt_answers(answers)
        confirm_mock.side_effect = None
        confirm_mock.return_value = False
        assert _run_main(INTERACTIVE_ARGV, manager) == 1
        assert 'Failed to pull changes:' in _output(capsys)
        confirm_mock.assert_called_once_with('Continue despite git pull failure?', default=False)
        manager.download_zip.assert_not_called()

    def test_pull_fails_interactive_yes_returns_0(
            self, manager, run_mock, prompt_mock, confirm_mock, capsys):
        run_mock.side_effect = _git_run(fail_on='pull')
        answers = dict(INTERACTIVE_ANSWERS)
        answers['pull latest changes'] = 'YES'
        prompt_mock.side_effect = _prompt_answers(answers)
        confirm_mock.side_effect = None
        confirm_mock.return_value = True
        assert _run_main(INTERACTIVE_ARGV, manager) == 0
        assert 'Failed to pull changes:' in _output(capsys)
        confirm_mock.assert_called_once_with('Continue despite git pull failure?', default=False)
        manager.download_zip.assert_called_once()

    # ----- Download (5.1, 5.2) -----

    def test_download_returns_false_returns_1(self, manager, run_mock, monkeypatch, capsys):
        manager.download_zip.return_value = False
        final_confirm = _spy(monkeypatch, 'final_confirm_update')
        push = _spy(monkeypatch, 'push_changes')
        assert _run_main(HEADLESS_ARGV, manager) == 1
        assert 'Update failed!' in _output(capsys)
        final_confirm.assert_not_called()
        manager.update_from_zip.assert_not_called()
        push.assert_not_called()

    def test_download_raises_returns_1(self, manager, run_mock, monkeypatch, capsys):
        manager.download_zip.side_effect = click.UsageError('Invalid local path: /x.zip')
        push = _spy(monkeypatch, 'push_changes')
        assert _run_main(HEADLESS_ARGV, manager) == 1
        output = _output(capsys)
        assert 'Error initializing update manager' in output
        _assert_no_traceback_line(output)
        manager.update_from_zip.assert_not_called()
        push.assert_not_called()

    # ----- Extraction (6.6) -----

    def test_extraction_fails_returns_1(self, manager, run_mock, monkeypatch, capsys):
        manager.update_from_zip.return_value = False
        push = _spy(monkeypatch, 'push_changes')
        assert _run_main(HEADLESS_ARGV, manager) == 1
        assert 'Update failed!' in _output(capsys)
        push.assert_not_called()

    # ----- Commit and push (7.2 to 7.4) -----

    def test_commit_fails_returns_1(self, manager, run_mock, capsys):
        run_mock.side_effect = _git_run(status_stdout=CHANGED_STATUS, fail_on='commit')
        assert _run_main(HEADLESS_ARGV, manager) == 1
        output = _output(capsys)
        assert 'not committed' in output
        assert 'No changes pushed' not in output
        assert ['git', 'push'] not in _git_commands(run_mock)

    def test_push_fails_returns_1(self, manager, run_mock, capsys):
        run_mock.side_effect = _git_run(status_stdout=CHANGED_STATUS, fail_on='push')
        assert _run_main(HEADLESS_ARGV, manager) == 1
        output = _output(capsys)
        assert 'not pushed to main' in output
        assert 'No changes pushed' not in output

    # ----- Cancellation (3.1 to 3.5) -----

    def test_first_confirmation_not_update_returns_1(
            self, manager, run_mock, prompt_mock, monkeypatch, log_mocks):
        answers = dict(INTERACTIVE_ANSWERS)
        answers["Type 'UPDATE'"] = 'no'
        prompt_mock.side_effect = _prompt_answers(answers)
        pull = _spy(monkeypatch, 'pull_changes')
        assert _run_main(INTERACTIVE_ARGV, manager) == 1
        log_mocks.console.info.assert_any_call('Update cancelled by user.')
        pull.assert_not_called()
        manager.download_zip.assert_not_called()
        run_mock.assert_not_called()

    def test_final_confirmation_cancel_returns_1(
            self, manager, run_mock, prompt_mock, monkeypatch, capsys):
        answers = dict(INTERACTIVE_ANSWERS)
        answers['CONTINUE/CANCEL'] = 'CANCEL'
        prompt_mock.side_effect = _prompt_answers(answers)
        push = _spy(monkeypatch, 'push_changes')
        assert _run_main(INTERACTIVE_ARGV, manager) == 1
        assert 'Update cancelled.' in _output(capsys)
        manager.update_from_zip.assert_not_called()
        push.assert_not_called()

    def test_keyboard_interrupt_during_download_returns_1(
            self, manager, run_mock, monkeypatch, capsys, log_mocks):
        manager.download_zip.side_effect = KeyboardInterrupt
        push = _spy(monkeypatch, 'push_changes')
        assert _run_main(HEADLESS_ARGV, manager) == 1
        _assert_cancelled(_output(capsys), log_mocks)
        push.assert_not_called()

    def test_click_abort_at_final_prompt_returns_1(
            self, manager, run_mock, prompt_mock, capsys, log_mocks):
        answers = dict(INTERACTIVE_ANSWERS)
        answers['CONTINUE/CANCEL'] = click.Abort()
        prompt_mock.side_effect = _prompt_answers(answers)
        assert _run_main(INTERACTIVE_ARGV, manager) == 1
        output = _output(capsys)
        _assert_cancelled(output, log_mocks)
        assert 'Error during confirmation prompt' not in output
        manager.update_from_zip.assert_not_called()

    def test_cancellation_after_download_removes_temp_zip(
            self, manager, run_mock, zip_file, capsys, log_mocks):
        manager.update_from_zip.side_effect = KeyboardInterrupt
        assert zip_file.exists()
        assert _run_main(HEADLESS_ARGV, manager) == 1
        output = _output(capsys)
        _assert_cancelled(output, log_mocks)
        assert not zip_file.exists()
        assert 'Temporary zip file removed:' in output

    # ----- Construction and unexpected errors (8.1 to 8.4) -----

    @pytest.mark.parametrize(
        'error, expected_line',
        [
            (update.TokenRetrievalError('Token has expired'),
             'AWS authentication error: Token has expired'),
            (click.UsageError('target_dirs must be a list'),
             'Error: target_dirs must be a list'),
            (RuntimeError('boom'), 'Unexpected error: boom'),
            (botocore.exceptions.ProfileNotFound(profile='nope'), 'Unexpected error: '),
        ],
        ids=['token_retrieval_error', 'usage_error', 'runtime_error', 'profile_not_found'],
    )
    def test_construction_error_returns_1(self, error, expected_line, run_mock, capsys, log_mocks):
        assert _run_main(HEADLESS_ARGV, construction_error=error) == 1
        output = _output(capsys)
        assert expected_line in output
        _assert_no_traceback_line(output)
        # The traceback goes to the log only
        logged = '\n'.join(str(call.args[0]) for call in log_mocks.log.error.call_args_list)
        assert 'Traceback' in logged
        run_mock.assert_not_called()

    def test_unexpected_exception_later_returns_1(self, manager, run_mock, monkeypatch, capsys):
        monkeypatch.setattr(
            update.GitOperationsManager, 'push_changes', MagicMock(side_effect=RuntimeError('boom')))
        assert _run_main(HEADLESS_ARGV, manager) == 1
        output = _output(capsys)
        assert 'Unexpected error: boom' in output
        _assert_no_traceback_line(output)


class TestDryRun:
    """--dryrun prompts for nothing, runs no git command, and keeps a local zip.

    Requirements: 6.1 to 6.3, 6.6, 6.7, 6.9, 10.6, 10.9
    """

    @pytest.fixture(autouse=True)
    def no_prompts(self):
        """Fail the test if any prompt or confirmation is shown."""
        with patch.object(update.Colorize, 'prompt',
                          side_effect=AssertionError('unexpected Colorize.prompt')) as prompt, \
                patch.object(update.click, 'confirm',
                             side_effect=AssertionError('unexpected click.confirm')) as confirm:
            yield SimpleNamespace(prompt=prompt, confirm=confirm)

    @staticmethod
    def _logged_info(log_mocks):
        return '\n'.join(str(call.args[0]) for call in log_mocks.log.info.call_args_list)

    @staticmethod
    def _console_info(log_mocks):
        return [call.args[0] for call in log_mocks.console.info.call_args_list]

    def test_interactive_clean_returns_0_without_prompts_or_git(
            self, manager, run_mock, monkeypatch, no_prompts, log_mocks):
        manager.src_type = 'github'
        confirm_update = _spy(monkeypatch, 'confirm_update')
        final_confirm = _spy(monkeypatch, 'final_confirm_update')
        pull = _spy(monkeypatch, 'pull_changes')
        push = _spy(monkeypatch, 'push_changes')
        assert _run_main(['update.py', '--dryrun'], manager) == 0
        confirm_update.assert_not_called()
        final_confirm.assert_not_called()
        pull.assert_not_called()
        push.assert_not_called()
        no_prompts.prompt.assert_not_called()
        no_prompts.confirm.assert_not_called()
        run_mock.assert_not_called()
        console_lines = self._console_info(log_mocks)
        assert update.DRYRUN_PULL_TEXT in console_lines
        assert update.DRYRUN_PUSH_TEXT in console_lines
        manager.update_from_zip.assert_called_once()

    def test_interactive_extraction_fails_returns_1_without_git(
            self, manager, run_mock, log_mocks, capsys):
        manager.src_type = 'github'
        manager.update_from_zip.return_value = False
        assert _run_main(['update.py', '--dryrun'], manager) == 1
        run_mock.assert_not_called()
        console_lines = self._console_info(log_mocks)
        assert update.DRYRUN_PULL_TEXT in console_lines
        assert update.DRYRUN_PUSH_TEXT not in console_lines
        assert 'Update failed!' in _output(capsys)

    def test_headless_clean_returns_0_without_git(self, manager, run_mock, log_mocks):
        manager.src_type = 'github'
        assert _run_main(['update.py', '--headless', '--dryrun'], manager) == 0
        run_mock.assert_not_called()
        console_lines = self._console_info(log_mocks)
        assert update.DRYRUN_PULL_TEXT in console_lines
        assert update.DRYRUN_PUSH_TEXT in console_lines

    @pytest.mark.parametrize(
        'outcome, expected_code',
        [(True, 0), (False, 1), (KeyboardInterrupt, 1)],
        ids=['clean', 'failure', 'keyboard_interrupt'],
    )
    def test_local_source_zip_is_kept(
            self, outcome, expected_code, manager, run_mock, zip_file, capsys, log_mocks):
        manager.src_type = 'local'
        if outcome is KeyboardInterrupt:
            manager.update_from_zip.side_effect = KeyboardInterrupt
        else:
            manager.update_from_zip.return_value = outcome
        assert _run_main(['update.py', '--headless', '--dryrun'], manager) == expected_code
        assert zip_file.exists()
        assert zip_file.read_bytes() == b'zip'
        assert 'Temporary zip file removed' not in _output(capsys)
        assert 'Temporary zip file' not in self._logged_info(log_mocks)
        run_mock.assert_not_called()

    def test_github_source_zip_is_removed(self, manager, run_mock, zip_file, capsys, log_mocks):
        manager.src_type = 'github'
        assert _run_main(['update.py', '--headless', '--dryrun'], manager) == 0
        assert not zip_file.exists()
        assert 'Temporary zip file removed:' in _output(capsys)
        assert 'Temporary zip file' in self._logged_info(log_mocks)
        run_mock.assert_not_called()

    def test_normal_run_local_source_zip_is_removed(
            self, manager, run_mock, zip_file, capsys):
        manager.src_type = 'local'
        assert _run_main(HEADLESS_ARGV, manager) == 0
        assert not zip_file.exists()
        assert 'Temporary zip file removed:' in _output(capsys)


def _snapshot_cli_files():
    """Return the files under cli/ except logs and bytecode caches."""
    cli_dir = UPDATE_SCRIPT.parent
    return {
        (path.relative_to(cli_dir), path.stat().st_mtime_ns, path.stat().st_size)
        for path in cli_dir.rglob('*')
        if path.is_file() and 'logs' not in path.parts and '__pycache__' not in path.parts
    }


def _github_zip_response():
    """Build a fake requests response that holds a GitHub-style zip."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('repo-main/cli/x.py', 'print("x")\n')
    return SimpleNamespace(content=buffer.getvalue(), raise_for_status=lambda: None)


class TestEntryPoint:
    """The ``if __name__ == '__main__'`` block exits with the status main() returns."""

    @pytest.mark.parametrize(
        'download_fails, expected_code',
        [(True, 1), (False, 0)],
        ids=['failed_download', 'applied_update'],
    )
    def test_entry_point_exit_status(
            self, download_fails, expected_code, run_mock, tmp_path, monkeypatch):
        # run_path builds a fresh namespace, so update.UpdateManager cannot be
        # patched. Patch what that namespace imports instead. The namespace
        # imports the same lib.gitops.Git class from sys.modules, so patching
        # get_repo_root on it applies there, like the branch_check patch.
        # The repository root and the working directory are separate temporary
        # directories, so nothing lands in the checkout.
        repo_root = tmp_path / 'root'
        repo_root.mkdir()
        cwd = tmp_path / 'cwd'
        cwd.mkdir()
        monkeypatch.chdir(cwd)
        # The fresh namespace imports the same tempfile module, so the
        # downloaded zip is written under tmp_path, not the system temp directory
        temp_dir = tmp_path / 'tempdir'
        temp_dir.mkdir()
        monkeypatch.setattr(tempfile, 'tempdir', str(temp_dir))
        settings = {'updates': {
            'source': 'https://github.com/63klabs/atlantis-sam-config-scripts',
            'ver': 'commit:latest',
            'target_dirs': ['cli'],
        }}
        loader = MagicMock()
        loader.return_value.load_settings.return_value = settings
        if download_fails:
            get_kwargs = {'side_effect': requests.ConnectionError('no network')}
        else:
            get_kwargs = {'return_value': _github_zip_response()}
        before = _snapshot_cli_files()

        with patch.object(sys, 'argv', ['update.py', '--headless', '--dryrun']), \
                patch('lib.atlantis.DefaultsLoader', loader), \
                patch('lib.aws_session.AWSSessionManager') as session, \
                patch.object(Git, 'get_repo_root', return_value=repo_root), \
                patch('lib.tools.Colorize.prompt',
                      side_effect=AssertionError('unexpected Colorize.prompt')) as prompt_mock, \
                patch('click.confirm',
                      side_effect=AssertionError('unexpected click.confirm')) as confirm_mock, \
                patch('requests.get', **get_kwargs) as get_mock:
            with pytest.raises(SystemExit) as exit_info:
                runpy.run_path(str(UPDATE_SCRIPT), run_name='__main__')

        assert exit_info.value.code == expected_code
        loader.return_value.load_settings.assert_called_once()
        session.assert_called_once()
        get_mock.assert_called_once()
        assert get_mock.call_args.args[0].startswith('https://github.com/63klabs/')
        # A dry run shows no prompt and runs no git command
        prompt_mock.assert_not_called()
        confirm_mock.assert_not_called()
        forbidden = {'pull', 'status', 'add', 'commit', 'push'}
        assert not [command for command in _git_commands(run_mock)
                    if command[0] == 'git' and command[1] in forbidden]
        # The dry run creates no file or directory under the root or the
        # working directory, and no file under cli/ in the repository changed
        assert not (repo_root / 'cli').exists()
        assert not (repo_root / 'docs').exists()
        assert list(repo_root.iterdir()) == []
        assert list(cwd.iterdir()) == []
        assert _snapshot_cli_files() == before
        # No temporary zip is left behind after a failed or applied update
        assert list(temp_dir.glob('*.zip')) == []
