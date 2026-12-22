# Design: Log Directory Anchored to the Repository Root

## Overview

`cli/lib/logger.py` gains two module constants and a new `log_dir` resolution rule in `ScriptLogger.setup()`. The root `.gitignore` widens one pattern. A new test file covers the resolution rule. `CHANGELOG.md` gets two entries and an admin action note. No script and no other `cli/lib/` module changes (Requirement 2.5).

| Piece | Location | Kind | Purpose |
|-------|----------|------|---------|
| `REPO_ROOT` | `cli/lib/logger.py` | module constant | `Path(__file__).resolve().parents[2]`, the parent of `cli/` (1.1) |
| `DEFAULT_LOG_DIR` | `cli/lib/logger.py` | module constant | `REPO_ROOT / "cli" / "logs"` (1.1) |
| `ScriptLogger.setup(script_name, log_dir=None)` | `cli/lib/logger.py` | class method | Picks the directory from `log_dir` without using the current directory (1.2 to 1.6) |
| `**/cli/logs/` | `.gitignore` line 27 | ignore pattern | Ignores stray log directories anywhere in the repository (3.1 to 3.3) |
| `tests/test_logger_log_dir.py` | `tests/` | new test file | Covers 4.2 |

Changed files (5.5): `cli/lib/logger.py`, `.gitignore`, `CHANGELOG.md`, `tests/test_logger_log_dir.py`.

## Current vs. target behavior

| `log_dir` passed to `setup()` | Current directory | Current result | Target result |
|-------------------------------|-------------------|----------------|---------------|
| not passed (all seven scripts) | repository root | `<root>/cli/logs` | `<root>/cli/logs` |
| not passed | `<root>/cli` | `<root>/cli/cli/logs` (not ignored) | `<root>/cli/logs` |
| not passed | `<root>/samconfigs/acme` | `<root>/samconfigs/acme/cli/logs` (not ignored) | `<root>/cli/logs` |
| not passed | `/tmp/x` (outside the repository) | `/tmp/x/cli/logs` | `<root>/cli/logs` |
| `"logs"` (relative) | any | `<cwd>/logs` | `<root>/logs` |
| `/var/log/atlantis` (absolute) | any | `/var/log/atlantis` | `/var/log/atlantis` |

`logging.FileHandler` already stores `baseFilename` as an absolute path (`os.path.abspath`), so `Log` keeps following the main logger without change (1.8). Only the directory choice changes.

## `cli/lib/logger.py`

### Header and module docstring

```python
#!/usr/bin/env python3
VERSION = "v0.1.1/2026-12-22"
# Developed by Chad Kluck with AI assistance from Amazon Q Developer
"""
Logger functions for command line cli.

Logs are written to <repository root>/cli/logs/script-<name>.log by default,
regardless of the current directory. The repository root is the parent of the
cli/ directory that contains this file.

Usage Example:
from lib.logger import ScriptLogger, ConsoleAndLog
# Setup logger at the start of your script
ScriptLogger.setup('your-script-name')
# ConsoleAndLog can be used to display the SAME message to BOTH the console and log file
ConsoleAndLog.info("Starting process...")
try:
    # do something
    pass
except Exception as e:
    ConsoleAndLog.error("Process failed", e)
"""
```

- `VERSION`: PATCH bump from `v0.1.0/2025-02-28`. The interface change is backward compatible (the default moves from `"cli/logs"` to `None`, and no caller passes `log_dir`). The date is the implementation date. `date +%F` on the review day printed `2026-12-22`, which matches PLAN.md D3. If the implementation happens on a later day, use that date (5.1).
- The usage example is unchanged and stays valid (5.2).

### Imports

```python
import logging
import sys
from pathlib import Path
from typing import Optional, Callable, Union
```

`Union` is the only addition. The module still imports only the standard library, so it cannot import `lib.gitops` directly or indirectly (1.7).

### Constants

Placed after the imports, before `class ScriptLogger`:

```python
# The repository root is the parent of the cli/ directory that holds this file
# (<root>/cli/lib/logger.py). This is the same anchor as Git.get_repo_root(),
# duplicated here because gitops.py imports Log from this module, so importing
# Git here would be circular. tests/test_logger_log_dir.py checks that the two
# stay equal.
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LOG_DIR = REPO_ROOT / "cli" / "logs"
```

`parents[0]` is `cli/lib`, `parents[1]` is `cli`, and `parents[2]` is the repository root. `resolve()` follows symlinks the same way `Git.get_repo_root()` and the scripts' `Path(__file__).resolve().parent.parent` do. Computing the constants only resolves a path. It does not read or create files.

### `ScriptLogger.setup`

```python
@classmethod
def setup(cls, script_name: str, log_dir: Optional[Union[str, Path]] = None) -> logging.Logger:
    """Initialize the logger for a specific script.

    The first call in a process creates the log directory, adds the file and
    console handlers, and fixes the log path. Later calls return the same
    logger and ignore their arguments. The directory never depends on the
    current working directory.

    Args:
        script_name (str): Name of the script (e.g., 'deploy', 'build'). The log
            file is named script-<script_name>.log.
        log_dir (str | Path, optional): Directory for the log file.
            None uses DEFAULT_LOG_DIR (<repository root>/cli/logs).
            An absolute path is used as given.
            A relative path is joined to the repository root (REPO_ROOT), not
            to the current directory. ~ and environment variables are not
            expanded. Defaults to None.

    Returns:
        logging.Logger: The configured logger instance.

    Raises:
        OSError: If the log directory cannot be created, for example
            PermissionError on a read-only checkout, or FileExistsError when
            a file exists at that path.

    Example:
        First call in a process, from any current directory:

        >>> logger = ScriptLogger.setup('deploy')
        >>> logger.handlers[0].baseFilename == str(DEFAULT_LOG_DIR / 'script-deploy.log')
        True
    """
    if cls._instance is None:
        if log_dir is None:
            log_path = DEFAULT_LOG_DIR
        else:
            log_path = Path(log_dir)
            if not log_path.is_absolute():
                log_path = REPO_ROOT / log_path
        log_path.mkdir(parents=True, exist_ok=True)
        logger = logging.getLogger(script_name)
        logger.setLevel(logging.INFO)
        if not logger.handlers:
            cls._add_handlers(logger, log_path, script_name)
        cls._instance = logger
    return cls._instance
```

- The three branches implement 1.3, 1.4, and 1.5. Every branch yields an absolute path, so nothing is created relative to the current directory (1.6).
- `REPO_ROOT / log_path` alone would also return an absolute `log_path` unchanged, because `pathlib` discards the left side when the right side is absolute. The explicit `is_absolute()` check keeps the three cases readable and matches the docstring.
- The path is not passed through `resolve()`. A value such as `"../logs"` keeps its `..`, and `FileHandler` normalizes it with `os.path.abspath`. `log_dir` comes from code in this repository, not from user input (PLAN.md 4.1).
- `log_dir=""` becomes `Path(".")`, which is relative, so the log goes to the repository root itself. No caller does this. The docstring rule covers it.
- On Windows a drive-relative value such as `C:logs` is not absolute and is joined by `pathlib` rules. No caller uses one. The docstring says relative values are joined to the repository root.
- `mkdir(parents=True, exist_ok=True)`, the singleton check, `logging.getLogger(script_name)`, the `if not logger.handlers` guard, and `_add_handlers` are unchanged (2.1 to 2.3).

### Unchanged code

`_add_handlers`, `get_logger`, `Log`, `ConsoleAndLog`, `log_info`, `log_warn`, and `log_error` are not edited (1.8, 2.3, 2.4). `ScriptLogger` has no class docstring today. Adding one is not part of this change.

## Root `.gitignore`

Line 27 changes from `cli/logs` to `**/cli/logs/`. The comment block on lines 24 to 26 and every other line stay as they are (3.2).

The file is stored and checked out with CRLF (`git ls-files --eol .gitignore` prints `i/crlf w/crlf`, and `core.autocrlf` is `false`). The edit must write `**/cli/logs/\r\n`. A byte-safe way:

```bash
# Run at the repository root
sed -i 's#^cli/logs\r$#**/cli/logs/\r#' .gitignore
# Exactly one line changed, and it still ends in ^M$
git diff --stat .gitignore
cat -A .gitignore | grep -n 'cli/logs'
```

Pattern behavior (3.3), checked during design in a throwaway repository with a CRLF `.gitignore` containing only `**/cli/logs/`:

| Path | `git check-ignore --no-index` |
|------|-------------------------------|
| `cli/logs/x.log` | ignored |
| `cli/cli/logs/x.log` | ignored |
| `samconfigs/acme/cli/logs/x.log` | ignored |
| `samconfigs/acme/logs/x.toml` | not ignored |
| `cli/lib/logger.py` | not ignored |

The trailing slash limits the match to directories, so a samconfig project named `logs` (allowed by `NAME_ARGUMENT_PATTERN`) is not affected. No `cli/.gitignore` is added, and `update.py` and `.github/workflows/deploy-to-s3.yml` are not touched (3.4).

## Error handling

| Condition | Behavior | Change |
|-----------|----------|--------|
| Log directory cannot be created (read-only checkout, permission denied, a file named `logs`) | `mkdir` raises an `OSError` subclass. The scripts call `setup()` at import, so the script stops with a traceback | None (2.1) |
| Log file cannot be opened | `FileHandler` raises `OSError` | None |
| `logger.py` not located at `<root>/cli/lib/` | `REPO_ROOT` points elsewhere, the same as `Git.get_repo_root()` | None. Both anchors share the assumption |

## Tests

### New file `tests/test_logger_log_dir.py`

Runs under the existing pytest setup. It uses only `logging`, `pathlib`, `shutil`, `uuid`, `pytest`, and the modules under test. It does not use AWS, the network, or git commands (4.1). `tests/conftest.py` already puts `cli/` on `sys.path` and patches `Git.exit_if_not_on_required_branch`, which these tests never call. Importing `Git` for the anchor test does not run git: `Git.get_repo_root()` only resolves a path.

Imports:

```python
import logging
import shutil
import uuid
from pathlib import Path

import pytest

from lib.gitops import Git
from lib.logger import DEFAULT_LOG_DIR, REPO_ROOT, Log, ScriptLogger
```

### Fixture

```python
@pytest.fixture
def fresh_logger():
    """Give a test an uninitialized ScriptLogger and clean up after it.

    Yields a function that returns a unique script name. Teardown closes and
    removes the handlers on <name> and <name>_file_only, deletes
    <repository root>/cli/logs/script-<name>.log, removes any directory
    registered with register_dir, and restores ScriptLogger._instance.
    """
```

Behavior:

1. Save `ScriptLogger._instance`, then set it to `None` so `setup()` runs its first-call path.
2. Yield a small helper object with two methods:
   - `new_name(label)` returns `f"test-logdir-{label}-{uuid.uuid4().hex[:8]}"` and records it. Unique names keep `logging.getLogger(<name>)` free of handlers from other tests (4.3).
   - `register_dir(path)` records a directory to remove in teardown.
3. Teardown, in a `try`/`finally` so it runs even when the test fails:
   - For every recorded name, for `logging.getLogger(name)` and `logging.getLogger(f"{name}_file_only")`: remove each handler, then close it. Closing first matters on Windows, where an open file cannot be deleted.
   - Delete `DEFAULT_LOG_DIR / f"script-{name}.log"` with `unlink(missing_ok=True)`.
   - Remove each registered directory with `shutil.rmtree(path, ignore_errors=True)`.
   - Restore the saved `ScriptLogger._instance` (A1). Other test modules import scripts that call `setup()` at import, and later `ConsoleAndLog` calls would raise `RuntimeError` if the instance were left as `None`.

A helper `_file_handler(logger)` returns the first `logging.FileHandler` in `logger.handlers`, so the tests do not depend on handler order.

### Test cases (4.2)

| Test | Setup | Assertions |
|------|-------|------------|
| `test_default_dir_from_cli_directory` | `monkeypatch.chdir(REPO_ROOT / "cli")`, `setup(name)` | `Path(_file_handler(logger).baseFilename) == DEFAULT_LOG_DIR / f"script-{name}.log"`; that file exists; `REPO_ROOT / "cli" / "cli" / "logs"` does not exist, with an assertion message that names the stray directory |
| `test_default_dir_from_outside_repository` | `monkeypatch.chdir(tmp_path)`, `setup(name)` | Guard: `REPO_ROOT not in tmp_path.resolve().parents`; the log path equals `DEFAULT_LOG_DIR / f"script-{name}.log"`; `list(tmp_path.iterdir()) == []` |
| `test_absolute_log_dir_used_as_given` | Parametrized over `str` and `Path`; `log_dir = tmp_path / "abs-logs"` converted to the parameter type; `setup(name, log_dir)` | Log path equals `tmp_path / "abs-logs" / f"script-{name}.log"`; no `script-{name}.log` under `DEFAULT_LOG_DIR` |
| `test_relative_log_dir_resolves_under_repo_root` | `monkeypatch.chdir(tmp_path)`; `relative = f"cli/logs/test-relative-{uuid.uuid4().hex[:8]}"`; `register_dir(REPO_ROOT / relative)`; `setup(name, relative)` | Log path equals `REPO_ROOT / relative / f"script-{name}.log"`; `list(tmp_path.iterdir()) == []` |
| `test_file_only_log_uses_main_log_file` | `setup(name, tmp_path)`, then `Log.info(marker)` with a unique marker | `logging.getLogger(f"{name}_file_only")` has one `FileHandler` whose `baseFilename` equals the main logger's; the marker appears in the file |
| `test_default_dir_matches_git_repo_root` | none | `DEFAULT_LOG_DIR == Git.get_repo_root() / "cli" / "logs"` (A2); `(REPO_ROOT / "cli" / "lib" / "logger.py").is_file()` |
| `test_logger_imports_only_standard_library` | Parse `logger.py` with `ast` | The imported top-level module names are a subset of `{"logging", "sys", "pathlib", "typing"}` (1.7) |

Notes on the cases:

- The relative test uses a name under `cli/logs/`, so a directory left behind by an interrupted run is still covered by the existing `cli/logs` ignore rule. The current directory is `tmp_path`, so a cwd-relative implementation would create `tmp_path/cli/logs/...` and fail the empty-directory assertion.
- The tests that use `tmp_path` as the log directory or the current directory write nothing under the repository. The two default-directory tests write `script-<name>.log` under the real `cli/logs/`, and the fixture deletes it (4.4).
- `monkeypatch.chdir` restores the current directory after each test (4.4).
- The console handler writes to `sys.stdout`, which pytest captures. The tests log nothing to the console except in the `Log.info` case, which is file-only.

### Existing tests (4.5)

No existing test file changes. None of them references `log_dir`, `cli/logs`, or `ScriptLogger` directly. Tests that import scripts keep calling `setup('<name>')` at import, and after the fix they write to `<root>/cli/logs/` from any current directory (PLAN.md D7).

### Suite runs (4.6)

```bash
# At the repository root, with .ve active
git status --porcelain > /tmp/status-before.txt
python -m pytest
(cd cli && python -m pytest ../tests)
git status --porcelain > /tmp/status-after.txt
diff /tmp/status-before.txt /tmp/status-after.txt   # prints nothing
test ! -e cli/cli && echo "cli/cli absent"
```

## Versioning, changelog, and docs

### `VERSION` (5.1)

`cli/lib/logger.py`: `v0.1.0/2025-02-28` to `v0.1.1/<implementation date>`. No script `VERSION` changes, because no script is edited.

### `CHANGELOG.md` (5.4)

Add to `## v0.0.23 (unreleased)` without editing existing text. `CHANGELOG.md` uses LF line endings.

Under `### Fixed`, after the `Script: update.py v0.2.1` entry:

````markdown
- **Library: logger.py v0.1.1** - Fixed log files being written relative to the current directory [Spec: 0-0-23-lib-logger-py-log-directory-is-relative-to-the](.kiro/specs/0-0-23-lib-logger-py-log-directory-is-relative-to-the/), addresses [#26](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/26)
  - Logs from `config.py`, `create_repo.py`, `delete.py`, `deploy.py`, `import.py`, `report_pipelines_managed_arns_param.py`, and `update.py` now always go to `<repository root>/cli/logs/`, regardless of the current directory. Running a script from `cli/` or any other directory no longer creates a `cli/logs/` directory there.
  - A relative `log_dir` passed to `ScriptLogger.setup()` now resolves against the repository root instead of the current directory. An absolute `log_dir` is used as given.
  - The first `update.py` run that installs this fix still runs the old code and writes its log relative to the current directory. Later runs use the new location.
  - **Action for admins of installs where scripts were run from a directory other than the repository root, and of new installs from the v0.0.19 to v0.0.22 release zips:** remove the stray log directories (for example `cli/cli/logs/`) and widen the `.gitignore` pattern. `update.py` does not update `.gitignore`.

    ```bash
    # Run at the root of your SAM config repository, on main
    # List stray log directories (the real cli/logs is skipped)
    find . -path ./cli/logs -prune -o -type d -path '*/cli/logs' -print
    # List stray log files tracked by git
    git ls-files -- '*/cli/logs/*'
    # For each tracked directory listed, stop tracking it (example: cli/cli/logs)
    git rm -r --cached cli/cli/logs
    # Delete each stray directory listed by find
    rm -r cli/cli/logs
    # In the root .gitignore, replace the line cli/logs with **/cli/logs/
    git add .gitignore
    git commit -m "Remove stray log directories and ignore **/cli/logs/"
    ```
````

Under `### Changed`, after the `defaults/pipeline/sample.defaults.json` entry:

```markdown
- **.gitignore** - Widened the log directory pattern from `cli/logs` to `**/cli/logs/`, so stray `cli/logs/` directories anywhere in the repository are ignored [Spec: 0-0-23-lib-logger-py-log-directory-is-relative-to-the](.kiro/specs/0-0-23-lib-logger-py-log-directory-is-relative-to-the/), addresses [#26](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/26) (This will only affect new installs, not updates from the update.py script)
```

The `git ls-files` pathspec was checked during design: in a throwaway repository with tracked `cli/logs/a.log`, `cli/cli/logs/b.log`, and `samconfigs/acme/cli/logs/c.log`, it listed only the last two.

### Other files (5.5)

`docs/SCRIPT-GUIDE.md` line 25 ("look in `cli/logs/`") becomes true from any directory and needs no edit. `README.md`, `AGENTS.md`, and `AGENTS-FOR-END-USE.md` do not change.

## Verification (6.1 to 6.3)

`-h` writes no log lines. During design, `.ve/bin/python cli/config.py -h` from the repository root left `cli/logs/script-config.log` at 367,209 bytes before and after. `setup()` opens the file in append mode at import, which creates the directory and an empty file if they are missing, and argparse exits before any `Log` call. Because the log content does not show where the file handler points, the verification checks the three conditions in 6.1: an unchanged log size, no stray directories, and the handler path printed by a probe.

```bash
ROOT=$(git rev-parse --show-toplevel)
TMP=$(mktemp -d)
LOG="$ROOT/cli/logs/script-config.log"
SIZE_BEFORE=$(wc -c < "$LOG")

# 1. -h from cli/ and from outside the repository: exit status 0, no log lines written
(cd "$ROOT/cli" && ./config.py -h > /dev/null; echo "exit $?")      # exit 0
(cd "$TMP" && "$ROOT/cli/config.py" -h > /dev/null; echo "exit $?")  # exit 0
SIZE_AFTER=$(wc -c < "$LOG")
test "$SIZE_BEFORE" = "$SIZE_AFTER" && echo "log size unchanged"

# 2. No stray directories
test ! -e "$ROOT/cli/cli" && echo "cli/cli absent"
test -z "$(ls -A "$TMP")" && echo "temp dir empty"

# 3. The handler that config.py's import creates points at the default log file from both directories
PROBE='import logging, sys; sys.path.insert(0, sys.argv[1]); from lib.logger import ScriptLogger; l = ScriptLogger.setup("config"); print(next(h.baseFilename for h in l.handlers if isinstance(h, logging.FileHandler)))'
(cd "$ROOT/cli" && python -c "$PROBE" "$ROOT/cli")   # prints $ROOT/cli/logs/script-config.log
(cd "$TMP" && python -c "$PROBE" "$ROOT/cli")        # prints $ROOT/cli/logs/script-config.log
test -z "$(ls -A "$TMP")" && echo "temp dir still empty"
rmdir "$TMP"

# 4. No stray log directories or tracked stray logs (6.2)
cd "$ROOT"
find . -path ./cli/logs -prune -o -type d -path '*/cli/logs' -print   # prints nothing
git ls-files -- '*/cli/logs/*'                                        # prints nothing
```

Run with `.ve` active. The probe runs the same `setup('config')` call that `config.py` makes at import. None of these commands contacts AWS, runs a script beyond `-h`, or pushes (6.3).

## Design decisions beyond the requirements

| # | Decision | Why |
|---|----------|-----|
| B1 | The relative-path test uses a directory under `cli/logs/` | A directory left by an interrupted run stays ignored by both the old and the new pattern |
| B2 | The absolute-path test is parametrized over `str` and `Path` | 1.2 accepts both types |
| B3 | An `ast` test checks that `logger.py` imports only `logging`, `sys`, `pathlib`, and `typing` | Guards 1.7 against a future import that would make the module circular with `gitops.py` |
| B4 | The fixture removes handlers before closing them and closes them before deleting files | Deleting an open file fails on Windows |

## Requirements traceability

| Requirement | Design section |
|-------------|----------------|
| 1.1 | `cli/lib/logger.py`: Constants |
| 1.2 to 1.6 | `ScriptLogger.setup`; Current vs. target behavior |
| 1.7 | Imports; Constants comment; test `test_logger_imports_only_standard_library` |
| 1.8 | Current vs. target behavior; Unchanged code; test `test_file_only_log_uses_main_log_file` |
| 2.1 to 2.4 | `ScriptLogger.setup` (unchanged parts); Unchanged code; Error handling |
| 2.5 | Overview |
| 3.1 to 3.4 | Root `.gitignore` |
| 4.1 to 4.4 | Tests: New file, Fixture, Test cases |
| 4.5 | Tests: Existing tests |
| 4.6 | Tests: Suite runs |
| 5.1 | Header and module docstring; `VERSION` |
| 5.2 | Header and module docstring |
| 5.3 | `ScriptLogger.setup` docstring |
| 5.4 | `CHANGELOG.md` |
| 5.5 | Overview; Other files |
| 6.1 to 6.3 | Verification |
