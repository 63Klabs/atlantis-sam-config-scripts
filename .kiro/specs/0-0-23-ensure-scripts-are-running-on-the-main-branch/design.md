# Design: Ensure Scripts Are Running on the Main Branch

## Overview

The branch rule lives in `cli/lib/gitops.py` as one constant, one exception class, three static methods on `Git`, and two private helpers that build the message text. Each of the seven CLI scripts calls `Git.exit_if_not_on_required_branch()` once in `main()`, right after argument parsing and the existing name check. The existing `Git` methods and the remaining git calls in `update.py` gain `cwd=Git.get_repo_root()`. `update.py` loses its branch-switching code.

| Piece | Location | Kind | Purpose |
|-------|----------|------|---------|
| `REQUIRED_BRANCH` | `cli/lib/gitops.py` | module constant | The branch name `main`, defined once (Requirement 1.1) |
| `GitBranchError` | `cli/lib/gitops.py` | exception class | Carries `reason` and `detail` when git cannot report a branch (2.4, 2.5) |
| `Git.get_repo_root()` | `cli/lib/gitops.py` | pure static method | Parent of `cli/`, from `Path(__file__)` (1.2) |
| `Git.get_current_branch()` | `cli/lib/gitops.py` | static method, reads git only | Branch name, `None` for detached HEAD, or `GitBranchError` (2.1 to 2.6) |
| `Git.exit_if_not_on_required_branch(headless=False)` | `cli/lib/gitops.py` | static method | Returns on `main`. Otherwise logs, prints the banner or `Error:` lines, and exits 1 (3.1 to 3.8) |
| `_get_blocked_state_log_text(branch, error)` | `cli/lib/gitops.py` | private pure function | The first `Log.error` line (3.2) |
| `_get_blocked_state_paragraphs(branch, error)` | `cli/lib/gitops.py` | private pure function | The banner paragraphs from 3.4 or 3.5, as lists of lines |

Call sites:

| Script | Where | Call |
|--------|-------|------|
| `config.py` | `main()`, after `Utils.exit_on_name_argument_errors(...)` (`cli/config.py:3422`), before routing | `Git.exit_if_not_on_required_branch(headless=args.headless)` |
| `deploy.py` | `main()`, after `Utils.exit_on_name_argument_errors(...)` (`cli/deploy.py:1563`) | `Git.exit_if_not_on_required_branch(headless=args.headless)` |
| `delete.py` | `main()`, after `Utils.exit_on_name_argument_errors(...)` (`cli/delete.py:699`) | `Git.exit_if_not_on_required_branch()` |
| `update.py` | `main()`, after `parse_args()` (`cli/update.py:874`), before `GitOperationsManager`, `UpdateManager`, and the `try` | `Git.exit_if_not_on_required_branch(headless=args.headless)` |
| `import.py` | `main()`, after `parse_args()` (`cli/import.py:333`) | `Git.exit_if_not_on_required_branch()` |
| `create_repo.py` | `main()`, after `parse_args()` (`cli/create_repo.py:1625`) | `Git.exit_if_not_on_required_branch()` |
| `report_pipelines_managed_arns_param.py` | `main()`, after `parse_args()` inside the outer `try` (`:189`) | `Git.exit_if_not_on_required_branch()` |

No argument, option, setting, or environment variable is added (1.3, 7.2).

## Current vs. target flow

```text
config.py main()                         Target
-------------------------------------    -----------------------------------------------------
parse_args()                             (unchanged)
validate_mode_flags(args)                (unchanged)
Utils.exit_on_name_argument_errors(...)  (unchanged)
                                         Git.exit_if_not_on_required_branch(headless=args.headless)
route: skeleton / headless / interactive (unchanged)

deploy.py main()                         Target
-------------------------------------    -----------------------------------------------------
parse_args(), name check                 (unchanged)
                                         Git.exit_if_not_on_required_branch(headless=args.headless)
Log.info(argv), git pull, TemplateDeployer (unchanged; git now runs with cwd=repo root)

delete.py main()                         Target
-------------------------------------    -----------------------------------------------------
parse_args(), name check                 (unchanged)
                                         Git.exit_if_not_on_required_branch()
Log.info(argv), Destroyer header,        (unchanged)
caution box, StackDestroyer

update.py main()                         Target
-------------------------------------    -----------------------------------------------------
parse_args()                             (unchanged)
                                         Git.exit_if_not_on_required_branch(headless=args.headless)
GitOperationsManager, UpdateManager      (unchanged)
try:
  header                                 (unchanged)
  confirm_update                         (unchanged)
  confirm_branch                         removed
  pull_changes                           cwd=repo root
  download, final_confirm_update, update (unchanged)
  push_changes                           cwd=repo root, pushes origin main
finally:
  cleanup()                              removed
  print(); return success                (unchanged)

import.py / create_repo.py /             Target
report_pipelines_managed_arns_param.py   -----------------------------------------------------
-------------------------------------
parse_args()                             (unchanged)
                                         Git.exit_if_not_on_required_branch()
Log.info(argv), header, main class       (unchanged)
```

## `cli/lib/gitops.py`

### Imports

```python
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

import click
from .logger import Log
from .tools import Colorize, Strings
```

`Path`, `List`, `Optional`, and `Strings` are new. The relative-import style matches the existing `.logger` and `.tools` imports.

### `REQUIRED_BRANCH`

Placed after the imports, before `class Git`:

```python
# The SAM config repository is the record of what is deployed, so every script
# runs on one branch only. The name is fixed in code, not read from
# defaults/settings.json, arguments, the environment, or the remote: a value
# stored in the repository being checked could be changed on a side branch to
# make the check pass, and origin/HEAD is not always set in a local clone.
REQUIRED_BRANCH = "main"
```

This satisfies 1.1 and the comment rule in 9.7.

### `GitBranchError`

```python
class GitBranchError(Exception):
    """Raised when git cannot report the current branch of the SAM config repository.

    Attributes:
        reason: NOT_REPOSITORY or GIT_NOT_FOUND.
        detail: Standard error from git, stripped. Empty for GIT_NOT_FOUND.
    """

    NOT_REPOSITORY = "not_repository"
    GIT_NOT_FOUND = "git_not_found"

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail
```

The class constants keep the two reason strings in one place so the call site and the tests do not repeat string literals. `str(error)` is the reason, which keeps the detail out of any accidental `str()` of the exception (3.8).

### `Git.get_repo_root`

```python
@staticmethod
def get_repo_root() -> Path:
    return Path(__file__).resolve().parents[2]
```

`gitops.py` is `<root>/cli/lib/gitops.py`, so `parents[0]` is `cli/lib`, `parents[1]` is `cli`, and `parents[2]` is the repository root. `Path.resolve()` reads symlinks through the file system but does not open files or run commands, which matches "no I/O beyond resolving the path" (1.2). This is the same anchor the scripts use for `samconfigs/` and `defaults/` (`Path(__file__).resolve().parent.parent` from `cli/<script>.py`).

Docstring example:

```python
>>> (Git.get_repo_root() / "cli" / "lib" / "gitops.py").is_file()
True
```

### `Git.get_current_branch`

```python
@staticmethod
def get_current_branch() -> Optional[str]:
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
```

- Non-empty output returns the stripped name (2.2). Empty output means detached HEAD and returns `None` (2.3).
- Any non-zero exit maps to `not_repository` (2.4, R3). That covers "not a git repository" (128), git's "dubious ownership" refusal (128), and git older than 2.22, which rejects `--show-current` with status 129. The logged detail shows which one happened.
- `e.stderr or ""` guards against a `None` stderr from a mocked `CalledProcessError`. With `capture_output=True, text=True` real runs always give a string.
- `FileNotFoundError` maps to `git_not_found`. The `cwd` always exists, because `gitops.py` lives inside it, so this exception can only mean that the `git` executable is missing.
- Other `OSError` subclasses (for example `PermissionError` on a non-executable `git`) are not mapped and propagate. The process still exits non-zero with a traceback, so the check still fails closed. Mapping them would need a third reason and message, which the requirements do not define.
- The method does not print, prompt, exit, or change git state (2.6). `git branch --show-current` is read-only.
- An unborn `main` (a fresh `git init` with no commits) reports `main` and passes. That is correct: the branch is `main`.

Docstring example:

```python
>>> Git.get_current_branch()
'main'
```

### `Git.exit_if_not_on_required_branch`

```python
@staticmethod
def exit_if_not_on_required_branch(headless: bool = False) -> None:
    branch, error = None, None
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
        sys.exit("\n".join(f"Error: {line}" for paragraph in paragraphs for line in paragraph))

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
```

- The decision uses only the result of `get_current_branch()` (3.3). There is no fetch, pull, checkout, or remote access.
- On `main` nothing is printed or logged (3.1).
- Two `Log.error` entries at most (3.2): the state, then the git detail when it is non-empty. `Log.error` writes to the log file only (`cli/lib/logger.py:128`), so the console shows only the banner or the `Error:` lines. Every script calls `ScriptLogger.setup(...)` at import, before `main()`, so `Log` is ready.
- Interactive output follows 3.6. Each banner line is passed to `Strings.break_lines` on its own, so no input string contains a newline. `Strings.break_lines` splits on spaces only and its width follows the terminal, capped at 80. `Colorize.divider` uses the same width.
- Headless output follows 3.7. Nothing goes to standard output. `sys.exit(str)` writes the text to standard error and exits with status 1, the same mechanism as `Git.headless_git_pull` and `Utils.exit_on_name_argument_errors`. The text is built from fixed sentences plus the branch name, with no `Colorize` call, so it holds no ANSI codes. Git ref names cannot contain control characters (`git check-ref-format`), so the branch name cannot add any.
- `GitBranchError.detail` appears in the second log entry only, never in the paragraphs (3.8).

### `_get_blocked_state_log_text(branch, error) -> str`

Module-level private function, placed after `class Git`.

| State | Text |
|-------|------|
| Named branch other than `main` | `Branch check failed: current branch is '<name>', required branch is 'main'` |
| Detached HEAD | `Branch check failed: detached HEAD, required branch is 'main'` |
| `not_repository` | `Branch check failed: not a git repository: <repo root>` |
| `git_not_found` | `Branch check failed: git not found` |

Each text names the state with the words required by 3.2. The repository root is included for `not_repository` because it tells a user which directory git was asked about. It is a local path, and it goes to the log only.

### `_get_blocked_state_paragraphs(branch, error) -> List[List[str]]`

Module-level private function. Returns a list of paragraphs, each a list of lines. No line contains a newline.

Named branch or detached HEAD (3.4):

```python
[
    ["CANNOT RUN SCRIPTS ON BRANCHES OTHER THAN MAIN!"],
    [f"Scripts MUST run from the '{REQUIRED_BRANCH}' branch of this SAM config repository.",
     f"Current branch: {branch if branch else '(detached HEAD)'}"],
    [f"There should be only one branch: '{REQUIRED_BRANCH}'"],
    [closing_sentence],
]
```

`closing_sentence` is `Please switch to the main branch before continuing, and have an account administrator delete the extra branch.` for a named branch, and `Please check out the main branch before continuing, for example with: git checkout main` for a detached HEAD (R1).

`not_repository` or `git_not_found` (3.5):

```python
[
    ["CANNOT DETERMINE THE GIT BRANCH!"],
    [reason_sentence],
    [f"Scripts MUST run from a clone of your organization's SAM config repository with the '{REQUIRED_BRANCH}' branch checked out."],
]
```

`reason_sentence` is `This directory is not a git repository, or git could not read it.` or `The git command was not found. Install git and make sure it is on your PATH.`

Building `'main'` from `REQUIRED_BRANCH` gives the exact text in 3.4 and 3.5 while keeping the constant the single definition. The fixed words `main` in the first and closing sentences are left as literals, because they are part of the required text.

Rendered interactive banner for a named branch at 80 columns:

```text

********************************************************************************
CANNOT RUN SCRIPTS ON BRANCHES OTHER THAN MAIN!

Scripts MUST run from the 'main' branch of this SAM config repository.
Current branch: feature-x

There should be only one branch: 'main'

Please switch to the main branch before continuing, and have an account
administrator delete the extra branch.
********************************************************************************

```

Headless text for the same state, on standard error:

```text
Error: CANNOT RUN SCRIPTS ON BRANCHES OTHER THAN MAIN!
Error: Scripts MUST run from the 'main' branch of this SAM config repository.
Error: Current branch: feature-x
Error: There should be only one branch: 'main'
Error: Please switch to the main branch before continuing, and have an account administrator delete the extra branch.
```

Headless lines are not wrapped, so log collectors in CI get one sentence per line.

### `cwd=` on the existing `Git` methods

Every `subprocess.run` in these methods gains `cwd=Git.get_repo_root()` as the last keyword. Nothing else changes (4.1).

| Method | Calls |
|--------|-------|
| `prompt_git_pull` | `git pull` |
| `git_commit_and_push` | `git add .`, `git diff --cached --quiet`, `git commit -m`, `git push` |
| `headless_git_pull` | `git pull` |
| `headless_git_commit_and_push` | `git add .`, `git diff --cached --quiet`, `git commit -m`, `git push` |

`prompt_git_commit_and_push` has no `subprocess.run` of its own. It calls `git_commit_and_push`.

With `cwd` set, `git add .` stages from the repository root even when the user runs the script from `cli/` or another directory. When the user runs from the root, which is the documented usage, the result is the same as today.

### Docstrings

`GitBranchError`, `get_repo_root`, `get_current_branch`, `exit_if_not_on_required_branch`, and both private helpers get Google-style docstrings with Args, Returns, Raises, and Example (9.7). `exit_if_not_on_required_branch` documents `Raises: SystemExit` with status 1 or a string code. The module docstring gains one sentence about the branch check. Existing method docstrings are not rewritten.

## Call sites

Each script adds `from lib.gitops import Git` where it is missing (`update.py`, `import.py`, `create_repo.py`, `report_pipelines_managed_arns_param.py`). `config.py`, `deploy.py`, and `delete.py` already import it. `update.py` imports `Git, REQUIRED_BRANCH`.

### `config.py`

```python
args = parse_args()
validate_mode_flags(args)
Utils.exit_on_name_argument_errors(args.prefix, args.project_id, args.stage_id)
Git.exit_if_not_on_required_branch(headless=args.headless)

# Route to skeleton or headless mode if flags are set
```

The call is inside the existing `try`/`except Exception`. `SystemExit` derives from `BaseException`, so the exit passes through. `--skeleton` and `--skeleton-verbose` runs have `args.headless == False`, so they get the banner (5.2). A blocked run never reaches `os.makedirs(local-init)`, `Git.headless_git_pull()`, `ConfigManager`, or `AWSSessionManager`.

### `deploy.py` and `delete.py`

One line after the name check. In `deploy.py` it precedes `Log.info(sys.argv)` and the git pull (5.3). In `delete.py` it precedes `Log.info(sys.argv)`, the `Destroyer` header, and the caution box (5.4). `delete.py` has no `--headless` flag, so it uses the default.

### `update.py`

```python
def main():
    args = parse_args()
    Git.exit_if_not_on_required_branch(headless=args.headless)
    success = False
    zip_loc = None
    git_manager = GitOperationsManager(args.headless)
    ...
```

The call sits outside the `try`/`finally`, so `finally: return success` cannot swallow the `SystemExit`. A blocked run exits 1 (5.5). `UpdateManager`, which logs in to AWS, is constructed after the check.

### `import.py`, `create_repo.py`, `report_pipelines_managed_arns_param.py`

One line after `parse_args()`, before `Log.info(sys.argv)` (5.6, R4). In `report_pipelines_managed_arns_param.py` the call is inside the outer `try`; `except Exception` does not catch `SystemExit`.

`create_repo.py` creates application repositories, which use `dev`, `test`, and `main` branches. The check is about the SAM config repository that holds `cli/`, not the new repository. Its git calls in temporary clones are unchanged (4.3).

### `config.py --headless --deploy`

`config.py` starts `deploy.py --headless` through `os.system`. Both processes run the check (5.7). The second run is redundant and costs one `git` call. No change is made to the invocation.

## `update.py` branch handling

Removed from `GitOperationsManager` (6.1, 6.2):

- `get_current_branch` (`cli/update.py:465-478`), replaced by the shared check
- `confirm_branch` (`:481-537`), including the `Continue with current branch?` prompt, `git branch --list`, `git checkout`, and `git checkout -b`
- `cleanup` (`:666-681`)
- `self.original_branch` and `self.target_branch` in `__init__`

Removed from `main()`: the `confirm_branch()` block (`:898-901`) and the `git_manager.cleanup()` call with its comment in `finally` (`:951-952`). The `finally` block keeps `print()` and `return success`, so the exit status of non-blocked runs is unchanged (7.4).

Changed:

| Method | Change |
|--------|--------|
| `pull_changes` | `subprocess.run(["git", "pull"], check=True, cwd=Git.get_repo_root())` (4.2) |
| `push_changes` | `cwd=Git.get_repo_root()` on `git status --porcelain`, `git add .`, `git commit -m`, and `git push`. The push becomes `["git", "push", "origin", REQUIRED_BRANCH]` (4.2, 6.3) |

The other steps keep their prompts, messages, headless defaults, and order (6.4). The interactive run no longer prints `Currently on branch: main`, which came from `confirm_branch`. That is part of the section 6 exception in 7.1.

`traceback` stays imported, because other methods still use it. `GitOperationsManager.__init__` keeps only `self.headless`.

## Error handling

| Situation | Interactive | Headless | Log |
|-----------|-------------|----------|-----|
| `main` checked out | Nothing | Nothing | Nothing |
| Other named branch | Banner from 3.4 with the name, exit 1 | `Error:` lines on stderr, exit 1 | State line |
| Detached HEAD | Banner with `(detached HEAD)` and `git checkout main`, exit 1 | Same text as `Error:` lines, exit 1 | State line |
| Not a git repository, dubious ownership, old git | Banner from 3.5, exit 1 | `Error:` lines, exit 1 | State line, then git stderr |
| `git` not on PATH | Banner from 3.5, exit 1 | `Error:` lines, exit 1 | State line |
| Other `OSError` from `subprocess.run` | Traceback, non-zero exit | Same | Depends on the script's handler |
| Invalid name argument | Existing name error, exit 1. The branch check is not reached | Same | Existing name entries |
| `-h` or an argparse error | argparse output and exit. The branch check is not reached | Same | Nothing |

## Tests

Tests run under the existing pytest and Hypothesis setup with no AWS or network access, and pass on any branch of this repository (8.1). Baseline: 750 tests pass in `tests/` and `cli/lib/` at `b73bf7e`.

### `tests/conftest.py` (new)

```python
import os
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'cli'))

from lib.gitops import Git  # noqa: E402

REAL_BRANCH_CHECK_MARKER = "real_branch_check"


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        f"{REAL_BRANCH_CHECK_MARKER}: run the real Git.exit_if_not_on_required_branch",
    )


@pytest.fixture(autouse=True)
def branch_check(request):
    if request.node.get_closest_marker(REAL_BRANCH_CHECK_MARKER):
        yield None
        return
    with patch.object(Git, "exit_if_not_on_required_branch", return_value=None) as mock_check:
        yield mock_check
```

- Patching the attribute on the class covers every script, because `config.Git`, `deploy.Git`, and the others are the same class object. Tests that replace `config.Git` with a `MagicMock` are not affected; the call goes to the mock.
- The fixture yields the mock, so a test can assert that the check was or was not called (8.7).
- The marker lets tests opt out (8.2, R5). No test asserts the exact `mock_calls` list of a patched `Git`, so the extra call does not break existing assertions.
- The `sys.path` insert is the same one each test file already does. Inserting it twice is harmless.
- `cli/lib/test_gh_utils_*.py` sit outside `tests/` and do not get the fixture. They do not call the check.

### `tests/test_branch_check.py` (new)

Tests that use the real check carry `@pytest.mark.real_branch_check` and patch `lib.gitops.Log`, as `tests/test_gitops_headless.py` does.

Output assertions strip styling with `click.unstyle` and collapse whitespace with `" ".join(text.split())`, because `Strings.break_lines` wraps long sentences at up to 80 columns. A helper `_normalize(text)` does both.

| Test group | Approach | Covers |
|------------|----------|--------|
| `get_current_branch` returns `main` for `main\n`, `feature-x` for `feature-x\n`, `None` for `''` and `'\n'` | Patch `lib.gitops.subprocess.run` | 8.3, 2.2, 2.3 |
| `CalledProcessError(128, ..., stderr='fatal: not a git repository')` raises `GitBranchError` with `reason == 'not_repository'`, `detail` equal to the stripped stderr, and `__cause__` the original exception | Same | 8.3, 2.4, 2.5 |
| `FileNotFoundError` raises `GitBranchError` with `reason == 'git_not_found'`, `detail == ''`, chained | Same | 8.3, 2.4 |
| The call is `['git', 'branch', '--show-current']` with `cwd=Git.get_repo_root()`, `capture_output=True`, `text=True`, `check=True` | `assert_called_once_with` | 8.3, 2.1 |
| `get_repo_root()` contains `cli/lib/gitops.py` and equals `Path(lib.gitops.__file__).resolve().parents[2]` | No mocks | 1.2 |
| `REQUIRED_BRANCH == "main"` | No mocks | 1.1 |
| On `main`, both modes: returns `None`, `capsys` stdout and stderr empty, `Log.error` not called | Patch `Git.get_current_branch` | 8.4, 3.1 |
| Interactive, each blocked state (`feature-x`, `None`, `not_repository`, `git_not_found`): `SystemExit` with `code == 1`; output has two lines of only `*`; each paragraph from 3.4 or 3.5 appears in normalized output; paragraphs appear in order; `Log.error` called | Patch `Git.get_current_branch` (return value or `side_effect=GitBranchError(...)`); `capsys` | 8.4, 3.4 to 3.6 |
| Interactive, `Strings.break_lines` is never called with a string containing `\n` | Spy on `lib.gitops.Strings.break_lines` with `wraps=` | 3.6 |
| Headless, each blocked state: stdout empty; `SystemExit.code` is a `str`; every line starts with `Error: `; no blank line; no `*` line; no `\x1b`; the lines after `Error: ` equal the paragraph lines in order | Same | 8.4, 3.7 |
| Detail: `GitBranchError('not_repository', 'fatal: detected dubious ownership')` puts the detail in a `Log.error` call and not in stdout (interactive) or in `SystemExit.code` (headless) | Same | 8.5, 3.2, 3.8 |
| Empty detail writes exactly one `Log.error` entry | Same | 3.2 |
| `_get_blocked_state_paragraphs` returns no line containing `\n` for every state | No mocks | 3.6 |
| Each method in 4.1 passes `cwd=Git.get_repo_root()` to every `subprocess.run` call, on the success path and with `git diff --cached --quiet` returning 0 (no changes) | Patch `lib.gitops.subprocess.run`, `lib.gitops.click.confirm` returning `True`; check every entry in `call_args_list` | 8.8, 4.1 |
| `get_current_branch` against a real repository: on `main` returns `main`; on `feature-x` returns `feature-x`; after `git checkout --detach` returns `None`; in an empty directory raises `not_repository` | `tmp_path`; `git init`, `git symbolic-ref HEAD refs/heads/main`, an empty commit with `-c user.name=... -c user.email=...`, `git checkout -b feature-x`; patch `Git.get_repo_root` to return `tmp_path`; set `GIT_CEILING_DIRECTORIES` to `tmp_path.parent` with `monkeypatch.setenv`. Skipped with `shutil.which('git') is None` | 8.9 |

The real-repository test uses `git symbolic-ref` instead of `git init -b main`, because `-b` needs git 2.28 and the symbolic-ref form works on every version that has `--show-current`. `GIT_CEILING_DIRECTORIES` stops git from finding a parent repository when the temporary directory is inside one.

### Flow tests (`tests/test_branch_check_flow.py`, new)

Each flow test carries `@pytest.mark.real_branch_check`, patches `lib.gitops.Log`, and patches `Git.get_current_branch` to return `feature-x`. It patches the following as spies and asserts that none was called:

- `<script>.AWSSessionManager`
- `Git.prompt_git_pull` and `Git.headless_git_pull` (with `patch.object(Git, ...)`)
- `lib.gitops.subprocess.run` and `<script>.subprocess.run` where the script imports `subprocess`
- the script's main class

It expects `SystemExit`. Interactive runs assert `code == 1`. Headless runs assert that `code` is a string of `Error:` lines.

| Script | `sys.argv` | Main class patched | Extra assertions | Covers |
|--------|-----------|--------------------|------------------|--------|
| `config.py` interactive | `config.py pipeline acme myapp test` | `config.ConfigManager` | `config.DefaultsLoader`, `config.os.makedirs`, `config.run_skeleton_mode`, `config.run_headless_mode` not called | 8.6, 5.2 |
| `config.py --skeleton` | `... --skeleton` | same | `config.os.makedirs` and `config.run_skeleton_mode` not called, so `local-init/` is not created; the banner (not `Error:` lines) is printed | 8.6, 5.2 |
| `config.py --headless` | `... --headless` | same | `config.run_headless_mode` not called; stdout empty | 8.6, 5.2 |
| `deploy.py`, with and without `--headless` | `deploy.py pipeline acme myapp test` | `deploy.TemplateDeployer` | | 8.6, 5.3 |
| `delete.py` | `delete.py pipeline acme myapp test` | `delete.StackDestroyer` | `delete.Colorize.box_error` not called | 8.6, 5.4 |
| `update.py`, with and without `--headless` | `update.py` | `update.UpdateManager` and `update.GitOperationsManager` | `SystemExit.code` is 1 or a string, so the process exit status is 1 | 8.6, 5.5 |
| `import.py` | `import.py acme-myapp-test-pipeline` | `ConfigImporter` | | 8.6, 5.6 |
| `create_repo.py` | `create_repo.py my-repo` | `create_repo.RepositoryCreator` | | 8.6, 5.6 |
| `report_pipelines_managed_arns_param.py` | `report_pipelines_managed_arns_param.py` | `PipelineReporter` | | 8.6, 5.6 |

`import` is a Python keyword, so the test loads the module with `importlib.import_module("import")` and patches with `patch.object(module, "ConfigImporter")`. `update.py` and `report_pipelines_managed_arns_param.py` are imported the same way for consistency. Each module calls `ScriptLogger.setup(...)` at import, as the already-tested scripts do.

Name check order (8.7, 7.3): for `config.py`, `deploy.py`, and `delete.py`, with `prefix` set to `bad/name`, the test uses the autouse `branch_check` fixture (no marker), expects the existing `Error: prefix ...` exit, and asserts `branch_check.assert_not_called()`.

### `update.py` unit tests (same file)

| Test | Approach | Covers |
|------|----------|--------|
| `pull_changes` in headless mode runs `["git", "pull"]` with `cwd=Git.get_repo_root()` | `GitOperationsManager(headless=True)`; patch `update.subprocess.run` and `update.ConsoleAndLog` | 8.8, 4.2 |
| `push_changes` in headless mode with `git status --porcelain` returning ` M cli/config.py`: every call passes the same `cwd`, and the last call is `["git", "push", "origin", "main"]` | Same, `side_effect` returning a status result first | 8.8, 4.2, 6.3 |
| `GitOperationsManager` has no `confirm_branch`, `cleanup`, or `get_current_branch` attribute, and an instance has no `original_branch` or `target_branch` | `hasattr` | 8.8, 6.2 |
| Interactive `main()` on `main` does not prompt `Continue with current branch?` | Autouse fixture; patch `UpdateManager`, `GitOperationsManager.confirm_update` returning `False`; spy on `update.Colorize.prompt` | 6.1 |

### Existing tests

`tests/test_gitops_headless.py` asserts exact calls at `:40` and `:86-89`. Each expected call gains `cwd=Git.get_repo_root()` and nothing else (8.10). Any other exact-call assertion in that file that names a `subprocess.run` call gets the same keyword. The implementation task runs the full suite to confirm that no other existing test changes.

Tests that call `config.main()` or `delete.main()` without patching `Git` (in `tests/test_name_argument_flow.py`) run the patched check from the autouse fixture, so they pass on `dev` as well as `main`.

## Versioning, changelog, and docs

### `VERSION` markers

Per 9.1. Each file gets a MINOR bump from its version at implementation time, dated that day:

| File | From | To |
|------|------|----|
| `cli/config.py` | `v0.2.1/2026-12-19` | `v0.3.0/<date>` |
| `cli/deploy.py` | `v0.2.1/2026-12-19` | `v0.3.0/<date>` |
| `cli/delete.py` | `v0.0.4/2026-12-19` | `v0.1.0/<date>` |
| `cli/update.py` | `v0.1.5/2025-06-10` | `v0.2.0/<date>` |
| `cli/import.py` | `v0.1.0/2025-03-30` | `v0.2.0/<date>` |
| `cli/create_repo.py` | `v0.2.6/2026-11-15` | `v0.3.0/<date>` |
| `cli/report_pipelines_managed_arns_param.py` | `v0.0.1/2025-08-08` | `v0.1.0/<date>` |
| `cli/lib/gitops.py` | `v0.0.2/2025-08-26` | `v0.1.0/<date>` |

Sibling specs `0-0-23-review-skeleton-creation-and-headless-for-config` and `0-0-23-perform-tag-validation-in-config-py-and-create` may touch `config.py` or `create_repo.py` first. The rule in 9.1 handles that: bump MINOR from whatever is current, or leave the marker if its date is already the implementation date.

### `CHANGELOG.md`

New entries under `## v0.0.23 (unreleased)`, each linking `[Spec: 0-0-23-ensure-scripts-are-running-on-the-main-branch](.kiro/specs/0-0-23-ensure-scripts-are-running-on-the-main-branch/)` and `addresses [#13](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/13)`. Existing entries are not edited (9.2).

- `### Changed`: one entry per script (`config.py`, `deploy.py`, `delete.py`, `update.py`, `import.py`, `create_repo.py`, `report_pipelines_managed_arns_param.py`) with its new version. Each states that the script stops with exit status 1 unless the SAM config repository has `main` checked out, including on a detached HEAD, outside a git repository, or without git, and that headless runs write the error to standard error. The `config.py`, `deploy.py`, and `delete.py` entries add that git commands now run in the repository that contains `cli/`. The `update.py` entry adds that it no longer offers to switch or create branches, that it pushes to `main`, the `master` rename steps (below), and the request to admins of existing installs to add the agent rule to their own `AGENTS.md`.
- `### Added`: `Library: gitops.py v0.1.0`, listing `REQUIRED_BRANCH`, `GitBranchError`, `Git.get_repo_root()`, `Git.get_current_branch()`, and `Git.exit_if_not_on_required_branch()`, and that the existing `Git` methods now pass `cwd` set to the repository root.

Rename steps, used in the changelog and in `docs/SCRIPT-GUIDE.md`:

```bash
# Run in your SAM config repository before running update.py
git checkout master
git pull
git branch -m master main
git push -u origin main
# Then make main the default branch in CodeCommit or GitHub,
# and delete master on the remote:
git push origin --delete master
```

For CodeCommit, the default branch is changed with `aws codecommit update-default-branch --repository-name <name> --default-branch-name main`. For GitHub, it is changed under the repository's Settings, or with `gh repo edit --default-branch main`. The guide shows both commands. Other clones then run `git fetch`, `git checkout main`, and `git branch -D master`.

### `docs/SCRIPT-GUIDE.md`

- Remove the `> NOTE:` at `:9` about pulling and pushing by hand, and the `> NOTE:` at `:136` saying the other scripts do not pull and push (R3).
- New `## Run scripts on the main branch` section before `## create_repo.py` (`:13`), with:
  - The rule: every script stops unless the SAM config repository has `main` checked out.
  - That it applies to the SAM config repository that contains `cli/`, not to application repositories, which use `dev`, `test`, and `main`.
  - A table of blocked states and fixes: other branch (switch to `main`, ask an administrator to delete the branch); detached HEAD (`git checkout main`, including after a CI checkout step); not a git repository (run from a clone, not from a downloaded zip; for git's "dubious ownership" error see the log in `cli/logs/`); git not found (install git).
  - That headless runs print `Error:` lines on standard error.
  - The `master` rename steps above.
  - That agents must not create, check out, or commit to any branch other than `main`.
- `## update.py`: one sentence that it runs on `main` only and pushes the update to `main`.

### `-h` epilogs

One line per script (9.4). `config.py` places it under `Notes:` after the length-warning line (`:2957`). The others append it at the end of `EPILOG`, before the closing `"""`, with the same indentation as the surrounding text:

```text
    Run this script from the 'main' branch of your SAM config repository. It stops on any other branch.
```

`create_repo.py` uses `Run this script from the 'main' branch of your SAM config repository (the repository that contains cli/). It stops on any other branch.`, because its epilog also describes `dev` and `test` branches of the new application repository.

### Agent files

- `AGENTS-FOR-END-USE.md`, under `AI **SHOULD NOT**`: `* Create branches, check out a branch other than main, or commit to any branch other than main. The scripts stop on any other branch.` (9.5)
- `AGENTS.md`, under `Script Requirements`: `- Call Git.exit_if_not_on_required_branch() in main() right after argument parsing (and after the name argument check, where the script has one), before any output, prompt, AWS login, git command, or file access` (9.6)

`README.md` does not change. Its branch description (`:151`) is about application repositories and stays accurate (9.8).

## Design decisions beyond the requirements

These refine the requirements. They can be vetoed before tasks are written.

| # | Decision | Why |
|---|----------|-----|
| G1 | The banner text is built by two private module functions that return data, and `exit_if_not_on_required_branch` only renders it | The interactive and headless outputs share one source for the sentences, and the text can be tested without capturing output |
| G2 | `GitBranchError.NOT_REPOSITORY` and `GIT_NOT_FOUND` class constants hold the reason strings | One definition for the values in 2.5. Tests compare against the constants |
| G3 | Other `OSError` subclasses from `subprocess.run` propagate unmapped | The requirements define only two reasons. Propagation still exits non-zero, so the check stays closed |
| G4 | The `not_repository` log line includes the repository root path | Tells the reader which directory git checked. It goes to the log only |
| G5 | Headless `Error:` lines are not wrapped | One sentence per line suits CI logs. 3.7 does not ask for wrapping |
| G6 | Changelog entries for scripts go under `### Changed` and the library entry under `### Added`, with the `master` rename steps in the `update.py` entry | Matches the categories in `.kiro/steering/changelog-convention.md`. A `### Breaking Changes` entry was considered; it was not used because PLAN.md Decision 9 classes the change as MINOR, and 9.2 asks for one entry per file |
| G7 | Flow tests go in a separate `tests/test_branch_check_flow.py` | Keeps the unit file free of script imports, which set up loggers at import time |
| G8 | The real-repository test uses `git symbolic-ref HEAD refs/heads/main` instead of `git init -b main` and sets `GIT_CEILING_DIRECTORIES` | Works on git 2.22 and later, and cannot pick up an enclosing repository |

## Requirements traceability

| Requirement | Design section |
|-------------|----------------|
| 1.1 | `REQUIRED_BRANCH` |
| 1.2 | `Git.get_repo_root` |
| 1.3 | Overview (no option added); `REQUIRED_BRANCH` comment |
| 2.1 to 2.6 | `Git.get_current_branch`; `GitBranchError` |
| 3.1 to 3.3 | `Git.exit_if_not_on_required_branch` |
| 3.4, 3.5 | `_get_blocked_state_paragraphs` |
| 3.6 to 3.8 | `Git.exit_if_not_on_required_branch`; `_get_blocked_state_log_text` |
| 4.1 | `cwd=` on the existing `Git` methods |
| 4.2, 6.1 to 6.4 | `update.py` branch handling |
| 4.3 | Call sites: `create_repo.py` |
| 5.1 to 5.7 | Call sites |
| 7.1 to 7.4 | Current vs. target flow; Error handling; `update.py` branch handling |
| 8.1 to 8.10 | Tests |
| 9.1 to 9.8 | Versioning, changelog, and docs |
| 10.1 to 10.5 | Manual verification by the maintainer, described in the requirements |
