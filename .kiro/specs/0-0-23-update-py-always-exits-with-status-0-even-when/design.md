# Design: update.py Exits with the Correct Status

## Overview

The work changes one script, `cli/update.py`. No `cli/lib/` file changes (9.3). Tests, `docs/SCRIPT-GUIDE.md`, and `CHANGELOG.md` are updated (11.6).

| Piece | Location | Kind | Purpose |
|-------|----------|------|---------|
| `_UnsuccessfulOutcome` | `cli/update.py` | new private `Enum` base | Makes every non-success outcome falsy, so `True` stays the only truthy result (4.1, 7.1) |
| `PullOutcome` | `cli/update.py` | new `Enum` | `DECLINED`, `FAILED` (4.1) |
| `PushOutcome` | `cli/update.py` | new `Enum` | `NO_CHANGES`, `DECLINED`, `COMMIT_FAILED`, `PUSH_FAILED` (7.1) |
| `REDACTED_TEXT` and three patterns | `cli/update.py` | new module constants | Values for `_redact()` (SEC-BASELINE-1, -2) |
| `_redact(text)` | `cli/update.py` | new pure module function | Removes credentials, tokens, and credential-bearing URL parts from a string |
| `_redacted_traceback()` | `cli/update.py` | new module function | `_redact(traceback.format_exc())` |
| `_get_extraction_failure_lines(failed_count, target_dirs, is_dryrun)` | `cli/update.py` | new pure module function | Lines of the partial-extraction error (6.2, 6.3) |
| `UpdateManager.download_zip()` | `cli/update.py` | changed method | Annotation and docstring only, plus redaction (5.3) |
| `UpdateManager.update_from_zip()` | `cli/update.py` | changed method | Counts per-file failures and returns `False` when any file failed (6.1 to 6.7) |
| `GitOperationsManager.pull_changes()` | `cli/update.py` | changed method | Returns `True`, `PullOutcome.DECLINED`, or `PullOutcome.FAILED` (4.1) |
| `GitOperationsManager.push_changes()` | `cli/update.py` | changed method | Returns `True` or a `PushOutcome`, and prints the 7.2 and 7.3 errors (7.1 to 7.3) |
| `GitOperationsManager._report_git_failure()` | `cli/update.py` | new static method | Writes the two error lines, the log entries, and the traceback for 7.2 and 7.3 |
| `GitOperationsManager.final_confirm_update()` | `cli/update.py` | changed method | Re-raises `KeyboardInterrupt` and `click.Abort` (3.4) |
| `main()` | `cli/update.py` | rewritten function | `-> int`, constructs the managers inside the outer `try`, maps every outcome to 0 or 1 (1.1 to 8.4) |
| Entry point | `cli/update.py` | changed | `sys.exit(main())` (1.2) |
| `EPILOG` | `cli/update.py` | changed constant | Gains an `Exit Status` block (11.4) |
| `VERSION` | `cli/update.py` | changed constant | `v0.2.1/<implementation date>` (11.1) |

No argument, option, flag, or prompt changes (9.1).

## Current vs. target flow

```text
main() today                                 Target
-------------------------------------------  ---------------------------------------------------------
parse_args()                                 (unchanged)
Git.exit_if_not_on_required_branch()         (unchanged, still before the try)
GitOperationsManager(), UpdateManager()      moved inside the outer try
  (before the try: errors print a
  traceback and exit 1)
try:                                         try:
                                               GitOperationsManager(), UpdateManager()
  Log argv, version, header                    Log argv (redacted), version, header
  confirm_update() False -> return False       -> return 1
  pull_changes() (result ignored)              FAILED: headless -> return 1
                                                       interactive -> click.confirm(...);
                                                       no -> return 1
  try:                                         try:
    download_zip()                               download_zip(); False -> "Update failed!", return 1
    final_confirm_update() False -> return       False -> return 1
    update_from_zip() -> success                 update_from_zip() -> is_updated
                                               except (KeyboardInterrupt, click.Abort): raise
  except TokenRetrievalError: sys.exit(1)      -> return 1
  except Exception: sys.exit(1)                -> return 1
  finally: remove temp zip                     (unchanged)
  success: push_changes()                      True -> return 0
                                               NO_CHANGES, DECLINED -> warning, return 0
                                               COMMIT_FAILED, PUSH_FAILED -> return 1
  not success: "Update failed!"                -> return 1
except Exception: sys.exit(1)                except (KeyboardInterrupt, click.Abort) -> return 1
                                             except TokenRetrievalError -> return 1
                                             except click.UsageError -> return 1
                                             except Exception -> return 1
finally: print(); return success             finally: print()
main()                                       sys.exit(main())
```

## Outcome types

`pull_changes()` and `push_changes()` keep returning `True` on success, which `TestUpdateGitOperations` asserts with `is True` (10.8). Every other result is an `Enum` member whose truth value is `False`. A caller that still writes `if git_manager.push_changes():` gets the old meaning: only a push counts as success.

```python
from enum import Enum
from typing import Dict, List, Literal, Optional, Union


class _UnsuccessfulOutcome(Enum):
    """Base for git outcomes other than success.

    Members are falsy so that ``True`` remains the only truthy result of
    ``pull_changes()`` and ``push_changes()``.
    """

    def __bool__(self) -> bool:
        return False


class PullOutcome(_UnsuccessfulOutcome):
    """Results of ``GitOperationsManager.pull_changes()`` other than a pull."""

    DECLINED = "declined"   # the user answered NO
    FAILED = "failed"       # git pull returned a non-zero status


class PushOutcome(_UnsuccessfulOutcome):
    """Results of ``GitOperationsManager.push_changes()`` other than a push."""

    NO_CHANGES = "no_changes"        # git status --porcelain was empty
    DECLINED = "declined"            # the user answered NO
    COMMIT_FAILED = "commit_failed"  # git status, git add, or git commit failed
    PUSH_FAILED = "push_failed"      # git push failed after a local commit
```

`main()` compares with `is` (`result is PullOutcome.FAILED`, `result is True`), never by truth value, so a falsy member cannot be mistaken for another.

Alternatives considered:

- *Return `False` for a choice and raise an exception for a git error.* `push_changes()` would return `False` for both "no changes" and "declined", which 7.1 requires to be distinct.
- *Return string constants.* Strings are truthy, so `if push_changes():` would treat a failure as success. The `Enum` gives the same readability without that trap.

## Redaction (SEC-BASELINE-1, SEC-BASELINE-2)

Exception text that `update.py` writes can carry a URL. A `requests` `HTTPError` reads `404 Client Error: Not Found for url: https://...`, and the GitHub source in `defaults/settings.json` may hold a query string. `_redact()` is applied to every exception-derived message and traceback that `update.py` writes, and to the logged `sys.argv`. It leaves text without secrets unchanged, so existing messages stay the same (9.1).

```python
REDACTED_TEXT = "***"

# scheme://user:password@host -> scheme://***@host
_URL_USERINFO_PATTERN = re.compile(r"(?P<scheme>\b[a-zA-Z][a-zA-Z0-9+.\-]*://)[^/\s@]+@")

# ?X-Amz-Signature=..., &access_token=..., &api_key=... -> value replaced
_SENSITIVE_QUERY_PATTERN = re.compile(
    r"(?P<key>[?&][^=&\s]*(?:token|signature|secret|password|credential|auth|key)[^=&\s]*=)"
    r"[^&\s'\"]+",
    re.IGNORECASE,
)

# AWS access key IDs, GitHub tokens, and bearer tokens
_TOKEN_PATTERN = re.compile(
    r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"
    r"|\bgh[pousr]_[A-Za-z0-9]{20,}\b"
    r"|\bgithub_pat_[A-Za-z0-9_]{20,}\b"
    r"|(?<=\bBearer )[A-Za-z0-9._~+/=\-]+",
    re.IGNORECASE,
)


def _redact(text: str) -> str:
    """Remove credentials, tokens, and credential-bearing URL parts from text.

    Args:
        text: A message, traceback, or argument list that may contain secrets.

    Returns:
        The text with URL user info, sensitive query parameter values, AWS
        access key IDs, GitHub tokens, and bearer tokens replaced by
        ``REDACTED_TEXT``. Text without such values is returned unchanged.

    Example:
        >>> _redact("Not Found for url: https://u:p@github.com/o/r.zip?token=abc")
        'Not Found for url: https://***@github.com/o/r.zip?token=***'
    """
    text = _URL_USERINFO_PATTERN.sub(rf"\g<scheme>{REDACTED_TEXT}@", text)
    text = _SENSITIVE_QUERY_PATTERN.sub(rf"\g<key>{REDACTED_TEXT}", text)
    return _TOKEN_PATTERN.sub(REDACTED_TEXT, text)


def _redacted_traceback() -> str:
    """Return the current exception's traceback with secrets removed."""
    return _redact(traceback.format_exc())
```

`re` is added to the imports. The `versionId` query parameter of an S3 source does not match `_SENSITIVE_QUERY_PATTERN` and stays visible.

Call sites. Every `str(e)` and `{e}` in a message becomes `_redact(str(e))`, and every `traceback.format_exc()` becomes `_redacted_traceback()`:

- `UpdateManager.update_source()`: `Error getting latest release tag` and its traceback
- `UpdateManager.get_latest_github_release()`: the `ConsoleAndLog.error` line and the re-raised `Exception` text
- `UpdateManager.download_zip()`: both `Error downloading zip file` branches and their tracebacks
- `UpdateManager.update_from_zip()`: `Failed to extract ...`, `Error updating from zip`, and their tracebacks
- `GitOperationsManager.pull_changes()`: `Failed to pull changes` and its traceback
- `GitOperationsManager._report_git_failure()` (new)
- `GitOperationsManager.final_confirm_update()`: `Error during confirmation prompt` and its traceback
- `main()`: `Log.info(_redact(f"{sys.argv}"))`, and every handler in the inner and outer `try`

Git's own output is not captured by `update.py` (the `subprocess.run` calls pass no `capture_output`, except `git status`), so it goes to the terminal directly and is outside these requirements. The `CalledProcessError` text that `update.py` does write holds only the command and exit status.

## `UpdateManager.download_zip()` (5.3, 5.4)

The signature and docstring become:

```python
def download_zip(self) -> Union[str, bool]:
    """Download the update zip, or locate the local zip, and return its path.

    For a GitHub or S3 source the zip is written to a new temporary file.
    For a local source the configured path is returned as is, and no
    temporary file is created. The temporary file is removed when the
    download fails or is interrupted, so a file exists only when its path
    is returned.

    Returns:
        Union[str, bool]: The path of the zip when the download succeeded or
        the local zip exists. ``False`` when the GitHub or S3 download failed;
        the error is already printed and logged.

    Raises:
        click.UsageError: When a local source does not exist or is not a
            ``.zip``, or when the source type is not GitHub, S3, or local.
        KeyboardInterrupt: When the download is interrupted. The temporary
            file is removed first.
    """
```

### Temporary file handling (5.4)

Today the method opens `tempfile.NamedTemporaryFile(suffix='.zip', delete=False)` before it branches on `src_type`. It leaks that file in four cases: a handled GitHub or S3 failure (returns `False`), every local source (returns `self.source`), an invalid local path or source type (raises `click.UsageError`), and an exception that is not an `Exception`, such as `KeyboardInterrupt` during `requests.get`. `main()` removes the zip only when it receives a path, so it cannot clean up any of these.

The target structure:

1. Print and log `Downloading zip file from ...` first, as today (9.1).
2. Handle `local` first: return `self.source` when it exists and ends with `.zip`, otherwise raise `click.UsageError(f"Invalid local path: {self.source}")`. No temporary file exists yet.
3. If `src_type` is neither `github` nor `s3`, raise `click.UsageError(f"Invalid source/ver combo: {self.src_ver} from {self.source}")`. The message is unchanged.
4. Open the temporary file and record `temp_path = temp_zip.name`. Inside an outer `try`, run the existing GitHub or S3 branch in a `with temp_zip:` block. Each branch keeps its own `try`/`except Exception` with the existing redacted messages and returns `temp_path` on success. On a handled failure the branch no longer returns `False` itself; control falls out of the `with` block.
5. After the `with` block (handled failure): call `_remove_temp_zip(temp_path)` and return `False`.
6. `except BaseException:` on the outer `try` (an unhandled exception, including `KeyboardInterrupt`): call `_remove_temp_zip(temp_path)`, then `raise`. The `with` block has already closed the file, so removal also works on Windows.

```python
def _remove_temp_zip(path: str) -> None:
    """Remove a temporary zip that download_zip() will not return.

    Logs the removal with ``Log.info``. A removal error is logged with
    ``Log.warning`` and not raised, so it cannot replace the download's
    own result or exception. Prints nothing to the console.

    Args:
        path: Path of the temporary zip file.
    """
```

`_remove_temp_zip()` is a module function next to `_redacted_traceback()`. It uses `os.remove`, treats a missing file as already removed (no warning), and catches `OSError` for the warning. Its log text: `Temporary zip file {path} removed after the download did not complete` and `Could not remove temporary zip file {path}: {_redact(str(e))}`.

The success paths, messages, and return values are unchanged. `main()` is unchanged: its inner `finally` still removes the zip when it received a path, which also covers a cancellation after the download (3.5).

## `UpdateManager.update_from_zip()` (6.1 to 6.7)

A counter `failed_count = 0` is set before the outer `try`. The per-file `except Exception` adds 1 after its existing `ConsoleAndLog.error` and traceback log. The `is_allowed_file` skip uses `continue` before the extraction and never reaches that `except`, so skipped files are not counted (6.5). The path-traversal `raise ValueError` is inside the per-file `try`, so a member that fails it is counted (6.7). The check itself does not change.

The zip-level `except` keeps `Error updating from zip: ...` and `return False` (6.4). After the `try`:

```python
if failed_count > 0:
    for line in _get_extraction_failure_lines(failed_count, self.target_dirs, self.dryrun):
        ConsoleAndLog.error(line)
    return False

return True
```

```python
def _get_extraction_failure_lines(failed_count: int, target_dirs: List[str], is_dryrun: bool) -> List[str]:
    """Build the error lines for an extraction where some files failed.

    Args:
        failed_count: Number of zip members that failed to extract.
        target_dirs: The configured target directories, in settings order.
        is_dryrun: True when ``--dryrun`` is set. No files were written, so
            no restore steps are given.

    Returns:
        List[str]: One line with the count, followed by two restore lines
        unless ``is_dryrun`` is True.

    Example:
        >>> _get_extraction_failure_lines(2, ['docs', 'cli'], False)
        ['Failed to extract 2 file(s) from the zip.',
         'To restore the working tree, run: git checkout -- docs cli',
         "Then run 'git status' to find new untracked files added by the update."]
    """
    lines = [f"Failed to extract {failed_count} file(s) from the zip."]
    if not is_dryrun:
        lines.append(f"To restore the working tree, run: git checkout -- {' '.join(target_dirs)}")
        lines.append("Then run 'git status' to find new untracked files added by the update.")
    return lines
```

The docstring of `update_from_zip()` gains Args (`zip_location`), Returns (`True` when every target member was extracted or, with `--dryrun`, would be; `False` when the zip cannot be read or any member failed), and a note that it raises nothing: errors are caught and reported.

## `GitOperationsManager.pull_changes()` (4.1 to 4.3)

```python
def pull_changes(self) -> Union[Literal[True], PullOutcome]:
    """Ask whether to pull, then run git pull in the repository root.

    Headless mode pulls without asking.

    Returns:
        ``True`` when git pull succeeded. ``PullOutcome.DECLINED`` when the
        user answered NO. ``PullOutcome.FAILED`` when git pull returned a
        non-zero status; the error is already printed and logged.

    Raises:
        click.Abort: When the user presses Ctrl+C or ends input at the prompt.
    """
```

The body is today's body with two changes: `return False` after the prompt becomes `return PullOutcome.DECLINED`, and `return False` in the `except subprocess.CalledProcessError` becomes `return PullOutcome.FAILED`. The existing `Failed to pull changes: ...` message and log entries stay, with redaction.

The "Continue despite git pull failure?" prompt is in `main()`, not here, so `pull_changes()` reports what happened and `main()` decides what it means for the run.

## `GitOperationsManager.push_changes()` (7.1 to 7.4)

The single `try` splits into three so each failure is reported for what it left behind:

```python
def push_changes(self) -> Union[Literal[True], PushOutcome]:
    """Show the changes, ask whether to commit and push, then commit and push to main.

    Headless mode commits with the default message and pushes without asking.

    Returns:
        ``True`` when the changes were committed and pushed.
        ``PushOutcome.NO_CHANGES`` when git status reports nothing to commit.
        ``PushOutcome.DECLINED`` when the user answered NO.
        ``PushOutcome.COMMIT_FAILED`` when git status, git add, or git commit
        failed. ``PushOutcome.PUSH_FAILED`` when git push failed after the
        commit. Failures are already printed and logged.

    Raises:
        click.Abort: When the user presses Ctrl+C or ends input at a prompt.
    """
    try:
        status = subprocess.run(["git", "status", "--porcelain"], check=True,
                                capture_output=True, text=True, cwd=Git.get_repo_root())
    except subprocess.CalledProcessError as e:
        self._report_git_failure("Failed to commit changes", COMMIT_FAILED_TEXT, e)
        return PushOutcome.COMMIT_FAILED

    if not status.stdout.strip():
        ConsoleAndLog.info("No changes to commit")
        return PushOutcome.NO_CHANGES

    # ... status listing and YES/NO prompt, unchanged ...

    if choice.strip() != 'YES':
        ConsoleAndLog.info("Push cancelled by user")
        return PushOutcome.DECLINED

    # ... commit message prompt, unchanged ...

    try:
        ConsoleAndLog.info("Committing changes...")
        subprocess.run(["git", "add", "."], check=True, cwd=Git.get_repo_root())
        subprocess.run(["git", "commit", "-m", commit_msg], check=True, cwd=Git.get_repo_root())
    except subprocess.CalledProcessError as e:
        self._report_git_failure("Failed to commit changes", COMMIT_FAILED_TEXT, e)
        return PushOutcome.COMMIT_FAILED

    try:
        ConsoleAndLog.info("Pushing changes...")
        subprocess.run(["git", "push", "origin", REQUIRED_BRANCH], check=True, cwd=Git.get_repo_root())
    except subprocess.CalledProcessError as e:
        self._report_git_failure("Failed to push changes", PUSH_FAILED_TEXT, e)
        return PushOutcome.PUSH_FAILED

    click.echo(Colorize.success("Changes successfully pushed to repository"))
    return True
```

The `subprocess.run` calls keep their exact arguments, so `test_push_changes_headless_uses_repo_root_and_pushes_to_main` still sees the same four calls (10.8).

Module constants for the second line of each error:

```python
COMMIT_FAILED_TEXT = "The files were updated locally but not committed."
PUSH_FAILED_TEXT = f"The update was committed locally but not pushed to {REQUIRED_BRANCH}."
```

```python
@staticmethod
def _report_git_failure(summary: str, consequence: str, error: subprocess.CalledProcessError) -> None:
    """Print and log a failed git command and what it left behind.

    Args:
        summary: First line, for example "Failed to push changes".
        consequence: Second line, saying what stayed local.
        error: The failed command's exception.
    """
    message = f"{summary}: {_redact(str(error))}"
    click.echo(Colorize.error(message))
    click.echo(Colorize.error(consequence))
    Log.error(message)
    Log.error(consequence)
    Log.error(f"Error occurred at:\n{_redacted_traceback()}")
```

Console output for a failed push:

```text
Failed to push changes: Command '['git', 'push', 'origin', 'main']' returned non-zero exit status 1.
The update was committed locally but not pushed to main.
```

`main()` returns 1 for both failures without printing `No changes pushed to repository.` (7.4).

## `GitOperationsManager.final_confirm_update()` (3.4)

A clause is added ahead of the existing `except Exception`:

```python
except (KeyboardInterrupt, click.Abort):
    raise
```

`click.Abort` is a `RuntimeError` (click 8.1.8 in `.ve`), so without this clause Ctrl+C at the `CONTINUE/CANCEL` prompt prints `Error during confirmation prompt` and returns `False`. `KeyboardInterrupt` is not an `Exception` and already passes through; it is listed so the intent is explicit. The docstring gains Returns and Raises.

`confirm_update()`, `pull_changes()`, and `push_changes()` catch only `subprocess.CalledProcessError`, and the per-file and zip-level handlers in `update_from_zip()` and the download handlers catch `Exception`, which does not include `KeyboardInterrupt`. None of them prompts, so none sees a `click.Abort`. `AWSSessionManager` catches `Exception` around the login, which also lets `KeyboardInterrupt` through.

## `main()` (1.1 to 8.4)

```python
def main() -> int:
    """Run the update and return the process exit status.

    Parses arguments, stops on a branch other than main, then confirms,
    pulls, downloads, extracts, commits, and pushes.

    Returns:
        int: 0 when the update was applied (pushed, nothing to commit, or
        push declined). 1 on any failure or cancellation.

    Raises:
        SystemExit: From ``parse_args()`` for ``-h`` or invalid arguments, and
            from ``Git.exit_if_not_on_required_branch()`` with status 1 when
            the branch check fails. Other code's ``SystemExit`` propagates
            unchanged.
    """
    args = parse_args()
    Git.exit_if_not_on_required_branch(headless=args.headless)
    zip_loc = None

    try:
        git_manager = GitOperationsManager(args.headless)
        update_manager = UpdateManager(args.profile, args.dryrun, args.no_browser)

        Log.info(_redact(f"{sys.argv}"))
        Log.info(f"Version: {VERSION}")

        # ... header, unchanged ...

        if not git_manager.confirm_update():
            ConsoleAndLog.info("Update cancelled by user.")
            return 1

        pull_result = git_manager.pull_changes()
        if pull_result is PullOutcome.FAILED:
            if args.headless:
                return 1
            if not click.confirm("Continue despite git pull failure?", default=False):
                Log.info("Update stopped: user chose not to continue after the git pull failure")
                return 1
            Log.info("User chose to continue despite the git pull failure")

        try:
            zip_loc = update_manager.download_zip()
            if zip_loc is False:
                click.echo(Colorize.error("Update failed!"))
                Log.error("Update failed!")
                return 1

            if not git_manager.final_confirm_update():
                return 1

            is_updated = update_manager.update_from_zip(zip_loc)
        except (KeyboardInterrupt, click.Abort):
            raise
        except TokenRetrievalError as e:
            # existing three lines, redacted
            return 1
        except Exception as e:
            # existing "Error initializing update manager" lines, redacted
            return 1
        finally:
            # existing temporary zip removal, unchanged
            ...

        if not is_updated:
            click.echo(Colorize.error("Update failed!"))
            Log.error("Update failed!")
            return 1

        click.echo(Colorize.success("\nUpdate completed successfully!"))
        Log.info("Update completed successfully!")

        push_result = git_manager.push_changes()
        if push_result is True:
            Log.info("Changes pushed to repository")
            return 0
        if push_result in (PushOutcome.NO_CHANGES, PushOutcome.DECLINED):
            click.echo(Colorize.warning("No changes pushed to repository."))
            Log.info("No changes pushed to repository")
            return 0
        return 1

    except (KeyboardInterrupt, click.Abort):
        click.echo(Colorize.error("Operation cancelled by user"))
        Log.info("Operation cancelled by user")
        return 1
    except TokenRetrievalError as e:
        message = _redact(str(e))
        click.echo(Colorize.error(f"AWS authentication error: {message}"))
        Log.error(f"AWS authentication error: {message}")
        Log.error(f"Error occurred at:\n{_redacted_traceback()}")
        return 1
    except click.UsageError as e:
        message = _redact(e.format_message())
        click.echo(Colorize.error(f"Error: {message}"))
        Log.error(f"Error: {message}")
        Log.error(f"Error occurred at:\n{_redacted_traceback()}")
        return 1
    except Exception as e:
        message = _redact(str(e))
        click.echo(Colorize.error(f"Unexpected error: {message}"))
        Log.error(f"Unexpected error: {message}")
        Log.error(f"Error occurred at:\n{_redacted_traceback()}")
        return 1
    finally:
        print()


if __name__ == '__main__':
    sys.exit(main())
```

Notes:

- `TokenRetrievalError` is the class `update.py` already imports from `lib.aws_session`, which `AWSSessionManager` raises. `lib.aws_session` also imports botocore's class of the same name, but its own definition shadows it.
- `click.UsageError` is a `click.ClickException`, not a `click.Abort`, so the handler order in 8.2 is safe. `format_message()` returns the message without click's own `Error:` prefix.
- `botocore.exceptions.ProfileNotFound` and the `Exception` raised by `get_latest_github_release()` reach the `Exception` handler as `Unexpected error: ...` (8.4). An empty source after a failed release lookup raises `click.UsageError` from `_validate_args()` and reaches the `click.UsageError` handler.
- A `return` inside the inner `try` runs the inner `finally`, which removes the temporary zip, then the outer `finally`, which prints the blank line (1.3, 3.5).
- When `download_zip()` returns `False`, `zip_loc` is `False`, and the inner `finally`'s `if zip_loc and ...` skips the removal, as today.
- `SystemExit` is a `BaseException` and passes every handler (1.4).
- `Update completed successfully!` is printed before the push, as today (2.1). After a failed commit or push it is followed by the 7.2 or 7.3 error and exit 1. Moving the line is a message-order change that 9.1 does not allow.

## `EPILOG` (11.4)

A block is added before the final `Run this script from the 'main' branch ...` line:

```text
-----------------
Exit Status:

    0  The update was applied: pushed, nothing to commit, or push declined.
    1  Any failure or cancellation, including a failed download, a partial
       extraction, a failed git pull, git commit, or git push, and Ctrl+C.
       After a failed or partial extraction, restore the target directories
       with 'git checkout -- <target_dirs>' and check 'git status'.
```

## Error handling

| Condition | Where caught | Console | Status |
|-----------|--------------|---------|--------|
| Branch check fails | `Git.exit_if_not_on_required_branch` | unchanged | 1 (`SystemExit`) |
| `TokenRetrievalError` during construction | outer `try` | `AWS authentication error: ...` | 1 |
| `click.UsageError` during construction | outer `try` | `Error: ...` | 1 |
| Other exception during construction (`ProfileNotFound`, release lookup) | outer `try` | `Unexpected error: ...` | 1 |
| First confirmation not `UPDATE` | `main()` | `Update cancelled by user.` | 1 |
| Pull declined | `main()` | none added | continues |
| Pull failed, headless | `main()` | `Failed to pull changes: ...` | 1 |
| Pull failed, interactive, no | `main()` | `Failed to pull changes: ...`, prompt | 1 |
| Pull failed, interactive, yes | `main()` | `Failed to pull changes: ...`, prompt | rest of run |
| `download_zip()` returns `False` | `main()` | download error, `Update failed!` | 1 |
| `download_zip()` raises | inner `try` | `Error initializing update manager: ...` | 1 |
| Final confirmation `CANCEL` | `main()` | `Update cancelled.` | 1 |
| Zip unreadable | `update_from_zip()` | `Error updating from zip: ...`, `Update failed!` | 1 |
| One or more members fail | `update_from_zip()` | per-file errors, count, restore lines, `Update failed!` | 1 |
| `git status`, `git add`, or `git commit` fails | `push_changes()` | 7.2 lines | 1 |
| `git push` fails | `push_changes()` | 7.3 lines | 1 |
| Nothing to commit | `push_changes()` | `No changes to commit`, `No changes pushed to repository.` | 0 |
| Push declined | `push_changes()` | `Push cancelled by user`, `No changes pushed to repository.` | 0 |
| Pushed | `push_changes()` | existing success lines | 0 |
| `KeyboardInterrupt` or `click.Abort` anywhere in the outer `try` | outer `try` | `Operation cancelled by user` | 1 |
| Any other exception after construction | outer `try` | `Unexpected error: ...` | 1 |

No handler prints a traceback to the console. Every traceback goes through `Log.error`, which writes to the log file only (8.3).

## Testing strategy

All tests run under `cli/requirements-test.txt`, use the autouse `branch_check` fixture, and patch everything that would reach AWS, the network, or git (10.1).

Output assertions:

- Messages printed with `click.echo` are checked with `capsys`.
- `ConsoleAndLog` writes through a `StreamHandler` bound to the `sys.stdout` of the moment `ScriptLogger.setup('update')` ran, which `capsys` does not reliably capture. Tests that check `ConsoleAndLog` text patch `update.ConsoleAndLog` and assert its calls, as `TestUpdateGitOperations` already does.

### New file `tests/test_update_exit_status.py`

Shared helpers in the file:

- `_run_main(argv, update_manager=None)`: sets `sys.argv`, patches `update.UpdateManager` to return a `MagicMock` instance (or applies the given `side_effect`), and returns `update.main()`.
- `_prompt_answers(mapping)`: a `side_effect` for `update.Colorize.prompt` that returns the answer whose key is a substring of the prompt text (`"Type 'UPDATE'"`, `"pull latest changes"`, `"CONTINUE/CANCEL"`, `"commit and push"`, `"commit message"`), and fails the test on an unexpected prompt.
- `_git_run(status_stdout='', fail_on=None)`: a `side_effect` for `update.subprocess.run` that returns an object with `stdout` for `git status`, and raises `subprocess.CalledProcessError` for the first command whose second element equals `fail_on` (`'pull'`, `'status'`, `'add'`, `'commit'`, `'push'`).

`GitOperationsManager` methods run for real in the git rows, against the patched `subprocess.run`. `UpdateManager` is always a mock, with `download_zip.return_value` set to a file under `tmp_path` and `update_from_zip.return_value = True` unless a row says otherwise.

`TestMainExitStatus`, one test per row of 10.2:

| Test | Setup | Assertions |
|------|-------|-----------|
| pushed | headless, status ` M cli/x.py` | returns 0 |
| nothing to commit | headless, status `''` | returns 0, `No changes pushed to repository.` |
| push declined | interactive, push `NO` | returns 0, `No changes pushed to repository.` |
| pull declined | interactive, pull `NO`, status `''` | returns 0, no `git pull` call |
| pull fails, headless | `fail_on='pull'` | returns 1, `download_zip` not called, `click.confirm` not called |
| pull fails, interactive, no | `fail_on='pull'`, `click.confirm` returns `False` | returns 1, `download_zip` not called, confirm called with `"Continue despite git pull failure?"` and `default=False` |
| pull fails, interactive, yes | `fail_on='pull'`, `click.confirm` returns `True`, status `''` | returns 0 |
| download returns `False` | `download_zip.return_value = False` | returns 1, `Update failed!`, `final_confirm_update`, `update_from_zip`, `push_changes` not called |
| download raises | `download_zip.side_effect = click.UsageError('Invalid local path: /x.zip')` | returns 1, `Error initializing update manager`, `update_from_zip`, `push_changes` not called |
| extraction fails | `update_from_zip.return_value = False` | returns 1, `Update failed!`, `push_changes` not called |
| commit fails | headless, `fail_on='commit'` | returns 1, `not committed` in output, `No changes pushed` absent |
| push fails | headless, `fail_on='push'` | returns 1, `not pushed to main` in output, `No changes pushed` absent |
| first confirmation not `UPDATE` | interactive, answer `no` | returns 1, `pull_changes` and `download_zip` not called |
| final confirmation `CANCEL` | interactive | returns 1, `update_from_zip`, `push_changes` not called |
| `KeyboardInterrupt` during download | `download_zip.side_effect = KeyboardInterrupt` | returns 1, `push_changes` not called, cancellation text (10.3) |
| `click.Abort` at final prompt | interactive, the `CONTINUE/CANCEL` answer raises `click.Abort` | returns 1, `update_from_zip` not called, cancellation text, `Error during confirmation prompt` absent |
| construction errors | parametrized `UpdateManager.side_effect`: `TokenRetrievalError('Token has expired')`, `click.UsageError('target_dirs must be a list')`, `RuntimeError('boom')`, `botocore.exceptions.ProfileNotFound(profile='nope')` | returns 1, matching `AWS authentication error:`, `Error:`, or `Unexpected error:` line, no output line starts with `Traceback` (10.4) |
| unexpected exception later | `GitOperationsManager.push_changes` patched with `side_effect=RuntimeError('boom')`, so the error is raised after the inner `try` | returns 1, `Unexpected error: boom`, no output line starts with `Traceback` |

Cancellation tests assert `Operation cancelled by user` is in the output and `Unexpected error` and `Update failed!` are not (10.3).

`test_cancellation_after_download_removes_temp_zip` (3.5): `download_zip` returns a real file in `tmp_path`, `update_from_zip.side_effect = KeyboardInterrupt`. Asserts return 1, the file no longer exists, and `Temporary zip file removed:` is printed. See D3 for why this is a separate test.

`test_entry_point_exit_status` (10.7), parametrized over a failed download (expects code 1) and an applied update (expects code 0). It runs `runpy.run_path('cli/update.py', run_name='__main__')` inside `pytest.raises(SystemExit)`. `run_path` builds a fresh module namespace, so `update.UpdateManager` cannot be patched. The test patches what that namespace imports instead:

- `lib.atlantis.DefaultsLoader`, so `load_settings()` returns `{'updates': {'source': 'https://github.com/63klabs/atlantis-sam-config-scripts', 'ver': 'commit:latest', 'target_dirs': ['cli']}}` (no release lookup)
- `lib.aws_session.AWSSessionManager` (no login)
- `requests.get`: raises `requests.ConnectionError` for the failure case; returns an object with `content` holding a zip with `repo-main/cli/x.py` and a no-op `raise_for_status` for the success case
- `subprocess.run`: `_git_run(status_stdout='')`
- `sys.argv = ['update.py', '--headless', '--dryrun']`

`--dryrun` keeps extraction from writing files, and the GitHub source makes the zip a temporary file that the inner `finally` removes. The test sets `tempfile.tempdir` to `tmp_path` with `monkeypatch` (the fresh namespace imports the same `tempfile` module), and asserts that `tmp_path` holds no `*.zip` after both cases (10.9).

### New file `tests/test_update_download_zip.py` (5.4, 10.9)

An `UpdateManager` is built with `UpdateManager.__new__(UpdateManager)` and given `src_type`, `source`, `src_ver`, and, for S3, a mock `s3_client`. Each test sets `tempfile.tempdir` to a fresh directory under `tmp_path` with `monkeypatch` and patches `update.Log`, `update.ConsoleAndLog`, and `requests.get` as needed.

| Test | Setup | Assertions |
|------|-------|-----------|
| GitHub download fails | `requests.get` raises `requests.ConnectionError` | `False`, temp dir empty, `Log.info` removal entry |
| S3 download fails | `s3_client.get_object` raises `ClientError` | `False`, temp dir empty |
| interrupted download | `requests.get` raises `KeyboardInterrupt` | `KeyboardInterrupt` re-raised, temp dir empty |
| GitHub download succeeds | `requests.get` returns zip bytes | returns a path inside the temp dir, file exists with those bytes |
| local source | existing `.zip` under `tmp_path` | returns that path, temp dir empty |
| invalid local path | missing file | `click.UsageError`, temp dir empty |
| invalid source type | `src_type = 'ftp'` | `click.UsageError`, temp dir empty |
| removal error | GitHub failure, `update.os.remove` raises `PermissionError` | `False`, `Log.warning` called with `Could not remove temporary zip file` |
| missing file at removal | GitHub failure, `update.os.remove` raises `FileNotFoundError` | `False`, no `Log.warning` |

`_remove_temp_zip()` is covered through these cases. The redaction test in `tests/test_update_redaction.py` already sets `tempfile.tempdir` to `tmp_path`, and it gains an assertion that no `*.zip` remains.

### New file `tests/test_update_from_zip.py` (10.5)

An `UpdateManager` is built with `UpdateManager.__new__(UpdateManager)` and given `src_type = 'local'`, `target_dirs`, and `dryrun`, so `__init__` (settings, AWS) never runs. Each test calls `monkeypatch.chdir(tmp_path)` because extraction writes relative to the current directory, builds the zip with `zipfile.ZipFile(...).writestr(...)`, and patches `update.ConsoleAndLog`.

| Test | Members | Assertions |
|------|---------|-----------|
| all extracted | `cli/a.py`, `docs/b.md` | `True`, files written |
| one traversal | `cli/a.py`, `cli/../../evil.py` | `False`, `Failed to extract 1 file(s) from the zip.` logged, `evil.py` not written |
| two traversals | `cli/../../e1.py`, `docs/../../e2.md` | `False`, count 2 |
| restore text | one traversal, `target_dirs=['docs', 'cli']`, `dryrun=False` | `git checkout -- docs cli` line and `git status` line present |
| restore text with one dir | one traversal, `target_dirs=['cli']` | `git checkout -- cli` |
| dry run | one traversal, `dryrun=True` | `False`, count line present, no `git checkout` line, nothing written |
| skipped extension | `cli/a.py`, `cli/image.png` | `True`, no count line |
| not a zip | a text file | `False`, `Error updating from zip:` logged |

`_get_extraction_failure_lines()` gets direct unit tests for the three line shapes.

### New file `tests/test_update_git_outcomes.py` (10.6)

`GitOperationsManager` is tested directly with `update.subprocess.run`, `update.Colorize.prompt`, and `update.ConsoleAndLog` patched.

- `pull_changes()`: headless success returns `True`; interactive `NO` returns `PullOutcome.DECLINED` with no `subprocess.run` call; a failing `git pull` returns `PullOutcome.FAILED` and prints `Failed to pull changes:`.
- `push_changes()`: success returns `True`; empty status returns `PushOutcome.NO_CHANGES`; interactive `NO` returns `PushOutcome.DECLINED`; failing `git status`, `git add`, and `git commit` each return `PushOutcome.COMMIT_FAILED`, print `The files were updated locally but not committed.`, and make no later git call; failing `git push` returns `PushOutcome.PUSH_FAILED` and prints `The update was committed locally but not pushed to main.`
- Every outcome member is falsy, and `True` is the only truthy result.
- `final_confirm_update()` re-raises `click.Abort` and `KeyboardInterrupt` from `Colorize.prompt`.

### New file `tests/test_update_redaction.py` (SEC-BASELINE-1, -2)

- `_redact()` replaces URL user info, `token`, `access_token`, `X-Amz-Signature`, `X-Amz-Credential`, and `X-Amz-Security-Token` values, an `AKIA...` key ID, a `ghp_...` token, a `github_pat_...` token, and a bearer token.
- `_redact()` leaves `s3://63klabs/atlantis/utilities/v2/config_cli.zip?versionId=abc`, a GitHub archive URL, and a `CalledProcessError` message unchanged.
- A `download_zip()` GitHub failure whose `HTTPError` text holds `?token=secret` prints and logs `token=***` and never `secret` (patch `requests.get`, `update.Log`, and capture `click.echo`).
- `main()` logs `sys.argv` through `_redact()`.

### Existing tests (10.8)

- `TestUpdateBlocked` patches the managers and expects the branch check's `SystemExit`. The check stays before the `try`, so it still raises.
- `test_pull_changes_headless_runs_git_pull_in_repo_root` and `test_push_changes_headless_uses_repo_root_and_pushes_to_main` assert `result is True` and the same `subprocess.run` calls, which do not change.
- `test_interactive_main_on_main_does_not_offer_to_switch_branch` calls `update.main()` with `confirm_update` returning `False`. `main()` now returns 1 instead of `False`, and the test ignores the return value.
- The full suite (931 tests at `a05a0da`) must pass.

## Versioning, changelog, and docs

### `VERSION` (11.1)

`cli/update.py` is `v0.2.0/2026-12-21`. A bug fix with no interface change is a PATCH. On the implementation date it becomes `v0.2.1/<YYYY-MM-DD>` (for example `v0.2.1/2026-12-22`). If the date already matches, the marker stays.

### `CHANGELOG.md` (11.2)

A new item at the end of the `### Fixed` list under `## v0.0.23 (unreleased)`. Existing text is not edited.

```markdown
- **Script: update.py v0.2.1** - Fixed the exit status, which was 0 even when the update failed or was cancelled [Spec: 0-0-23-update-py-always-exits-with-status-0-even-when](.kiro/specs/0-0-23-update-py-always-exits-with-status-0-even-when/), addresses [#19](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/19)
  - `update.py` exits 0 when the update was applied (pushed, nothing to commit, or push declined) and 1 on any failure or cancellation.
  - A partial extraction, a failed download, and a failed `git pull`, `git commit`, or `git push` now exit 1. A partial extraction is not pushed, and the error gives the count of failed files and how to restore the working tree.
  - Cancellation, including Ctrl+C, now exits 1 and prints `Operation cancelled by user`.
  - Errors while starting up (for example an unknown `--profile` or invalid update settings) print one error line instead of a traceback.
  - Headless CI jobs that run `update.py` will now fail where they passed before.
  - A failed or interrupted download no longer leaves an empty zip file in the system temporary directory, and a local source no longer creates one.
  - The first run that installs this fix still runs the old code and exits as before. Later runs use the new exit status.
```

The changelog entry already exists (task 9). Task 12 adds the temporary-file bullet before the "first run" bullet and makes no other change to the entry.

The startup-error bullet is part of 8.3; D5 explains why it is listed.

### `docs/SCRIPT-GUIDE.md` (11.3)

A `### Exit status` subsection at the end of `## update.py`, after the `-h` code block:

````markdown
### Exit status

`update.py` exits with status 0 when the update was applied: the changes were pushed, there was nothing to commit, or you declined the push. It exits with status 1 on any failure or cancellation, including a failed download, a partial extraction, a failed `git pull`, `git commit`, or `git push`, and Ctrl+C. Headless jobs can check the status:

```bash
./cli/update.py --headless || echo "update.py failed"
```

If some files fail to extract, the update is not committed or pushed. Restore the target directories (by default `docs` and `cli`), then look for new untracked files the update added:

```bash
git checkout -- docs cli
git status
```
````

### Other files (11.6)

`README.md`, `AGENTS.md`, and `AGENTS-FOR-END-USE.md` do not change. No other script and no `cli/lib/` module changes.

## Verification (12.1 to 12.4)

The maintainer runs the 12.1 to 12.3 checks in a scratch clone before release. The implementing agent runs only the test suite and does not run `update.py` against, or push to, a real SAM config repository without the maintainer's go-ahead (12.4).

## Design decisions beyond the requirements

| # | Decision | Why |
|---|----------|-----|
| D1 | Non-success git results are members of falsy `Enum`s | 4.1 and 7.1 leave the mechanism to the design. Success stays `True` for the existing tests, and a truth-value check still reads a failure as "not pushed". |
| D2 | The "Continue despite git pull failure?" prompt lives in `main()` | `pull_changes()` reports what git did; `main()` owns the run's exit status. It also keeps the prompt and its log entries in one place for 4.4 and 4.5. |
| D3 | 10.3's zip-removal check is a separate test, with the interrupt raised during extraction | 10.2's row raises `KeyboardInterrupt` inside `download_zip()`, so no zip path ever reaches `main()` and there is nothing for the inner `finally` to remove. Requirement 3.5 covers a cancellation after the download, which the separate test exercises. The row's own test keeps the 10.2 and 10.3 cancellation assertions. |
| D4 | `_redact()` lives in `update.py` | 9.3 forbids `cli/lib/` changes. Moving it to a shared library can be a follow-up if other scripts adopt the baseline. |
| D5 | The CHANGELOG also names the startup-error change | Construction errors now print one line instead of a traceback (8.3). Admins who read tracebacks today should know to look in the log. |
| D6 | `_get_extraction_failure_lines()` is a pure module function | The restore text can be tested without building zips, like `get_validation_error_lines()` in `config.py`. |
| D7 | `click.UsageError` uses `format_message()` | It returns the message without click's own `Error:` prefix, so the line reads `Error: <message>` once. |
| D8 | `download_zip()` owns the cleanup of its own temporary file (5.4), and `main()` is unchanged | `main()` only learns the path on success. Removing the file where it was created covers the failure, invalid-source, and interrupt paths without a new return type. `except BaseException` with a bare `raise` keeps `KeyboardInterrupt` reaching the outer handler (3.3). |

## Observations for follow-up issues

These are outside this spec and are not changed by it.

- **Partial temp file on Ctrl+C during the download.** Moved into scope as requirement 5.4 (A8, D8) after release verification showed the same leak on a failed download.
- **Path-traversal check uses a string prefix.** `dest.startswith(os.path.abspath(target_dir))` accepts a member such as `cli/../cli-other/x.py`, which resolves to a sibling directory whose name starts with `cli`. Requirement 6.7 keeps the check unchanged. A fix like the one in `create_repo.py` for #12 (`os.path.commonpath` or a trailing separator) would close it. Filed as [#22](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/22).
- **Extraction writes relative to the current directory.** Files go to `<cwd>/cli` and `<cwd>/docs`, not to the repository root that the git commands use. The restore command in 6.3 is correct when run from the same directory. Filed as [#23](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/23).
- **Local-source zip is deleted after the update** (PLAN.md S1), and **headless output and `requests.get` timeouts** (PLAN.md S2+S3) remain open as already planned.

## Requirements traceability

| Requirement | Design element | Tests |
|-------------|----------------|-------|
| 1.1, 1.3, 1.4 | `main()` | `TestMainExitStatus` |
| 1.2 | entry point | `test_entry_point_exit_status` |
| 1.5 | branch check before the `try` | `TestUpdateBlocked` |
| 2.1 to 2.4 | `push_result` mapping | pushed, nothing to commit, push declined, `--dryrun` entry-point case |
| 3.1, 3.2 | `confirm_update()` and `final_confirm_update()` returns | first and final confirmation rows |
| 3.3, 3.4 | outer handler, inner re-raise, `final_confirm_update()` re-raise | `KeyboardInterrupt` and `click.Abort` rows, `final_confirm_update()` unit tests |
| 3.5 | inner `finally` unchanged, D3 | `test_cancellation_after_download_removes_temp_zip` |
| 4.1, 4.2 | `PullOutcome`, `pull_changes()` | `test_update_git_outcomes.py`, pull declined row |
| 4.3 to 4.5 | pull handling in `main()`, D2 | three pull-failure rows |
| 5.1, 5.2 | `zip_loc is False` check, inner handlers | download rows |
| 5.3 | `download_zip()` signature and docstring | review |
| 5.4 | `download_zip()` temporary file handling, `_remove_temp_zip()`, D8 | `test_update_download_zip.py`, entry-point test |
| 6.1 to 6.7 | `update_from_zip()`, `_get_extraction_failure_lines()`, D6 | `test_update_from_zip.py`, extraction row |
| 7.1 to 7.4 | `PushOutcome`, `push_changes()`, `_report_git_failure()` | `test_update_git_outcomes.py`, commit and push rows |
| 8.1 to 8.4 | construction inside the outer `try`, handler order, D7 | construction-error rows, unexpected-error row |
| 9.1 to 9.3 | no option, prompt, or library change | existing suite |
| 10.1 to 10.9 | Testing strategy | all |
| 11.1 to 11.6 | Versioning, changelog, and docs, `EPILOG` | review |
| 12.1 to 12.4 | Verification | manual |
| SEC-BASELINE-1, -2 | `_redact()`, `_redacted_traceback()`, call sites, D4 | `test_update_redaction.py` |
