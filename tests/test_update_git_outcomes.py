"""Unit tests for the git outcome types in cli/update.py.

Feature: update-py-always-exits-with-status-0-even-when
Covers PullOutcome and PushOutcome. These tests need no AWS, git, or network
access.

Requirements: 4.1, 7.1, 10.6
"""
import importlib
import sys
from pathlib import Path

import pytest

# Add cli directory to path for imports
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'cli'))

update = importlib.import_module('update')

ALL_OUTCOMES = list(update.PullOutcome) + list(update.PushOutcome)


class TestGitOutcomeTypes:
    """Every non-success git outcome is falsy and distinct."""

    @pytest.mark.parametrize('outcome', ALL_OUTCOMES, ids=lambda member: str(member))
    def test_outcome_member_is_falsy(self, outcome):
        assert not outcome
        assert bool(outcome) is False

    def test_pull_outcome_members_are_distinct(self):
        members = list(update.PullOutcome)

        assert len(members) == 2
        assert len(set(members)) == len(members)
        assert update.PullOutcome.DECLINED is not update.PullOutcome.FAILED

    def test_push_outcome_members_are_distinct(self):
        members = list(update.PushOutcome)

        assert len(members) == 4
        assert len(set(members)) == len(members)

    def test_pull_and_push_members_with_the_same_name_are_distinct(self):
        assert update.PullOutcome.DECLINED is not update.PushOutcome.DECLINED
        assert update.PullOutcome.DECLINED != update.PushOutcome.DECLINED

    def test_all_members_across_both_types_are_distinct(self):
        assert len(set(ALL_OUTCOMES)) == len(ALL_OUTCOMES)


# ---------------------------------------------------------------------------
# GitOperationsManager methods (task 4.4)
# ---------------------------------------------------------------------------
# subprocess.run, Colorize.prompt, ConsoleAndLog, and Log are patched, so no
# git command, prompt, or log file is used.
# Requirements: 3.4, 4.1, 4.2, 7.1 to 7.3, 10.6, 10.8

import subprocess  # noqa: E402
from unittest.mock import MagicMock, patch  # noqa: E402

import click  # noqa: E402

COMMIT_FAILED_TEXT = 'The files were updated locally but not committed.'
PUSH_FAILED_TEXT = 'The update was committed locally but not pushed to main.'
STATUS_WITH_CHANGES = ' M cli/config.py\n'


def _completed(stdout=''):
    """Return an object that looks like the result of git status."""
    result = MagicMock()
    result.stdout = stdout
    return result


def _git_run(status_stdout=STATUS_WITH_CHANGES, fail_on=None):
    """Build a subprocess.run side effect that fails on one git command.

    Args:
        status_stdout: Text returned by ``git status --porcelain``.
        fail_on: Git subcommand (``'status'``, ``'add'``, ``'commit'``,
            ``'push'``, ``'pull'``) that raises ``CalledProcessError``.
    """
    def run(command, *args, **kwargs):
        if command[1] == fail_on:
            raise subprocess.CalledProcessError(1, command)
        return _completed(status_stdout) if command[1] == 'status' else None
    return run


def _prompt_answers(**answers):
    """Return a Colorize.prompt side effect keyed by a prompt text fragment."""
    mapping = {
        'pull latest changes': answers.get('pull', 'YES'),
        'commit and push': answers.get('push', 'YES'),
        'commit message': answers.get('message', 'chore: update'),
    }

    def prompt(text, *args, **kwargs):
        for fragment, answer in mapping.items():
            if fragment in text:
                return answer
        raise AssertionError(f'Unexpected prompt: {text}')
    return prompt


def _git_calls(run_mock):
    return [call.args[0][1] for call in run_mock.call_args_list]


class TestPullChangesOutcomes:
    """pull_changes() reports pulled, declined, and failed distinctly."""

    def test_headless_success_returns_true(self):
        with patch.object(update.subprocess, 'run') as run_mock, \
                patch.object(update, 'ConsoleAndLog'):
            result = update.GitOperationsManager(headless=True).pull_changes()

        assert result is True
        assert _git_calls(run_mock) == ['pull']

    def test_interactive_no_returns_declined_without_git_call(self):
        with patch.object(update.subprocess, 'run') as run_mock, \
                patch.object(update.Colorize, 'prompt', return_value='NO'), \
                patch.object(update, 'ConsoleAndLog'):
            result = update.GitOperationsManager(headless=False).pull_changes()

        assert result is update.PullOutcome.DECLINED
        run_mock.assert_not_called()

    def test_failing_git_pull_returns_failed_and_reports_error(self, capsys):
        with patch.object(update.subprocess, 'run',
                          side_effect=_git_run(fail_on='pull')), \
                patch.object(update, 'Log') as log_mock, \
                patch.object(update, 'ConsoleAndLog'):
            result = update.GitOperationsManager(headless=True).pull_changes()

        assert result is update.PullOutcome.FAILED
        assert 'Failed to pull changes:' in capsys.readouterr().out
        logged = [str(call.args[0]) for call in log_mock.error.call_args_list]
        assert any('Failed to pull changes:' in line for line in logged)


class TestPushChangesOutcomes:
    """push_changes() reports each result in requirement 7.1 distinctly."""

    @staticmethod
    def _push(headless, run_side_effect, prompt_side_effect=None):
        with patch.object(update.subprocess, 'run',
                          side_effect=run_side_effect) as run_mock, \
                patch.object(update.Colorize, 'prompt',
                             side_effect=prompt_side_effect) as prompt_mock, \
                patch.object(update, 'Log'), \
                patch.object(update, 'ConsoleAndLog'):
            result = update.GitOperationsManager(headless=headless).push_changes()
        return result, run_mock, prompt_mock

    def test_success_returns_true_and_prints_success(self, capsys):
        result, run_mock, _ = self._push(True, _git_run())

        assert result is True
        assert _git_calls(run_mock) == ['status', 'add', 'commit', 'push']
        assert 'Changes successfully pushed to repository' in capsys.readouterr().out

    def test_empty_status_returns_no_changes(self):
        result, run_mock, _ = self._push(True, _git_run(status_stdout=''))

        assert result is update.PushOutcome.NO_CHANGES
        assert _git_calls(run_mock) == ['status']

    def test_interactive_no_returns_declined(self):
        result, run_mock, _ = self._push(
            False, _git_run(), _prompt_answers(push='NO'))

        assert result is update.PushOutcome.DECLINED
        assert _git_calls(run_mock) == ['status']

    @pytest.mark.parametrize('failing, expected_calls', [
        ('status', ['status']),
        ('add', ['status', 'add']),
        ('commit', ['status', 'add', 'commit']),
    ])
    def test_commit_side_failure_returns_commit_failed(
            self, failing, expected_calls, capsys):
        result, run_mock, _ = self._push(True, _git_run(fail_on=failing))

        assert result is update.PushOutcome.COMMIT_FAILED
        assert _git_calls(run_mock) == expected_calls  # no later git call
        output = capsys.readouterr().out
        assert COMMIT_FAILED_TEXT in output
        assert PUSH_FAILED_TEXT not in output

    def test_failing_git_push_returns_push_failed(self, capsys):
        result, run_mock, _ = self._push(True, _git_run(fail_on='push'))

        assert result is update.PushOutcome.PUSH_FAILED
        assert _git_calls(run_mock) == ['status', 'add', 'commit', 'push']
        output = capsys.readouterr().out
        assert PUSH_FAILED_TEXT in output
        assert COMMIT_FAILED_TEXT not in output
        assert 'Changes successfully pushed' not in output


class TestReportGitFailure:
    """_report_git_failure() prints two lines and logs the traceback only."""

    def test_traceback_goes_to_log_and_not_to_console(self, capsys):
        with patch.object(update, 'Log') as log_mock:
            try:
                raise subprocess.CalledProcessError(
                    1, ['git', 'push', 'origin', 'main'])
            except subprocess.CalledProcessError as error:
                update.GitOperationsManager._report_git_failure(
                    'Failed to push changes', PUSH_FAILED_TEXT, error)

        output = capsys.readouterr().out
        assert 'Failed to push changes:' in output
        assert PUSH_FAILED_TEXT in output
        assert 'Traceback' not in output

        logged = [str(call.args[0]) for call in log_mock.error.call_args_list]
        assert any('Traceback (most recent call last)' in line for line in logged)
        assert any(PUSH_FAILED_TEXT == line for line in logged)


class TestFinalConfirmUpdateCancellation:
    """final_confirm_update() lets Ctrl+C and end of input through."""

    @pytest.mark.parametrize('raised', [click.Abort, KeyboardInterrupt])
    def test_reraises_and_does_not_report_prompt_error(self, raised, capsys):
        with patch.object(update.Colorize, 'prompt', side_effect=raised()), \
                patch.object(update, 'Log') as log_mock:
            with pytest.raises(raised):
                update.GitOperationsManager(headless=False).final_confirm_update()

        assert 'Error during confirmation prompt' not in capsys.readouterr().out
        logged = [str(call) for call in log_mock.error.call_args_list]
        assert not any('Error during confirmation prompt' in line for line in logged)

    def test_other_prompt_error_is_still_reported_and_returns_false(self, capsys):
        with patch.object(update.Colorize, 'prompt',
                          side_effect=RuntimeError('boom')), \
                patch.object(update, 'Log'):
            result = update.GitOperationsManager(headless=False).final_confirm_update()

        assert result is False
        assert 'Error during confirmation prompt: boom' in capsys.readouterr().out
