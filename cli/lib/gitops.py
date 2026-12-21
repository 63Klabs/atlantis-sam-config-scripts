#!/usr/bin/env python3

VERSION = "v0.1.0/2026-12-21"
# Developed by Chad Kluck with AI assistance from Amazon Q Developer
# GitHub Copilot assisted in color formats of output and prompts

"""
Git functions for automating script based Git operations.

Every CLI script calls ``Git.exit_if_not_on_required_branch()`` right after
argument parsing, so scripts stop with exit status 1 unless the SAM config
repository that contains ``cli/`` has the ``main`` branch checked out.
"""

import subprocess
import sys
from pathlib import Path
from typing import List, Optional

import click

from .logger import Log
from .tools import Colorize, Strings

# The SAM config repository is the record of what is deployed, so every script
# runs on one branch only. The name is fixed in code, not read from
# defaults/settings.json, arguments, the environment, or the remote: a value
# stored in the repository being checked could be changed on a side branch to
# make the check pass, and origin/HEAD is not always set in a local clone.
REQUIRED_BRANCH = "main"


class GitBranchError(Exception):
    """Raised when git cannot report the current branch of the SAM config repository.

    The reason is the exception message, so ``str(error)`` never includes the
    git standard error text held in ``detail``. The detail is for the log only.

    Attributes:
        reason (str): ``GitBranchError.NOT_REPOSITORY`` or ``GitBranchError.GIT_NOT_FOUND``.
        detail (str): Standard error text from git, stripped. Empty for ``GIT_NOT_FOUND``.

    Example:
        >>> try:
        ...     raise GitBranchError(GitBranchError.NOT_REPOSITORY, "fatal: not a git repository")
        ... except GitBranchError as e:
        ...     print(e.reason, str(e))
        not_repository not_repository
    """

    NOT_REPOSITORY = "not_repository"
    GIT_NOT_FOUND = "git_not_found"

    def __init__(self, reason: str, detail: str = "") -> None:
        """Initialize GitBranchError.

        Raise it with ``raise GitBranchError(...) from e`` to keep the original
        exception as ``__cause__``.

        Args:
            reason: One of ``NOT_REPOSITORY`` or ``GIT_NOT_FOUND``.
            detail: Standard error text from git. Defaults to an empty string.
        """
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


class Git:

    @staticmethod
    def get_repo_root() -> Path:
        """Get the root directory of the repository that contains the scripts.

        The root is the parent of the ``cli/`` directory that holds this file
        (``<root>/cli/lib/gitops.py``). It is the same anchor the scripts use for
        ``samconfigs/`` and ``defaults/``. The only I/O is resolving the path of
        this file.

        Returns:
            Absolute path of the repository root.

        Example:
            >>> (Git.get_repo_root() / "cli" / "lib" / "gitops.py").is_file()
            True
        """
        return Path(__file__).resolve().parents[2]

    @staticmethod
    def get_current_branch() -> Optional[str]:
        """Get the name of the branch checked out in the repository root.

        Runs ``git branch --show-current`` in ``Git.get_repo_root()``. This only
        reads git. It does not print, prompt, exit, fetch, pull, or check out.

        Returns:
            The branch name, or None when HEAD is detached.

        Raises:
            GitBranchError: With reason ``NOT_REPOSITORY`` when git exits with a
                non-zero status (not a git repository, dubious ownership, or a
                git too old to support ``--show-current``). The stripped git
                standard error is in ``detail``. With reason ``GIT_NOT_FOUND``
                when the git executable is not found. The original exception is
                chained as ``__cause__``. Other ``OSError`` subclasses are not
                caught, so the caller still fails closed.

        Example:
            >>> Git.get_current_branch()
            'main'
        """
        try:
            result = subprocess.run(
                ['git', 'branch', '--show-current'],
                cwd=Git.get_repo_root(), capture_output=True, text=True, check=True
            )
        except subprocess.CalledProcessError as e:
            raise GitBranchError(GitBranchError.NOT_REPOSITORY, (e.stderr or "").strip()) from e
        except FileNotFoundError as e:
            raise GitBranchError(GitBranchError.GIT_NOT_FOUND) from e
        branch = result.stdout.strip()
        return branch or None

    @staticmethod
    def exit_if_not_on_required_branch(headless: bool = False) -> None:
        """Exit with status 1 unless the required branch is checked out.

        Reads the branch with ``Git.get_current_branch()`` and decides from that
        result only. It does not fetch, pull, check out, or contact the remote.
        Any state other than "on the required branch" is blocked: another
        branch, a detached HEAD, a directory that is not a git repository, or
        git not being installed.

        On a blocked state, one ``Log.error`` entry names the state. A second
        entry holds the git standard error when it is not empty. The git
        standard error is never part of the banner or the headless message.

        Interactive mode writes a bordered, red banner to standard output, then
        exits with status 1. Headless mode writes nothing to standard output and
        exits with a string of ``Error: `` lines, which Python prints to
        standard error with exit status 1.

        Args:
            headless: When True, write plain ``Error: `` lines to standard
                error instead of the banner. Defaults to False.

        Returns:
            None. Returns without output only when the required branch is
            checked out.

        Raises:
            SystemExit: With code 1 (interactive) or a multi-line string
                (headless) when the repository is in a blocked state.

        Example:
            >>> Git.exit_if_not_on_required_branch()  # on main: returns None
            >>> Git.exit_if_not_on_required_branch(headless=True)  # on main
        """
        branch = None
        error = None
        try:
            branch = Git.get_current_branch()
        except GitBranchError as e:
            error = e

        if error is None and branch == REQUIRED_BRANCH:
            return

        Log.error(_get_blocked_state_log_text(branch, error))
        if error is not None and error.detail:
            Log.error(f"Branch check git stderr: {error.detail}")

        paragraphs = _get_blocked_state_paragraphs(branch, error)

        if headless:
            sys.exit("\n".join(
                f"Error: {line}" for paragraph in paragraphs for line in paragraph
            ))

        border = Colorize.divider("*", fg=Colorize.ERROR)
        click.echo("")
        click.echo(border)
        for index, paragraph in enumerate(paragraphs):
            if index > 0:
                click.echo("")
            for line in paragraph:
                click.echo(Colorize.error(Strings.break_lines(line)))
        click.echo(border)
        click.echo("")
        sys.exit(1)

    @staticmethod
    def prompt_git_pull() -> None:
        """Prompt user if git pull should be performed"""
        if click.confirm(Colorize.question("Perform git pull before proceeding?"), default=True):
            try:
                result = subprocess.run(
                    ['git', 'pull'], capture_output=True, text=True, check=True,
                    cwd=Git.get_repo_root()
                )
                click.echo(Colorize.success("Git pull completed successfully"))
                Log.info("Git pull completed successfully")
            except subprocess.CalledProcessError as e:
                click.echo(Colorize.error(f"Git pull failed: {e.stderr}"))
                Log.error(f"Git pull failed: {e.stderr}")
                if not click.confirm("Continue despite git pull failure?"):
                    sys.exit(1)
                    
    @staticmethod
    def git_commit_and_push(commit_message) -> None:
        """Perform git commit and push"""
        try:
            # Add changes
            subprocess.run(['git', 'add', '.'], check=True, cwd=Git.get_repo_root())
            
            # Check if there are changes to commit
            result = subprocess.run(
                ['git', 'diff', '--cached', '--quiet'], capture_output=True,
                cwd=Git.get_repo_root()
            )
            if result.returncode == 0:
                click.echo(Colorize.info("No changes to commit"))
                Log.info("No changes to commit")
                return
            
            # Commit
            subprocess.run(['git', 'commit', '-m', commit_message], check=True, cwd=Git.get_repo_root())
            
            # Push
            subprocess.run(['git', 'push'], check=True, cwd=Git.get_repo_root())
            
            click.echo(Colorize.success("Git commit and push completed"))
            Log.info("Git commit and push completed")
            
        except subprocess.CalledProcessError as e:
            click.echo(Colorize.error(f"Git operation failed: {str(e)}"))
            Log.error(f"Git operation failed: {str(e)}")

    @staticmethod
    def prompt_git_commit_and_push(commit_message) -> None:
        """Prompt user for commit message and perform git commit and push"""
        if click.confirm(Colorize.question("Perform git commit and push?"), default=True):
            commit_message = click.prompt(Colorize.question("Enter commit message"), commit_message, type=str)
            Git.git_commit_and_push(commit_message)

    @staticmethod
    def headless_git_pull() -> None:
        """Perform git pull without prompting. Raises SystemExit on failure."""
        try:
            result = subprocess.run(
                ['git', 'pull'], capture_output=True, text=True, check=True,
                cwd=Git.get_repo_root()
            )
            Log.info("Git pull completed successfully (headless)")
        except subprocess.CalledProcessError as e:
            Log.error(f"Git pull failed (headless): {e.stderr}")
            sys.exit(f"Error: git pull failed: {e.stderr}")

    @staticmethod
    def headless_git_commit_and_push(commit_message: str) -> None:
        """Perform git add, commit, push without prompting. Raises SystemExit on failure."""
        try:
            subprocess.run(
                ['git', 'add', '.'], check=True, capture_output=True, text=True,
                cwd=Git.get_repo_root()
            )

            result = subprocess.run(
                ['git', 'diff', '--cached', '--quiet'], capture_output=True,
                cwd=Git.get_repo_root()
            )
            if result.returncode == 0:
                Log.info("No changes to commit (headless)")
                return

            subprocess.run(
                ['git', 'commit', '-m', commit_message],
                check=True, capture_output=True, text=True,
                cwd=Git.get_repo_root()
            )
            subprocess.run(
                ['git', 'push'], check=True, capture_output=True, text=True,
                cwd=Git.get_repo_root()
            )
            Log.info("Git commit and push completed (headless)")
        except subprocess.CalledProcessError as e:
            Log.error(f"Git operation failed (headless): {e.stderr}")
            sys.exit(f"Error: git {e.cmd[1]} failed: {e.stderr}")


def _get_blocked_state_log_text(branch: Optional[str], error: Optional[GitBranchError]) -> str:
    """Build the log entry that names why the branch check blocked a run.

    This is a pure function. It never includes ``GitBranchError.detail``, which
    is logged separately by the caller.

    Args:
        branch: Current branch name, or None for a detached HEAD. Ignored when
            ``error`` is set.
        error: The error raised by ``Git.get_current_branch()``, or None when
            git reported a branch or a detached HEAD.

    Returns:
        A single-line message that starts with ``Branch check failed:``.

    Example:
        >>> _get_blocked_state_log_text("feature-x", None)
        "Branch check failed: current branch is 'feature-x', required branch is 'main'"
        >>> _get_blocked_state_log_text(None, None)
        "Branch check failed: detached HEAD, required branch is 'main'"
        >>> _get_blocked_state_log_text(None, GitBranchError(GitBranchError.GIT_NOT_FOUND))
        'Branch check failed: git not found'
    """
    if error is not None:
        if error.reason == GitBranchError.GIT_NOT_FOUND:
            return "Branch check failed: git not found"
        return f"Branch check failed: not a git repository: {Git.get_repo_root()}"
    if branch:
        return (
            f"Branch check failed: current branch is '{branch}', "
            f"required branch is '{REQUIRED_BRANCH}'"
        )
    return f"Branch check failed: detached HEAD, required branch is '{REQUIRED_BRANCH}'"


def _get_blocked_state_paragraphs(branch: Optional[str], error: Optional[GitBranchError]) -> List[List[str]]:
    """Build the banner paragraphs for a blocked branch check.

    This is a pure function. Each paragraph is a list of lines, and no line
    contains a newline. It never includes ``GitBranchError.detail``.

    Args:
        branch: Current branch name, or None for a detached HEAD. Ignored when
            ``error`` is set.
        error: The error raised by ``Git.get_current_branch()``, or None when
            git reported a branch or a detached HEAD.

    Returns:
        Ordered paragraphs. For a named branch or a detached HEAD there are
        four paragraphs. For ``not_repository`` and ``git_not_found`` there
        are three.

    Example:
        >>> paragraphs = _get_blocked_state_paragraphs("feature-x", None)
        >>> paragraphs[0]
        ['CANNOT RUN SCRIPTS ON BRANCHES OTHER THAN MAIN!']
        >>> paragraphs[1][1]
        'Current branch: feature-x'
    """
    if error is not None:
        if error.reason == GitBranchError.GIT_NOT_FOUND:
            reason_sentence = "The git command was not found. Install git and make sure it is on your PATH."
        else:
            reason_sentence = "This directory is not a git repository, or git could not read it."
        return [
            ["CANNOT DETERMINE THE GIT BRANCH!"],
            [reason_sentence],
            [
                f"Scripts MUST run from a clone of your organization's SAM config repository "
                f"with the '{REQUIRED_BRANCH}' branch checked out."
            ],
        ]

    if branch:
        closing_sentence = (
            "Please switch to the main branch before continuing, and have an account "
            "administrator delete the extra branch."
        )
    else:
        closing_sentence = (
            "Please check out the main branch before continuing, for example with: git checkout main"
        )
    return [
        ["CANNOT RUN SCRIPTS ON BRANCHES OTHER THAN MAIN!"],
        [
            f"Scripts MUST run from the '{REQUIRED_BRANCH}' branch of this SAM config repository.",
            f"Current branch: {branch if branch else '(detached HEAD)'}",
        ],
        [f"There should be only one branch: '{REQUIRED_BRANCH}'"],
        [closing_sentence],
    ]
