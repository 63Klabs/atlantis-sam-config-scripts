"""Unit tests for the branch check in cli/lib/gitops.py.

Covers the required branch constant, the repository root, reading the
current branch with git mocked through subprocess.run, and the exit method and
message helpers.

Requirements: 1.1, 1.2, 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 3.1, 3.2, 3.3, 3.4, 3.5,
3.6, 3.7, 3.8, 8.3, 8.4, 8.5, 8.9
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import click
import pytest

# Add cli/ to path so gitops.py can resolve its relative imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'cli'))

import lib.gitops
from lib.gitops import (
    Git,
    GitBranchError,
    REQUIRED_BRANCH,
    Strings,
    _get_blocked_state_log_text,
    _get_blocked_state_paragraphs,
)


@pytest.fixture(autouse=True)
def mock_logger():
    """Mock the Log class to avoid logger initialization requirement."""
    with patch("lib.gitops.Log") as mock_log:
        yield mock_log


def _git_result(stdout):
    """Build a successful subprocess.run result with the given stdout."""
    return MagicMock(returncode=0, stdout=stdout, stderr="")


class TestRequiredBranchConstant:
    """Tests for REQUIRED_BRANCH (Req 1.1)."""

    def test_required_branch_is_main(self):
        assert REQUIRED_BRANCH == "main"


class TestGetRepoRoot:
    """Tests for Git.get_repo_root() (Req 1.2)."""

    def test_equals_third_parent_of_gitops_file(self):
        expected = Path(lib.gitops.__file__).resolve().parents[2]
        assert Git.get_repo_root() == expected

    def test_returns_path_object(self):
        assert isinstance(Git.get_repo_root(), Path)

    def test_contains_gitops_file(self):
        gitops_file = Git.get_repo_root() / "cli" / "lib" / "gitops.py"
        assert gitops_file.is_file()


class TestGetCurrentBranch:
    """Tests for Git.get_current_branch() return values (Req 2.1 to 2.3, 8.3)."""

    @patch("lib.gitops.subprocess.run")
    def test_main_returns_main(self, mock_run):
        mock_run.return_value = _git_result("main\n")

        assert Git.get_current_branch() == "main"

    @patch("lib.gitops.subprocess.run")
    def test_other_branch_returns_that_name(self, mock_run):
        mock_run.return_value = _git_result("feature-x\n")

        assert Git.get_current_branch() == "feature-x"

    @patch("lib.gitops.subprocess.run")
    @pytest.mark.parametrize("output", ["", "\n"])
    def test_empty_output_returns_none(self, mock_run, output):
        mock_run.return_value = _git_result(output)

        assert Git.get_current_branch() is None

    @patch("lib.gitops.subprocess.run")
    def test_runs_exact_command_in_repo_root(self, mock_run):
        mock_run.return_value = _git_result("main\n")

        Git.get_current_branch()

        mock_run.assert_called_once_with(
            ['git', 'branch', '--show-current'],
            cwd=Git.get_repo_root(),
            capture_output=True,
            text=True,
            check=True,
        )


class TestGetCurrentBranchErrors:
    """Tests for Git.get_current_branch() error mapping (Req 2.4, 2.5, 8.3)."""

    @patch("lib.gitops.subprocess.run")
    def test_called_process_error_maps_to_not_repository(self, mock_run):
        original = subprocess.CalledProcessError(
            128,
            ['git', 'branch', '--show-current'],
            stderr="fatal: not a git repository\n",
        )
        mock_run.side_effect = original

        with pytest.raises(GitBranchError) as exc_info:
            Git.get_current_branch()

        error = exc_info.value
        assert error.reason == GitBranchError.NOT_REPOSITORY
        assert error.reason == "not_repository"
        assert error.detail == "fatal: not a git repository"
        assert error.__cause__ is original

    @patch("lib.gitops.subprocess.run")
    def test_called_process_error_detail_is_stripped(self, mock_run):
        mock_run.side_effect = subprocess.CalledProcessError(
            128, ['git'], stderr="  fatal: not a git repository\n\n"
        )

        with pytest.raises(GitBranchError) as exc_info:
            Git.get_current_branch()

        assert exc_info.value.detail == "fatal: not a git repository"

    @patch("lib.gitops.subprocess.run")
    def test_called_process_error_with_no_stderr_gives_empty_detail(self, mock_run):
        mock_run.side_effect = subprocess.CalledProcessError(128, ['git'], stderr=None)

        with pytest.raises(GitBranchError) as exc_info:
            Git.get_current_branch()

        assert exc_info.value.reason == GitBranchError.NOT_REPOSITORY
        assert exc_info.value.detail == ""

    @patch("lib.gitops.subprocess.run")
    def test_file_not_found_maps_to_git_not_found(self, mock_run):
        original = FileNotFoundError(2, "No such file or directory: 'git'")
        mock_run.side_effect = original

        with pytest.raises(GitBranchError) as exc_info:
            Git.get_current_branch()

        error = exc_info.value
        assert error.reason == GitBranchError.GIT_NOT_FOUND
        assert error.reason == "git_not_found"
        assert error.detail == ""
        assert error.__cause__ is original

    @patch("lib.gitops.subprocess.run")
    def test_error_message_is_reason_without_detail(self, mock_run):
        mock_run.side_effect = subprocess.CalledProcessError(
            128, ['git'], stderr="fatal: detected dubious ownership"
        )

        with pytest.raises(GitBranchError) as exc_info:
            Git.get_current_branch()

        assert str(exc_info.value) == "not_repository"

    @patch("lib.gitops.subprocess.run")
    def test_other_os_errors_are_not_mapped(self, mock_run):
        mock_run.side_effect = PermissionError("git is not executable")

        with pytest.raises(PermissionError):
            Git.get_current_branch()


class TestGetCurrentBranchHasNoSideEffects:
    """Git.get_current_branch() must only read git (Req 2.6)."""

    @patch("lib.gitops.subprocess.run")
    def test_prints_nothing_and_does_not_exit(self, mock_run, capsys, mock_logger):
        mock_run.return_value = _git_result("feature-x\n")

        Git.get_current_branch()

        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == ""
        mock_logger.error.assert_not_called()


# ---------------------------------------------------------------------------
# Exit method and message helpers (Req 3.1 to 3.8, 8.4, 8.5)
# ---------------------------------------------------------------------------

DUBIOUS_OWNERSHIP_DETAIL = "fatal: detected dubious ownership in repository at '/srv/sam-config'"

NAMED_BRANCH_PARAGRAPHS = [
    ["CANNOT RUN SCRIPTS ON BRANCHES OTHER THAN MAIN!"],
    [
        "Scripts MUST run from the 'main' branch of this SAM config repository.",
        "Current branch: feature-x",
    ],
    ["There should be only one branch: 'main'"],
    [
        "Please switch to the main branch before continuing, and have an account "
        "administrator delete the extra branch."
    ],
]

DETACHED_HEAD_PARAGRAPHS = [
    ["CANNOT RUN SCRIPTS ON BRANCHES OTHER THAN MAIN!"],
    [
        "Scripts MUST run from the 'main' branch of this SAM config repository.",
        "Current branch: (detached HEAD)",
    ],
    ["There should be only one branch: 'main'"],
    ["Please check out the main branch before continuing, for example with: git checkout main"],
]

NOT_REPOSITORY_PARAGRAPHS = [
    ["CANNOT DETERMINE THE GIT BRANCH!"],
    ["This directory is not a git repository, or git could not read it."],
    [
        "Scripts MUST run from a clone of your organization's SAM config repository "
        "with the 'main' branch checked out."
    ],
]

GIT_NOT_FOUND_PARAGRAPHS = [
    ["CANNOT DETERMINE THE GIT BRANCH!"],
    ["The git command was not found. Install git and make sure it is on your PATH."],
    [
        "Scripts MUST run from a clone of your organization's SAM config repository "
        "with the 'main' branch checked out."
    ],
]

# (id, branch returned, error raised, detail, expected paragraphs)
BLOCKED_STATES = [
    pytest.param("feature-x", None, NAMED_BRANCH_PARAGRAPHS, id="feature-x"),
    pytest.param(None, None, DETACHED_HEAD_PARAGRAPHS, id="detached-head"),
    pytest.param(
        None,
        GitBranchError(GitBranchError.NOT_REPOSITORY, DUBIOUS_OWNERSHIP_DETAIL),
        NOT_REPOSITORY_PARAGRAPHS,
        id="not_repository",
    ),
    pytest.param(
        None,
        GitBranchError(GitBranchError.GIT_NOT_FOUND),
        GIT_NOT_FOUND_PARAGRAPHS,
        id="git_not_found",
    ),
]


def _patch_branch(branch, error):
    """Patch Git.get_current_branch to return a branch or raise an error."""
    if error is not None:
        return patch.object(Git, "get_current_branch", side_effect=error)
    return patch.object(Git, "get_current_branch", return_value=branch)


def _normalize(text):
    """Strip styling and collapse whitespace so wrapped paragraphs compare equal."""
    return " ".join(click.unstyle(text).split())


def _log_messages(mock_logger):
    """Return the first positional argument of every Log.error call."""
    return [call.args[0] for call in mock_logger.error.call_args_list]


def _interactive_blocks(output):
    """Split interactive output into (border lines, blocks of text lines).

    Blocks are runs of non-blank lines between the two borders. Returns the
    unstyled lines of the whole output as well, so callers can check the
    blank-line framing.
    """
    lines = click.unstyle(output).split("\n")
    border_indexes = [i for i, line in enumerate(lines) if line and set(line) == {"*"}]
    blocks = []
    if len(border_indexes) == 2:
        inner = lines[border_indexes[0] + 1:border_indexes[1]]
        current = []
        for line in inner:
            if line.strip():
                current.append(line)
            elif current:
                blocks.append(current)
                current = []
        if current:
            blocks.append(current)
    return lines, border_indexes, blocks


@pytest.mark.real_branch_check
class TestExitOnRequiredBranch:
    """On main the check returns silently in both modes (Req 3.1, 8.4)."""

    @pytest.mark.parametrize("headless", [False, True])
    def test_returns_none_without_output_or_error_log(self, headless, capsys, mock_logger):
        with patch.object(Git, "get_current_branch", return_value="main"):
            result = Git.exit_if_not_on_required_branch(headless=headless)

        captured = capsys.readouterr()
        assert result is None
        assert captured.out == ""
        assert captured.err == ""
        mock_logger.error.assert_not_called()

    def test_default_mode_is_interactive_and_silent_on_main(self, capsys, mock_logger):
        with patch.object(Git, "get_current_branch", return_value="main"):
            assert Git.exit_if_not_on_required_branch() is None

        assert capsys.readouterr().out == ""
        mock_logger.error.assert_not_called()


@pytest.mark.real_branch_check
class TestInteractiveBlockedOutput:
    """Interactive banner for each blocked state (Req 3.2, 3.4 to 3.6, 8.4)."""

    @pytest.mark.parametrize("branch, error, paragraphs", BLOCKED_STATES)
    def test_exits_with_status_one(self, branch, error, paragraphs, capsys):
        with _patch_branch(branch, error), pytest.raises(SystemExit) as exc_info:
            Git.exit_if_not_on_required_branch()

        assert exc_info.value.code == 1

    @pytest.mark.parametrize("branch, error, paragraphs", BLOCKED_STATES)
    def test_banner_has_two_border_lines(self, branch, error, paragraphs, capsys):
        with _patch_branch(branch, error), pytest.raises(SystemExit):
            Git.exit_if_not_on_required_branch()

        lines, border_indexes, _ = _interactive_blocks(capsys.readouterr().out)

        assert len(border_indexes) == 2
        # Blank line before the opening border and after the closing border
        assert lines[border_indexes[0] - 1] == ""
        assert lines[border_indexes[1] + 1] == ""
        assert border_indexes[0] == 1

    @pytest.mark.parametrize("branch, error, paragraphs", BLOCKED_STATES)
    def test_paragraphs_appear_in_order_separated_by_blank_lines(
        self, branch, error, paragraphs, capsys
    ):
        with _patch_branch(branch, error), pytest.raises(SystemExit):
            Git.exit_if_not_on_required_branch()

        output = capsys.readouterr().out
        _, _, blocks = _interactive_blocks(output)

        expected = [_normalize(" ".join(paragraph)) for paragraph in paragraphs]
        actual = [_normalize("\n".join(block)) for block in blocks]
        assert actual == expected

    @pytest.mark.parametrize("branch, error, paragraphs", BLOCKED_STATES)
    def test_no_consecutive_blank_lines_between_borders(self, branch, error, paragraphs, capsys):
        with _patch_branch(branch, error), pytest.raises(SystemExit):
            Git.exit_if_not_on_required_branch()

        lines, border_indexes, _ = _interactive_blocks(capsys.readouterr().out)
        inner = lines[border_indexes[0] + 1:border_indexes[1]]

        assert inner[0] != "" and inner[-1] != ""
        assert all(not (a == "" and b == "") for a, b in zip(inner, inner[1:]))

    @pytest.mark.parametrize("branch, error, paragraphs", BLOCKED_STATES)
    def test_state_is_logged_at_error_level(self, branch, error, paragraphs, capsys, mock_logger):
        with _patch_branch(branch, error), pytest.raises(SystemExit):
            Git.exit_if_not_on_required_branch()

        messages = _log_messages(mock_logger)
        assert messages, "expected at least one Log.error call"
        assert messages[0].startswith("Branch check failed:")

    @pytest.mark.parametrize("branch, error, paragraphs", BLOCKED_STATES)
    def test_break_lines_never_receives_a_newline(self, branch, error, paragraphs, capsys):
        with patch.object(Strings, "break_lines", wraps=Strings.break_lines) as spy:
            with _patch_branch(branch, error), pytest.raises(SystemExit):
                Git.exit_if_not_on_required_branch()

        assert spy.call_count == sum(len(paragraph) for paragraph in paragraphs)
        for call in spy.call_args_list:
            assert "\n" not in call.args[0]


@pytest.mark.real_branch_check
class TestHeadlessBlockedOutput:
    """Headless message for each blocked state (Req 3.2, 3.7, 8.4)."""

    @pytest.mark.parametrize("branch, error, paragraphs", BLOCKED_STATES)
    def test_writes_nothing_to_standard_output(self, branch, error, paragraphs, capsys):
        with _patch_branch(branch, error), pytest.raises(SystemExit):
            Git.exit_if_not_on_required_branch(headless=True)

        assert capsys.readouterr().out == ""

    @pytest.mark.parametrize("branch, error, paragraphs", BLOCKED_STATES)
    def test_exit_code_is_a_string(self, branch, error, paragraphs):
        with _patch_branch(branch, error), pytest.raises(SystemExit) as exc_info:
            Git.exit_if_not_on_required_branch(headless=True)

        assert isinstance(exc_info.value.code, str)

    @pytest.mark.parametrize("branch, error, paragraphs", BLOCKED_STATES)
    def test_every_line_has_error_prefix_and_matches_paragraph_lines(
        self, branch, error, paragraphs
    ):
        with _patch_branch(branch, error), pytest.raises(SystemExit) as exc_info:
            Git.exit_if_not_on_required_branch(headless=True)

        lines = exc_info.value.code.split("\n")
        assert all(line.startswith("Error: ") for line in lines)
        expected = [line for paragraph in paragraphs for line in paragraph]
        assert [line[len("Error: "):] for line in lines] == expected

    @pytest.mark.parametrize("branch, error, paragraphs", BLOCKED_STATES)
    def test_no_blank_lines_borders_or_escape_codes(self, branch, error, paragraphs):
        with _patch_branch(branch, error), pytest.raises(SystemExit) as exc_info:
            Git.exit_if_not_on_required_branch(headless=True)

        message = exc_info.value.code
        assert "\x1b" not in message
        for line in message.split("\n"):
            assert line.strip() != ""
            assert not line.startswith("*")
            assert "****" not in line

    @pytest.mark.parametrize("branch, error, paragraphs", BLOCKED_STATES)
    def test_state_is_logged_at_error_level(self, branch, error, paragraphs, mock_logger):
        with _patch_branch(branch, error), pytest.raises(SystemExit):
            Git.exit_if_not_on_required_branch(headless=True)

        messages = _log_messages(mock_logger)
        assert messages
        assert messages[0].startswith("Branch check failed:")

    def test_break_lines_is_not_used(self):
        with patch.object(Strings, "break_lines", wraps=Strings.break_lines) as spy:
            with _patch_branch("feature-x", None), pytest.raises(SystemExit):
                Git.exit_if_not_on_required_branch(headless=True)

        spy.assert_not_called()


@pytest.mark.real_branch_check
class TestLoggedStateText:
    """The first Log.error entry names the state (Req 3.2)."""

    def test_named_branch(self, mock_logger):
        with _patch_branch("feature-x", None), pytest.raises(SystemExit):
            Git.exit_if_not_on_required_branch()

        assert _log_messages(mock_logger) == [
            "Branch check failed: current branch is 'feature-x', required branch is 'main'"
        ]

    def test_detached_head(self, mock_logger):
        with _patch_branch(None, None), pytest.raises(SystemExit):
            Git.exit_if_not_on_required_branch()

        assert _log_messages(mock_logger) == [
            "Branch check failed: detached HEAD, required branch is 'main'"
        ]

    def test_git_not_found(self, mock_logger):
        with _patch_branch(None, GitBranchError(GitBranchError.GIT_NOT_FOUND)), pytest.raises(SystemExit):
            Git.exit_if_not_on_required_branch()

        assert _log_messages(mock_logger) == ["Branch check failed: git not found"]

    def test_not_repository_names_state(self, mock_logger):
        with _patch_branch(None, GitBranchError(GitBranchError.NOT_REPOSITORY)), pytest.raises(SystemExit):
            Git.exit_if_not_on_required_branch()

        messages = _log_messages(mock_logger)
        assert len(messages) == 1
        assert messages[0].startswith("Branch check failed: not a git repository")


@pytest.mark.real_branch_check
class TestGitDetailIsLoggedOnly:
    """Git stderr goes to the log, never to the banner or exit message (Req 3.2, 3.8, 8.5)."""

    @pytest.mark.parametrize("headless", [False, True])
    def test_detail_is_in_a_log_entry(self, headless, mock_logger):
        error = GitBranchError(GitBranchError.NOT_REPOSITORY, DUBIOUS_OWNERSHIP_DETAIL)

        with _patch_branch(None, error), pytest.raises(SystemExit):
            Git.exit_if_not_on_required_branch(headless=headless)

        messages = _log_messages(mock_logger)
        assert len(messages) == 2
        assert DUBIOUS_OWNERSHIP_DETAIL in messages[1]
        assert DUBIOUS_OWNERSHIP_DETAIL not in messages[0]

    def test_detail_not_in_interactive_output(self, capsys):
        error = GitBranchError(GitBranchError.NOT_REPOSITORY, DUBIOUS_OWNERSHIP_DETAIL)

        with _patch_branch(None, error), pytest.raises(SystemExit):
            Git.exit_if_not_on_required_branch()

        captured = capsys.readouterr()
        assert "dubious ownership" not in _normalize(captured.out)
        assert "dubious ownership" not in captured.err

    def test_detail_not_in_headless_exit_message(self, capsys):
        error = GitBranchError(GitBranchError.NOT_REPOSITORY, DUBIOUS_OWNERSHIP_DETAIL)

        with _patch_branch(None, error), pytest.raises(SystemExit) as exc_info:
            Git.exit_if_not_on_required_branch(headless=True)

        assert "dubious ownership" not in exc_info.value.code
        assert "/srv/sam-config" not in exc_info.value.code
        assert capsys.readouterr().out == ""

    @pytest.mark.parametrize("headless", [False, True])
    @pytest.mark.parametrize(
        "branch, error",
        [
            ("feature-x", None),
            (None, None),
            (None, GitBranchError(GitBranchError.NOT_REPOSITORY, "")),
            (None, GitBranchError(GitBranchError.GIT_NOT_FOUND)),
        ],
        ids=["feature-x", "detached-head", "not_repository-empty-detail", "git_not_found"],
    )
    def test_empty_detail_writes_exactly_one_log_entry(self, branch, error, headless, mock_logger):
        with _patch_branch(branch, error), pytest.raises(SystemExit):
            Git.exit_if_not_on_required_branch(headless=headless)

        assert mock_logger.error.call_count == 1


class TestMessageHelpers:
    """Helper output is pure text without newlines or git detail (Req 3.6, 3.8)."""

    @pytest.mark.parametrize("branch, error, paragraphs", BLOCKED_STATES)
    def test_paragraph_lines_have_no_newline(self, branch, error, paragraphs):
        result = _get_blocked_state_paragraphs(branch, error)

        assert result
        for paragraph in result:
            assert paragraph
            for line in paragraph:
                assert isinstance(line, str)
                assert "\n" not in line
                assert "\r" not in line

    @pytest.mark.parametrize("branch, error, paragraphs", BLOCKED_STATES)
    def test_paragraphs_match_required_text(self, branch, error, paragraphs):
        assert _get_blocked_state_paragraphs(branch, error) == paragraphs

    @pytest.mark.parametrize("branch, error, paragraphs", BLOCKED_STATES)
    def test_log_text_is_single_line(self, branch, error, paragraphs):
        text = _get_blocked_state_log_text(branch, error)

        assert text.startswith("Branch check failed:")
        assert "\n" not in text

    def test_paragraphs_exclude_detail(self):
        error = GitBranchError(GitBranchError.NOT_REPOSITORY, DUBIOUS_OWNERSHIP_DETAIL)

        flattened = " ".join(
            line for paragraph in _get_blocked_state_paragraphs(None, error) for line in paragraph
        )
        log_text = _get_blocked_state_log_text(None, error)

        assert "dubious ownership" not in flattened
        assert "dubious ownership" not in log_text


def _fake_git_run(diff_returncode):
    """Build a subprocess.run side effect that reports staged changes or none.

    Args:
        diff_returncode: Return code for ``git diff --cached --quiet``. Use 1
            when there are staged changes and 0 when there are none.

    Returns:
        A function usable as a ``side_effect`` for a patched ``subprocess.run``.
    """
    def _run(command, *args, **kwargs):
        if command[:2] == ['git', 'diff']:
            return MagicMock(returncode=diff_returncode, stdout="", stderr="")
        return MagicMock(returncode=0, stdout="", stderr="")
    return _run


def _assert_every_call_uses_repo_root(mock_run, expected_calls):
    """Assert that every recorded subprocess.run call passes cwd=Git.get_repo_root()."""
    assert len(mock_run.call_args_list) == expected_calls
    for recorded_call in mock_run.call_args_list:
        assert recorded_call.kwargs.get("cwd") == Git.get_repo_root()


class TestGitMethodsRunInRepoRoot:
    """Existing Git methods pass cwd=Git.get_repo_root() to every subprocess.run (Req 4.1, 8.8)."""

    @patch("lib.gitops.click.confirm", return_value=True)
    @patch("lib.gitops.subprocess.run")
    def test_prompt_git_pull(self, mock_run, mock_confirm):
        mock_run.side_effect = _fake_git_run(diff_returncode=1)

        Git.prompt_git_pull()

        assert mock_run.call_args_list[0].args[0] == ['git', 'pull']
        _assert_every_call_uses_repo_root(mock_run, 1)

    @patch("lib.gitops.subprocess.run")
    def test_git_commit_and_push_with_changes(self, mock_run):
        mock_run.side_effect = _fake_git_run(diff_returncode=1)

        Git.git_commit_and_push("update config")

        commands = [recorded.args[0] for recorded in mock_run.call_args_list]
        assert commands == [
            ['git', 'add', '.'],
            ['git', 'diff', '--cached', '--quiet'],
            ['git', 'commit', '-m', 'update config'],
            ['git', 'push'],
        ]
        _assert_every_call_uses_repo_root(mock_run, 4)

    @patch("lib.gitops.subprocess.run")
    def test_git_commit_and_push_without_changes(self, mock_run):
        mock_run.side_effect = _fake_git_run(diff_returncode=0)

        Git.git_commit_and_push("update config")

        commands = [recorded.args[0] for recorded in mock_run.call_args_list]
        assert commands == [['git', 'add', '.'], ['git', 'diff', '--cached', '--quiet']]
        _assert_every_call_uses_repo_root(mock_run, 2)

    @patch("lib.gitops.subprocess.run")
    def test_headless_git_pull(self, mock_run):
        mock_run.side_effect = _fake_git_run(diff_returncode=1)

        Git.headless_git_pull()

        assert mock_run.call_args_list[0].args[0] == ['git', 'pull']
        _assert_every_call_uses_repo_root(mock_run, 1)

    @patch("lib.gitops.subprocess.run")
    def test_headless_git_commit_and_push_with_changes(self, mock_run):
        mock_run.side_effect = _fake_git_run(diff_returncode=1)

        Git.headless_git_commit_and_push("update config")

        commands = [recorded.args[0] for recorded in mock_run.call_args_list]
        assert commands == [
            ['git', 'add', '.'],
            ['git', 'diff', '--cached', '--quiet'],
            ['git', 'commit', '-m', 'update config'],
            ['git', 'push'],
        ]
        _assert_every_call_uses_repo_root(mock_run, 4)

    @patch("lib.gitops.subprocess.run")
    def test_headless_git_commit_and_push_without_changes(self, mock_run):
        mock_run.side_effect = _fake_git_run(diff_returncode=0)

        Git.headless_git_commit_and_push("update config")

        commands = [recorded.args[0] for recorded in mock_run.call_args_list]
        assert commands == [['git', 'add', '.'], ['git', 'diff', '--cached', '--quiet']]
        _assert_every_call_uses_repo_root(mock_run, 2)

    @patch("lib.gitops.click.confirm", return_value=True)
    @patch("lib.gitops.click.prompt", return_value="update config")
    @patch("lib.gitops.subprocess.run")
    def test_prompt_git_commit_and_push_delegates_with_repo_root(self, mock_run, mock_prompt, mock_confirm):
        mock_run.side_effect = _fake_git_run(diff_returncode=1)

        Git.prompt_git_commit_and_push("default message")

        _assert_every_call_uses_repo_root(mock_run, 4)


# ---------------------------------------------------------------------------
# Real temporary repository (Req 8.9)
# ---------------------------------------------------------------------------

def _run_git(repo_dir, *args):
    """Run a git command inside a temporary directory and fail on error.

    Args:
        repo_dir: Directory to run git in. Must be inside pytest's tmp_path.
        *args: Arguments passed to git after the identity configuration.

    Returns:
        The completed process.
    """
    return subprocess.run(
        ['git', '-c', 'user.name=Branch Check Test', '-c', 'user.email=branch-check@example.com', *args],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=True,
    )


@pytest.mark.real_branch_check
@pytest.mark.skipif(shutil.which('git') is None, reason="git is not installed")
class TestGetCurrentBranchInRealRepository:
    """get_current_branch against a real git repository in tmp_path (Req 8.9)."""

    def test_reads_main_feature_detached_and_not_repository(
        self, tmp_path, tmp_path_factory, monkeypatch
    ):
        # Stop git from discovering a repository above the temporary directories
        monkeypatch.setenv('GIT_CEILING_DIRECTORIES', str(tmp_path.parent))
        for variable in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE'):
            monkeypatch.delenv(variable, raising=False)

        _run_git(tmp_path, 'init')
        _run_git(tmp_path, 'symbolic-ref', 'HEAD', 'refs/heads/main')
        _run_git(tmp_path, 'commit', '--allow-empty', '-m', 'initial commit')
        _run_git(tmp_path, 'branch', 'feature-x')

        with patch.object(Git, 'get_repo_root', return_value=tmp_path):
            assert Git.get_current_branch() == 'main'

            _run_git(tmp_path, 'checkout', 'feature-x')
            assert Git.get_current_branch() == 'feature-x'

            _run_git(tmp_path, 'checkout', '--detach')
            assert Git.get_current_branch() is None

        # A separate directory outside the repository (and inside the ceiling)
        empty_dir = tmp_path_factory.mktemp('empty')
        with patch.object(Git, 'get_repo_root', return_value=empty_dir):
            with pytest.raises(GitBranchError) as exc_info:
                Git.get_current_branch()

        assert exc_info.value.reason == GitBranchError.NOT_REPOSITORY
