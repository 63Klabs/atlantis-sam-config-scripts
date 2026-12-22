# Implementation Plan

## Overview

Make `cli/update.py` exit 0 when the update was applied and 1 on any failure or cancellation ([issue #19](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/19)). `main()` returns an exit code, the `finally` blocks only clean up, and the entry point is `sys.exit(main())`. A partial extraction and a failed `git pull`, `git commit`, or `git push` become failures, and exception text written to the console or log is redacted. Requirements are in [requirements.md](requirements.md), the design and exact output text are in [design.md](design.md).

**Order of work:** module-level types and helpers with their tests first, then `update_from_zip()`, then the `GitOperationsManager` methods, then `main()` and the entry point, then version, epilog, documentation, and release checks. Each code task is followed by its tests so a failure points at one change.

**Test conventions:**
- Run tests with `source .ve/bin/activate && python -m pytest ...`.
- New test files: `tests/test_update_redaction.py`, `tests/test_update_from_zip.py`, `tests/test_update_git_outcomes.py`, `tests/test_update_exit_status.py`, and (task 12) `tests/test_update_download_zip.py`.
- Tests use no AWS, network, or real git commands. Patch `update.subprocess.run`, `update.Colorize.prompt`, `update.click.confirm`, `update.UpdateManager` or its methods, and `requests.get` as needed. Rely on the autouse `branch_check` fixture in `tests/conftest.py`.
- Check `click.echo` output with `capsys`. Check `ConsoleAndLog` text by patching `update.ConsoleAndLog` and asserting its calls, because its `StreamHandler` is bound to the `sys.stdout` that existed when `ScriptLogger.setup('update')` ran.
- Import the script the same way `tests/test_branch_check_flow.py` does.
- Running tests rewrites log files under `cli/logs/`. Ignore them when reviewing `git diff`.
- Do not run `update.py` against, or push to, a real SAM config repository (requirement 12.4).

## Tasks

- [x] 1. Confirm the starting state
  - Run `git status --short -- cli tests docs CHANGELOG.md`. Report unrelated uncommitted changes and do not overwrite them.
  - Record today's date and the current `VERSION` of `cli/update.py`. The design expects `v0.2.0/2026-12-21`; if sibling work has changed it, apply the PATCH-bump rule in task 7.1 to the actual version.
  - Run the baseline: `source .ve/bin/activate && python -m pytest tests cli/lib -q`. The requirements record 931 passing tests at `a05a0da`; if sibling work has changed the count, record the new baseline.
  - Read `cli/update.py` (`main()`, `UpdateManager`, `GitOperationsManager`, `EPILOG`, imports) and `TestUpdateBlocked` and `TestUpdateGitOperations` in `tests/test_branch_check_flow.py`. Confirm the integration points still match design.md. If sibling work has moved them, adapt the tasks without changing the required behavior.
  - No code is changed in this task.
  - _Requirements: 10.8, 11.1_

- [x] 2. Add outcome types and redaction helpers to `cli/update.py`
  - [x] 2.1 Add imports, constants, and outcome types
    - Add `re` and `from enum import Enum` to the imports. Extend the `typing` import with `List`, `Literal`, and `Union` where they are not already imported. Do not remove existing imports.
    - Add `_UnsuccessfulOutcome(Enum)` with `__bool__` returning `False`, then `PullOutcome` (`DECLINED`, `FAILED`) and `PushOutcome` (`NO_CHANGES`, `DECLINED`, `COMMIT_FAILED`, `PUSH_FAILED`) with the values and docstrings in design.md.
    - Add `COMMIT_FAILED_TEXT = "The files were updated locally but not committed."` and `PUSH_FAILED_TEXT = f"The update was committed locally but not pushed to {REQUIRED_BRANCH}."` after the `REQUIRED_BRANCH` import.
    - _Requirements: 4.1, 7.1, 7.2, 7.3, 11.5_
  - [x] 2.2 Add `_redact()` and `_redacted_traceback()`
    - Add `REDACTED_TEXT = "***"`, `_URL_USERINFO_PATTERN`, `_SENSITIVE_QUERY_PATTERN`, and `_TOKEN_PATTERN` exactly as in design.md.
    - Add `_redact(text)`, which applies the three patterns in that order, and `_redacted_traceback()`, which returns `_redact(traceback.format_exc())`. Give both Google-style docstrings, with the example from design.md on `_redact()`.
    - Text without secrets must come back unchanged, so existing messages stay the same.
    - Do not add any call site yet.
    - _Requirements: SEC-BASELINE-1, SEC-BASELINE-2, 9.1_
  - [x] 2.3 Add `_get_extraction_failure_lines()`
    - Add the pure module function `_get_extraction_failure_lines(failed_count, target_dirs, is_dryrun)` with the line text and docstring in design.md.
    - Return the count line, then the `git checkout -- <dirs>` line (directories joined by spaces, in settings order) and the `git status` line only when `is_dryrun` is `False`.
    - _Requirements: 6.2, 6.3_
  - [x] 2.4 Unit tests for the helpers and outcome types
    - In `tests/test_update_redaction.py` (new file), cover `_redact()` replacing URL user info, `token`, `access_token`, `X-Amz-Signature`, `X-Amz-Credential`, and `X-Amz-Security-Token` values, an `AKIA...` key ID, a `ghp_...` token, a `github_pat_...` token, and a bearer token. Assert the secret value is absent and `***` is present.
    - Assert `_redact()` leaves `s3://63klabs/atlantis/utilities/v2/config_cli.zip?versionId=abc`, a GitHub archive URL, and a `CalledProcessError` message unchanged.
    - Assert `_redacted_traceback()` inside an `except` block returns the traceback with a secret in the exception text redacted.
    - In `tests/test_update_from_zip.py` (new file), add direct tests of `_get_extraction_failure_lines()` for: two target directories with `is_dryrun=False` (three lines, `git checkout -- docs cli`), one target directory (`git checkout -- cli`), and `is_dryrun=True` (count line only).
    - In `tests/test_update_git_outcomes.py` (new file), assert every `PullOutcome` and `PushOutcome` member is falsy and that the members are distinct.
    - Run the three files and the full suite.
    - _Requirements: 4.1, 6.2, 6.3, 7.1, 10.5, 10.6, SEC-BASELINE-1, SEC-BASELINE-2_

- [x] 3. Count per-file failures in `UpdateManager.update_from_zip()`
  - [x] 3.1 Change `update_from_zip()` and annotate `download_zip()`
    - Set `failed_count = 0` before the outer `try`. In the per-file `except Exception`, add 1 after the existing `ConsoleAndLog.error` and traceback log.
    - Leave the `is_allowed_file` skip (`continue` before extraction) and the path-traversal check unchanged. Confirm the traversal `raise ValueError` is inside the per-file `try`, so it is counted, and that skipped files are not.
    - Keep the zip-level `except` with `Error updating from zip: ...` and `return False`.
    - After the `try`, when `failed_count > 0`, write each line from `_get_extraction_failure_lines(failed_count, self.target_dirs, self.dryrun)` with `ConsoleAndLog.error` and return `False`. Otherwise return `True`.
    - Apply `_redact(str(e))` and `_redacted_traceback()` to the `Failed to extract ...` and `Error updating from zip` messages and their tracebacks.
    - Give `update_from_zip()` a Google-style docstring with Args (`zip_location`), Returns, and a note that it raises nothing, as in design.md.
    - Change `download_zip()` to `-> Union[str, bool]` with the docstring in design.md. Apply redaction to both `Error downloading zip file` branches and their tracebacks. Make no other behavior change.
    - Apply redaction to the `UpdateManager.update_source()` and `UpdateManager.get_latest_github_release()` call sites listed in design.md, including the re-raised `Exception` text.
    - _Requirements: 5.3, 6.1 to 6.5, 6.7, 11.5, SEC-BASELINE-1, SEC-BASELINE-2_
  - [x] 3.2 Unit tests for `update_from_zip()` (`tests/test_update_from_zip.py`)
    - Build the manager with `UpdateManager.__new__(UpdateManager)` and set `src_type = 'local'`, `target_dirs`, and `dryrun`, so `__init__` never runs. Call `monkeypatch.chdir(tmp_path)` in each test, build zips with `zipfile.ZipFile(...).writestr(...)`, and patch `update.ConsoleAndLog`.
    - Cover every row of the design's `update_from_zip` table: all extracted; one traversal (count 1, `evil.py` not written); two traversals (count 2); restore text with `['docs', 'cli']`; restore text with `['cli']`; dry run (count line, no `git checkout` line, nothing written); skipped extension (`True`, no count line); not a zip (`False`, `Error updating from zip:` logged).
    - Use member names that match the zip layout `update_from_zip()` expects, as read in task 1.
    - _Requirements: 6.1 to 6.5, 6.7, 10.5_
  - [x] 3.3 Redaction test for `download_zip()` (`tests/test_update_redaction.py`)
    - Patch `requests.get` so the GitHub download raises an `HTTPError` whose text holds `?token=secret`. Patch `update.Log` and capture `click.echo` (or `ConsoleAndLog`, matching the call site).
    - Assert the printed and logged text contains `token=***` and never `secret`, and that `download_zip()` returns `False`.
    - Run the targeted files and the full suite.
    - _Requirements: 5.3, SEC-BASELINE-1, SEC-BASELINE-2_

- [x] 4. Report distinct git outcomes in `GitOperationsManager`
  - [x] 4.1 Change `pull_changes()`
    - Annotate `-> Union[Literal[True], PullOutcome]` and add the docstring in design.md.
    - Change `return False` after the prompt to `return PullOutcome.DECLINED` and `return False` in `except subprocess.CalledProcessError` to `return PullOutcome.FAILED`. Keep `return True`, the prompt, and the `Failed to pull changes: ...` message and log entries, with `_redact(str(e))` and `_redacted_traceback()`.
    - Do not add the "Continue despite git pull failure?" prompt here; it goes in `main()` (design D2).
    - _Requirements: 4.1, 4.2, 11.5, SEC-BASELINE-1, SEC-BASELINE-2_
  - [x] 4.2 Change `push_changes()` and add `_report_git_failure()`
    - Add the static method `_report_git_failure(summary, consequence, error)` from design.md: two `click.echo(Colorize.error(...))` lines, two `Log.error` lines, and the redacted traceback in the log.
    - Split the single `try` into three as in design.md: `git status` failure returns `PushOutcome.COMMIT_FAILED`; empty status returns `PushOutcome.NO_CHANGES` after `No changes to commit`; `NO` at the prompt returns `PushOutcome.DECLINED` after `Push cancelled by user`; `git add` or `git commit` failure returns `PushOutcome.COMMIT_FAILED`; `git push` failure returns `PushOutcome.PUSH_FAILED`; success prints the existing success line and returns `True`.
    - Use `"Failed to commit changes"` with `COMMIT_FAILED_TEXT` and `"Failed to push changes"` with `PUSH_FAILED_TEXT`.
    - Keep every `subprocess.run` argument exactly as today, including `cwd=Git.get_repo_root()` and `['git', 'push', 'origin', REQUIRED_BRANCH]`. Keep the status listing, the YES/NO prompt, and the commit message prompt unchanged.
    - Annotate `-> Union[Literal[True], PushOutcome]` and add the docstring in design.md.
    - _Requirements: 7.1 to 7.3, 9.1, 10.8, 11.5, SEC-BASELINE-1, SEC-BASELINE-2_
  - [x] 4.3 Change `final_confirm_update()`
    - Add `except (KeyboardInterrupt, click.Abort): raise` ahead of the existing `except Exception`.
    - Apply redaction to the `Error during confirmation prompt` message and traceback.
    - Add Returns and Raises to the docstring.
    - _Requirements: 3.4, SEC-BASELINE-1, SEC-BASELINE-2_
  - [x] 4.4 Unit tests for the git outcomes (`tests/test_update_git_outcomes.py`)
    - Patch `update.subprocess.run`, `update.Colorize.prompt`, and `update.ConsoleAndLog`.
    - `pull_changes()`: headless success returns `True`; interactive `NO` returns `PullOutcome.DECLINED` with no `subprocess.run` call; a failing `git pull` returns `PullOutcome.FAILED` and reports `Failed to pull changes:`.
    - `push_changes()`: success returns `True`; empty status returns `PushOutcome.NO_CHANGES`; interactive `NO` returns `PushOutcome.DECLINED`; failing `git status`, `git add`, and `git commit` each return `PushOutcome.COMMIT_FAILED`, print `The files were updated locally but not committed.`, and make no later git call; failing `git push` returns `PushOutcome.PUSH_FAILED` and prints `The update was committed locally but not pushed to main.`
    - Assert `_report_git_failure()` logs a traceback through `Log.error` and does not print one to the console.
    - `final_confirm_update()`: re-raises `click.Abort` and `KeyboardInterrupt` from `Colorize.prompt`, and `Error during confirmation prompt` is not reported.
    - Run the new file and `tests/test_branch_check_flow.py`. `TestUpdateGitOperations` must pass without changes to its assertions.
    - _Requirements: 3.4, 4.1, 4.2, 7.1 to 7.3, 10.6, 10.8_

- [x] 5. Rewrite `main()` and the entry point
  - [x] 5.1 Rewrite `main()`
    - Change the signature to `def main() -> int` and add the docstring in design.md.
    - Keep `parse_args()` and `Git.exit_if_not_on_required_branch(headless=args.headless)` before the outer `try`. Move the `GitOperationsManager` and `UpdateManager` construction to the start of the outer `try`, before `Log.info` of `sys.argv` and the header.
    - Log `sys.argv` with `Log.info(_redact(f"{sys.argv}"))`.
    - Return 1 when `confirm_update()` returns `False`, after the existing `Update cancelled by user.` message.
    - After `pull_changes()`, compare with `is`. On `PullOutcome.FAILED`: return 1 in headless mode; otherwise ask `click.confirm("Continue despite git pull failure?", default=False)`, log the choice, and return 1 on no. `PullOutcome.DECLINED` and `True` continue with no added output.
    - In the inner `try`: when `download_zip()` returns `False`, print and log `Update failed!` and return 1; return 1 when `final_confirm_update()` returns `False`; store the `update_from_zip()` result. Add `except (KeyboardInterrupt, click.Abort): raise` ahead of the existing handlers. Change `sys.exit(1)` in the `TokenRetrievalError` and `Exception` handlers to `return 1`, keep their messages, and redact them. Leave the `finally` that removes the temporary zip unchanged.
    - After the inner `try`: when extraction returned `False`, print and log `Update failed!` and return 1. Otherwise print the existing `Update completed successfully!` line, then map `push_changes()`: `True` returns 0; `PushOutcome.NO_CHANGES` and `PushOutcome.DECLINED` print `No changes pushed to repository.` and return 0; `COMMIT_FAILED` and `PUSH_FAILED` return 1 without that line.
    - Add the outer handlers in the order of requirement 8.2 with the messages in design.md: `(KeyboardInterrupt, click.Abort)`, `TokenRetrievalError`, `click.UsageError` (use `format_message()`), and `Exception`. Every message and traceback goes through `_redact()` or `_redacted_traceback()`, and tracebacks go to `Log.error` only.
    - The outer `finally` only calls `print()`. No `return` and no `sys.exit` remain in any `finally` or in `main()`.
    - Keep every existing prompt, message, and their order, except as listed above.
    - _Requirements: 1.1, 1.3 to 1.5, 2.1 to 2.4, 3.1 to 3.5, 4.3 to 4.5, 5.1, 5.2, 6.6, 7.4, 8.1 to 8.4, 9.1, 9.2, 11.5, SEC-BASELINE-1, SEC-BASELINE-2_
  - [x] 5.2 Change the entry point
    - Replace the call to `main()` under `if __name__ == '__main__':` with `sys.exit(main())`. Use `sys.exit`, not the `exit` builtin.
    - _Requirements: 1.2_
  - [x] 5.3 Flow tests for `main()` (`tests/test_update_exit_status.py`, new file)
    - Add the helpers from design.md: `_run_main(argv, update_manager=None)`, `_prompt_answers(mapping)` (fails the test on an unexpected prompt), and `_git_run(status_stdout='', fail_on=None)`.
    - `GitOperationsManager` methods run for real against the patched `subprocess.run`. `UpdateManager` is always a mock, with `download_zip.return_value` set to a file under `tmp_path` and `update_from_zip.return_value = True` unless a row says otherwise.
    - In `TestMainExitStatus`, add one test per row of the design's table, with its setup and assertions: pushed; nothing to commit; push declined; pull declined; pull fails headless; pull fails interactive no; pull fails interactive yes; download returns `False`; download raises; extraction fails; commit fails; push fails; first confirmation not `UPDATE`; final confirmation `CANCEL`; `KeyboardInterrupt` during download; `click.Abort` at the final prompt; the parametrized construction errors (`TokenRetrievalError`, `click.UsageError`, `RuntimeError`, `botocore.exceptions.ProfileNotFound`); unexpected exception later.
    - Cancellation tests assert `Operation cancelled by user` is in the output and `Unexpected error` and `Update failed!` are not. Construction-error and unexpected-error tests assert no output line starts with `Traceback`.
    - Add `test_cancellation_after_download_removes_temp_zip`: `download_zip` returns a real file in `tmp_path`, `update_from_zip.side_effect = KeyboardInterrupt`. Assert return 1, the file is gone, and `Temporary zip file removed:` is printed (design D3).
    - Add a test that `main()` logs `sys.argv` through `_redact()`: pass an argument holding a `ghp_...` token, patch `update.Log`, and assert the logged argument list has `***` and not the token. Put it in `tests/test_update_redaction.py`.
    - _Requirements: 1.1, 1.3, 1.4, 2.1 to 2.3, 3.1 to 3.5, 4.2 to 4.5, 5.1, 5.2, 6.6, 7.2 to 7.4, 8.1 to 8.4, 10.1 to 10.4, SEC-BASELINE-2_
  - [x] 5.4 Entry-point test (`tests/test_update_exit_status.py`)
    - Add `test_entry_point_exit_status`, parametrized over a failed download (code 1) and an applied update (code 0). Run `runpy.run_path('cli/update.py', run_name='__main__')` inside `pytest.raises(SystemExit)` and assert the code.
    - Patch what the fresh namespace imports, as listed in design.md: `lib.atlantis.DefaultsLoader` (settings with a GitHub source, `commit:latest`, and `target_dirs: ['cli']`), `lib.aws_session.AWSSessionManager`, `requests.get` (`requests.ConnectionError` for the failure; a zip with `repo-main/cli/x.py` and a no-op `raise_for_status` for the success), `subprocess.run` with `_git_run(status_stdout='')`, and `sys.argv = ['update.py', '--headless', '--dryrun']`.
    - Resolve `cli/update.py` from the test file's location, not the current directory. Confirm no file under `cli/` is written by the success case.
    - Run the new file and the full suite. `TestUpdateBlocked` and `test_interactive_main_on_main_does_not_offer_to_switch_branch` must pass without changes to their assertions.
    - _Requirements: 1.2, 2.4, 10.7, 10.8_

- [x] 6. Checkpoint behavior
  - Run `source .ve/bin/activate && python -m pytest tests cli/lib -q`. All tests pass, including the baseline from task 1 and the new tests.
  - Review `git diff --stat` and the code diff. Code changes are limited to `cli/update.py` and the new test files at this point. No file under `cli/lib/` and no other script changed.
  - Search `cli/update.py` for `sys.exit(` and `return` inside `finally`. The only `sys.exit` is the entry point. No `str(e)`, `{e}`, or `traceback.format_exc()` remains outside `_redact()` and `_redacted_traceback()`.
  - Confirm no argument, option, flag, or prompt text changed, and headless output still goes to standard output.
  - Ensure all tests pass, ask the user if questions arise.
  - _Requirements: 1.3, 1.4, 9.1 to 9.3, 10.8, SEC-BASELINE-1, SEC-BASELINE-2_

- [x] 7. Update `VERSION` and the `-h` epilog
  - [x] 7.1 Bump `VERSION`
    - Set `cli/update.py` `VERSION` to `v0.2.1/<today>`. If task 1 found a different current version, apply a PATCH bump to it. If its embedded date already matches today, leave the marker unchanged.
    - Record the final version for the changelog.
    - _Requirements: 11.1_
  - [x] 7.2 Add the `Exit Status` block to `EPILOG`
    - Add the block from design.md before the final `Run this script from the 'main' branch ...` line, with the surrounding indentation.
    - Run `./cli/update.py -h` and confirm the block appears and help exits successfully.
    - _Requirements: 11.4_

- [x] 8. Update `docs/SCRIPT-GUIDE.md`
  - Add the `### Exit status` subsection from design.md at the end of `## update.py`, after the `-h` code block.
  - If the guide reproduces the `update.py -h` output, add the new `Exit Status` block there so it matches task 7.2.
  - Keep implementation detail out of the guide. Use ATX headings and language-tagged code blocks.
  - _Requirements: 11.3_

- [x] 9. Update `CHANGELOG.md`
  - Add the entry from design.md as a new item at the end of the `### Fixed` list under `## v0.0.23 (unreleased)`, using the final version from task 7.1. Do not edit existing changelog text.
  - Confirm the entry links this spec, addresses #19, and states each point in requirement 11.2, plus the startup-error bullet (design D5).
  - Follow `.kiro/steering/changelog-convention.md` and the neighboring entry format.
  - _Requirements: 11.2_

- [x] 10. Final checkpoint
  - Run `source .ve/bin/activate && python -m pytest tests cli/lib -q`. All tests pass.
  - Run `./cli/update.py -h` and confirm the `Exit Status` block appears without errors.
  - Confirm the changed files are `cli/update.py`, `docs/SCRIPT-GUIDE.md`, `CHANGELOG.md`, files under `tests/`, and the spec files. `README.md`, `AGENTS.md`, `AGENTS-FOR-END-USE.md`, other scripts, and `cli/lib/` are unchanged.
  - Confirm the `VERSION` marker, the changelog version, the epilog, and the guide agree on the exit-status rule.
  - Confirm the docstrings of `main()`, `download_zip()`, `update_from_zip()`, `pull_changes()`, and `push_changes()` match the implementation (parameter names, return values, raised exceptions).
  - Confirm `update.py` was not run against, and nothing was pushed to, a real SAM config repository.
  - Ensure all tests pass, ask the user if questions arise.
  - _Requirements: 9.1 to 9.3, 10.8, 11.1 to 11.6, 12.4_

- [x] 11. Release verification (maintainer task)
  - **The agent does not run `update.py` against, or push to, a real SAM config repository without the maintainer's go-ahead. Use a scratch clone on `main`.**
  - **Failed download (requirement 12.1):** point `defaults/settings.json` `updates.source` at a source that cannot be downloaded, run `./cli/update.py --headless`, and confirm `echo $?` prints `1`.
  - **Cancellation (requirement 12.2):** run `./cli/update.py --dryrun`, type something other than `UPDATE` at the first prompt, and confirm the exit status is 1. Run it again, press Ctrl+C at a prompt, and confirm `Operation cancelled by user` and exit status 1.
  - **Applied dry run (requirement 12.3):** run `./cli/update.py --dryrun --headless` with a valid source and confirm the exit status is 0.
  - Record the commands and outcomes. Clean up the scratch clone. After the release ships, close issue #19 with a reference to this spec only with the maintainer's go-ahead.
  - _Requirements: 12.1 to 12.4_

- [x] 12. Remove the temporary zip when `download_zip()` does not return it
  - Added after task 11 found an empty `/tmp/tmp*.zip` left by a failed download (requirement 5.4, A8, design D8).
  - [x] 12.1 Change `download_zip()` and add `_remove_temp_zip()`
    - Add the module function `_remove_temp_zip(path)` next to `_redacted_traceback()`, with the docstring and log text in design.md ("Temporary file handling"). A missing file gets no warning. An `OSError` is logged with `Log.warning` and not raised. Nothing is printed to the console.
    - Restructure `download_zip()` as in design.md: keep the `Downloading zip file from ...` lines first; handle `local` and an invalid source type before any temporary file exists; open the temporary file only for `github` and `s3`; on a handled download failure, remove the file and return `False`; on `BaseException`, remove the file and re-raise.
    - Keep every existing message, the redaction, and the success return values unchanged. Replace the docstring with the one in design.md.
    - Do not change `main()`.
    - `VERSION` stays `v0.2.1/2026-12-22` if the date still matches. Otherwise apply the PATCH rule (requirement 11.1).
    - _Requirements: 5.3, 5.4, 9.1, 11.1, 11.5, SEC-BASELINE-1, SEC-BASELINE-2_
  - [x] 12.2 Unit tests for `download_zip()` (`tests/test_update_download_zip.py`, new file)
    - Cover every row of the design's `test_update_download_zip.py` table. Point `tempfile.tempdir` at a fresh directory under `tmp_path` and assert it is empty (or holds only the returned file) after each call.
    - In `tests/test_update_exit_status.py`, set `tempfile.tempdir` to `tmp_path` in `test_entry_point_exit_status` and assert no `*.zip` remains for both cases. In `tests/test_update_redaction.py`, add the same assertion to the `download_zip()` redaction test.
    - Run the targeted files and the full suite.
    - _Requirements: 5.4, 10.1, 10.7, 10.9_
  - [x] 12.3 Update `CHANGELOG.md`
    - In the existing `Script: update.py v0.2.1` entry, add the temporary-file bullet from design.md before the "first run" bullet. Change nothing else.
    - _Requirements: 11.2_
  - [x] 12.4 Checkpoint
    - Count `/tmp/tmp*.zip` files, run `source .ve/bin/activate && python -m pytest tests cli/lib -q`, and confirm the count did not grow and all tests pass.
    - Confirm the changed files are still limited to those in requirement 11.6, and that no `sys.exit`, unredacted exception text, or `finally`-block `return` was added.
    - With the maintainer's go-ahead (given on 2026-12-22), repeat the 12.1 check in a scratch clone isolated as in task 11 (local bare origin only, `--profile release`). Confirm exit status 1 and that no new `/tmp/tmp*.zip` remains. Remove the scratch clone and confirm the dev repository's `git status --short` is unchanged.
    - _Requirements: 5.4, 10.8, 11.6, 12.1, 12.4_
