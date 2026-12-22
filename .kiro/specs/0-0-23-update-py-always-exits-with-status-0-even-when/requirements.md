# Requirements: update.py Exits with the Correct Status

## Introduction

`cli/update.py` exits with status 0 after a failed download, a failed extraction, an unexpected error, a user cancellation, and Ctrl+C. `main()` ends its outer `try` with `finally: return success`, which discards the `SystemExit` raised by the `sys.exit(1)` calls in the `except` handlers and also discards `KeyboardInterrupt`. The entry point calls `main()` without passing its result to `sys.exit`. Headless callers (agents and CI jobs) cannot tell a failed update from a good one. [Issue #19](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/19) asks for a defined, documented exit status. The decisions behind these requirements are locked in [PLAN.md](PLAN.md).

The fix follows `deploy.py`: `main()` returns an exit code, the `finally` blocks only clean up, and the entry point is `sys.exit(main())`. An update that was applied exits 0, whether it was pushed, had nothing to commit, or the user declined the push. Every failure and every cancellation exits 1. That includes a partial extraction and a failed `git pull`, `git commit`, or `git push`.

## Terminology

- **Outer `try`** - the `try` block in `update.py` `main()` that follows the branch check.
- **Inner `try`** - the `try` block inside the outer `try` that wraps the download, the final confirmation, and the extraction, and whose `finally` removes the temporary zip.
- **Cancellation** - any of: the user does not type `UPDATE` at the first confirmation; the user types `CANCEL` at the final confirmation; a `KeyboardInterrupt` (Ctrl+C) or a `click.Abort` (Ctrl+C or end of input at a `click` prompt) is raised inside the outer `try`.
- **Target directories** - the `target_dirs` list that `UpdateManager` reads from `defaults/settings.json` (`self.target_dirs`, default `['docs', 'cli']`).
- **Per-file failure** - an exception caught by the per-file `try`/`except` in `UpdateManager.update_from_zip`, including the `ValueError` raised by the path-traversal check.
- **Headless mode** - a run with `--headless`. All other runs are interactive.

---

## Requirements

### 1. Exit mechanism

1.1 `update.py` `main()` SHALL have the signature `def main() -> int` and SHALL return `0` or `1` on every path, except when `Git.exit_if_not_on_required_branch` exits (PLAN.md Decision 1)

1.2 The entry point SHALL be `if __name__ == '__main__': sys.exit(main())`. It SHALL use `sys.exit`, not the `exit` builtin

1.3 `main()` SHALL NOT contain a `return` statement inside a `finally` block. The outer `finally` SHALL only print the trailing blank line. The inner `finally` SHALL only remove the temporary zip and report its removal, as today

1.4 `main()` SHALL NOT call `sys.exit` itself. The `sys.exit(1)` calls in the existing `except` handlers SHALL become `return 1`. A `SystemExit` raised by code that `main()` calls SHALL propagate with its status unchanged

1.5 `main()` SHALL CONTINUE TO call `Git.exit_if_not_on_required_branch(headless=args.headless)` immediately after `parse_args()`, before the outer `try`, and before `GitOperationsManager` and `UpdateManager` are constructed. A blocked run SHALL CONTINUE TO exit with status 1 and the same output

### 2. Applied update

2.1 WHEN the update is applied and `push_changes` commits and pushes THEN `main()` SHALL return 0 with the existing messages (`Update completed successfully!`, `Changes successfully pushed to repository`)

2.2 WHEN the update is applied and `git status --porcelain` reports no changes THEN `main()` SHALL return 0 with the existing `No changes to commit` and `No changes pushed to repository.` messages

2.3 WHEN the update is applied and the user answers `NO` to `Would you like to commit and push these changes? (YES/NO)` THEN `main()` SHALL return 0 with the existing `Push cancelled by user` and `No changes pushed to repository.` messages

2.4 WHEN `--dryrun` is set THEN the same rules SHALL apply. A dry run with no failure SHALL return 0

### 3. Cancellation

3.1 WHEN `confirm_update` returns `False` THEN `main()` SHALL print the existing `Update cancelled by user.` message and return 1, without pulling, downloading, or extracting (PLAN.md Decision 3)

3.2 WHEN `final_confirm_update` returns `False` THEN `main()` SHALL return 1 without calling `update_from_zip` or `push_changes`. The existing `Update cancelled.` message SHALL stay

3.3 IF a `KeyboardInterrupt` or `click.Abort` is raised anywhere inside the outer `try` (including during `UpdateManager` construction, any prompt, the pull, the download, the extraction, and the push) THEN `main()` SHALL write `Operation cancelled by user` to standard output with `click.echo(Colorize.error(...))`, SHALL write `Operation cancelled by user` to the log with `Log.info`, and SHALL return 1

3.4 The cancellation in 3.3 SHALL NOT be reported as `Unexpected error`, `Error initializing update manager`, `Error during confirmation prompt`, or `Update failed!`. No `except` handler on the path, including the one in `final_confirm_update` and the inner `try`'s handlers, SHALL turn a `KeyboardInterrupt` or `click.Abort` into another message or return value

3.5 WHEN a cancellation happens after the temporary zip was downloaded THEN the inner `finally` SHALL still remove it

### 4. Git pull

4.1 `pull_changes` SHALL report three distinct results: pulled (`True`), declined by the user, and `git pull` failed. The mechanism SHALL be decided in the design. A successful pull SHALL CONTINUE TO return `True` (PLAN.md Decision 5)

4.2 WHEN the user answers `NO` to `Would you like to pull latest changes from this repository before updating? (YES/NO)` THEN the run SHALL continue with no added output

4.3 IF `git pull` fails in headless mode THEN the script SHALL print the existing `Failed to pull changes: ...` error and `main()` SHALL return 1 before `download_zip` is called. Headless mode SHALL NOT prompt

4.4 IF `git pull` fails in interactive mode THEN the script SHALL print the existing `Failed to pull changes: ...` error and SHALL ask `Continue despite git pull failure?` with `click.confirm` and `default=False`, the same text and default as `Git.prompt_git_pull` in `cli/lib/gitops.py` (PLAN.md Decision 8)

4.5 WHEN the user answers no at the prompt in 4.4 THEN `main()` SHALL log the choice and return 1 before `download_zip` is called. WHEN the user answers yes THEN the run SHALL continue, and its exit status SHALL follow the rest of the run

### 5. Download

5.1 WHEN `download_zip` returns `False` THEN `main()` SHALL print `Update failed!` after the existing download error, SHALL log it with `Log.error`, and SHALL return 1 without calling `final_confirm_update`, `update_from_zip`, or `push_changes` (PLAN.md R1)

5.2 IF `download_zip` raises (for example `click.UsageError` for an invalid local path or an invalid source and version) THEN `main()` SHALL return 1. The inner `try`'s existing message and log entries SHALL stay

5.3 The return annotation of `download_zip` SHALL state that it returns a path string or `False` (for example `Union[str, bool]`), and its docstring SHALL say when each is returned (PLAN.md R2)

5.4 `download_zip` SHALL leave no temporary file behind unless it returns that file's path (A8):
- It SHALL create a temporary file only for a GitHub or S3 source.
- IF a GitHub or S3 download fails THEN `download_zip` SHALL remove the temporary file before it returns `False`.
- IF a GitHub or S3 download is interrupted (including `KeyboardInterrupt`) THEN `download_zip` SHALL remove the temporary file and re-raise the original exception.
- A local source and an invalid source or version SHALL create no temporary file.
- A failure to remove the temporary file SHALL be logged with `Log.warning` and SHALL NOT replace the original result or exception.
- Removing the file SHALL add no console output. The removal SHALL be logged with `Log.info`.

### 6. Extraction

6.1 `update_from_zip` SHALL count per-file failures. It SHALL CONTINUE TO log each failure and go on with the remaining files, as today (PLAN.md Decision 4)

6.2 IF the count is above zero THEN `update_from_zip` SHALL print an error with `ConsoleAndLog.error` that gives the count of files that failed to extract, and SHALL return `False`

6.3 IF the count is above zero and `--dryrun` is not set THEN the error SHALL also tell the admin how to restore the working tree: run `git checkout -- <target directories>`, with the target directories separated by spaces, then run `git status` to find new untracked files

6.4 IF the zip cannot be opened or read THEN `update_from_zip` SHALL CONTINUE TO print `Error updating from zip: ...` and return `False`

6.5 Files skipped by `is_allowed_file` SHALL NOT count as failures

6.6 WHEN `update_from_zip` returns `False` THEN `main()` SHALL print the existing `Update failed!` message, SHALL NOT call `push_changes`, and SHALL return 1

6.7 The path-traversal check SHALL stay unchanged. A zip member that fails it SHALL count as a per-file failure, so the run exits 1

### 7. Commit and push

7.1 `push_changes` SHALL report distinct results for: pushed (`True`); no changes to commit; push declined by the user; a failure of `git status`, `git add`, or `git commit`; and a failure of `git push`. The mechanism SHALL be decided in the design. A successful push SHALL CONTINUE TO return `True` (PLAN.md Decision 5)

7.2 IF `git status`, `git add`, or `git commit` fails THEN the script SHALL print an error that says the files were updated locally but not committed, SHALL log the git error and traceback, and `main()` SHALL return 1

7.3 IF `git push` fails THEN the script SHALL print an error that says the update was committed locally but not pushed to `main` (from `REQUIRED_BRANCH`), SHALL log the git error and traceback, and `main()` SHALL return 1

7.4 WHEN 7.2 or 7.3 applies THEN `main()` SHALL NOT print `No changes pushed to repository.`

### 8. Construction errors and unexpected errors

8.1 `GitOperationsManager` and `UpdateManager` SHALL be constructed inside the outer `try`, after the branch check and before the `Log.info` of `sys.argv` and the header, so the console order of an AWS login prompt and the header stays as it is today (PLAN.md Decision 6)

8.2 The outer `try` SHALL handle, in this order:
- `KeyboardInterrupt` and `click.Abort`, as in 3.3
- `TokenRetrievalError` (from `lib.aws_session`): print `AWS authentication error: <message>` with `Colorize.error`, log the message and traceback, return 1
- `click.UsageError`: print one line `Error: <message>` with `Colorize.error`, log the message and traceback, return 1
- `Exception`: print `Unexpected error: <message>` with `Colorize.error`, log the message and traceback, return 1

8.3 No error in 8.2 SHALL print a Python traceback to the console. Tracebacks SHALL go to the log only

8.4 An unknown `--profile` (`botocore.exceptions.ProfileNotFound`), invalid update settings, and a failed GitHub release lookup during `UpdateManager` construction SHALL each return 1 through 8.2

### 9. Unchanged behavior

9.1 Arguments, options, prompts, prompt order, headless defaults, messages, and log entries SHALL stay as they are, except as stated in sections 1 to 8 and 11

9.2 Headless output SHALL CONTINUE TO go to standard output as it does today. Moving it to standard error is out of scope (PLAN.md Decision 7)

9.3 No other script and no module in `cli/lib/` SHALL change

---

## Testing Requirements

10.1 Tests SHALL run under the existing pytest setup (`cli/requirements-test.txt`) and SHALL NOT use AWS, the network, or real git commands. They SHALL patch `UpdateManager` or its methods, `subprocess.run`, `Colorize.prompt`, and `click.confirm` as needed. They SHALL rely on the autouse `branch_check` fixture in `tests/conftest.py`

10.2 A new file `tests/test_update_exit_status.py` SHALL contain one flow test of `update.main()` for each outcome below. Each test SHALL assert the return value and, where stated, which steps did not run:

| Outcome | Return | Assert not called |
|---------|--------|-------------------|
| Update applied and pushed | 0 | |
| Update applied, nothing to commit | 0 | |
| Update applied, push declined (interactive) | 0 | |
| Pull declined (interactive), rest succeeds | 0 | |
| `git pull` fails, headless | 1 | `download_zip` |
| `git pull` fails, interactive, user answers no | 1 | `download_zip` |
| `git pull` fails, interactive, user answers yes, rest succeeds | 0 | |
| `download_zip` returns `False` | 1 | `final_confirm_update`, `update_from_zip`, `push_changes` |
| `download_zip` raises | 1 | `update_from_zip`, `push_changes` |
| `update_from_zip` returns `False` | 1 | `push_changes` |
| `git add` or `git commit` fails | 1 | |
| `git push` fails | 1 | |
| First confirmation not `UPDATE` | 1 | `pull_changes`, `download_zip` |
| Final confirmation `CANCEL` | 1 | `update_from_zip`, `push_changes` |
| `KeyboardInterrupt` during the download | 1 | `push_changes` |
| `click.Abort` at the final confirmation prompt | 1 | `update_from_zip` |
| `UpdateManager` construction raises `TokenRetrievalError`, `click.UsageError`, or another exception | 1 | |
| Unexpected exception later in the run | 1 | |

10.3 The cancellation tests SHALL assert that `Operation cancelled by user` is in the output and that `Unexpected error` and `Update failed!` are not. The `KeyboardInterrupt` test SHALL assert that the temporary zip was removed

10.4 The construction-error tests SHALL assert that no line of the output starts with `Traceback`

10.5 Unit tests for `update_from_zip` SHALL build zips in `tmp_path` and cover: all members extracted returns `True`; one member that fails the path-traversal check returns `False` and reports a count of 1; two failing members report a count of 2; the restore text names the configured target directories when `--dryrun` is not set and is absent with `--dryrun`; a file skipped by extension is not counted; a file that is not a zip returns `False`

10.6 Unit tests for `pull_changes` and `push_changes` SHALL cover each result in 4.1 and 7.1, and SHALL assert the messages in 7.2 and 7.3

10.7 One test SHALL run `cli/update.py` as `__main__` with `runpy`, with the same patches, and SHALL assert that it raises `SystemExit` with code 1 for a failed download and code 0 for an applied update

10.8 All existing tests SHALL continue to pass (931 tests at `a05a0da`), including `TestUpdateBlocked` and `TestUpdateGitOperations` in `tests/test_branch_check_flow.py`, without changes to their assertions

10.9 Unit tests for `download_zip` SHALL point the temporary directory at `tmp_path` and cover the cases in 5.4: a failed GitHub download and a failed S3 download return `False` and leave no temporary file; a `KeyboardInterrupt` from the GitHub request re-raises and leaves no temporary file; a successful GitHub download returns the path of an existing file; a local source returns the configured path and creates no temporary file; an invalid local path raises `click.UsageError` and creates no temporary file; a removal error is logged with `Log.warning` and the result is still `False`. Every test that runs the real `download_zip` (including 10.7) SHALL keep its temporary files under `tmp_path`, so the suite leaves nothing in the system temporary directory

---

## Version and Documentation Requirements

11.1 On the implementation date, `cli/update.py` `VERSION` SHALL change from `v0.2.0/2026-12-21` to `v0.2.1/<date>` (PLAN.md Decision 2). IF the embedded date already matches the implementation date THEN the marker SHALL stay unchanged

11.2 `CHANGELOG.md` SHALL gain a `Fixed` entry under `## v0.0.23 (unreleased)` for `Script: update.py v0.2.1` that links this spec and addresses [#19](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/19). It SHALL state: `update.py` exits 0 when the update was applied (pushed, nothing to commit, or push declined) and 1 on any failure or cancellation; a partial extraction, a failed download, and a failed `git pull`, `git commit`, or `git push` now exit 1; cancellation, including Ctrl+C, now exits 1; headless CI jobs that run `update.py` will now fail where they passed before; a failed or interrupted download no longer leaves an empty zip file in the system temporary directory, and a local source no longer creates one (5.4); and the first run that installs this fix still runs the old code and exits as before. Existing changelog text SHALL NOT be edited

11.3 The `update.py` section of `docs/SCRIPT-GUIDE.md` SHALL gain a short "Exit status" paragraph with the rule in 11.2 and the restore steps for a failed or partial extraction

11.4 The `-h` epilog of `update.py` SHALL gain lines stating the exit statuses from 11.2

11.5 `main()`, `download_zip`, `update_from_zip`, `pull_changes`, and `push_changes` SHALL carry Google-style docstrings with Args, Returns, and Raises per `.kiro/steering/documentation-standards-python.md`, and new code SHALL follow `naming-conventions-python` and `naming-conventions-common`

11.6 The changed files SHALL be `cli/update.py`, `docs/SCRIPT-GUIDE.md`, `CHANGELOG.md`, and files under `tests/`. `README.md`, `AGENTS.md`, and `AGENTS-FOR-END-USE.md` SHALL NOT change

---

## Verification Requirements

12.1 Before release, the maintainer SHALL, in a scratch clone of a SAM config repository on `main`, point `defaults/settings.json` `updates.source` at a source that cannot be downloaded, run `./cli/update.py --headless`, and confirm `echo $?` prints `1`

12.2 Before release, the maintainer SHALL run `./cli/update.py --dryrun` interactively, type something other than `UPDATE` at the first prompt, and confirm the exit status is 1. The maintainer SHALL then run it again, press Ctrl+C at a prompt, and confirm `Operation cancelled by user` and exit status 1

12.3 Before release, the maintainer SHALL run `./cli/update.py --dryrun --headless` with a valid source and confirm the exit status is 0

12.4 The implementing agent SHALL NOT run `update.py` against, or push to, a real SAM config repository for these checks without the maintainer's go-ahead

---

## Additions beyond PLAN.md

These were decided while writing the requirements. They can be vetoed before design starts.

| # | Addition | Why |
|---|----------|-----|
| A1 | No handler on the path may turn `KeyboardInterrupt` or `click.Abort` into another message (3.4) | `final_confirm_update` catches `Exception`, and `click.Abort` is a `RuntimeError`. Without this, Ctrl+C at the final prompt prints `Error during confirmation prompt` and PLAN.md's "Operation cancelled by user at any point" does not hold. |
| A2 | `TokenRetrievalError` is handled in the outer `try` (8.2) | PLAN.md N1 expects the "AWS authentication error" message for login errors. Login happens during construction, which moves into the outer `try` and not into the inner one where that handler sits today. |
| A3 | The restore command names the configured target directories (6.3) | `target_dirs` is configurable in `defaults/settings.json`. A fixed `git checkout -- cli docs` is wrong when only one directory is updated. |
| A4 | No restore text with `--dryrun` (6.3) | A dry run writes no files, so there is nothing to restore. |
| A5 | `Update failed!` follows a failed download (5.1) | Every failure of the update itself ends with the same line, which makes the console output and the tests consistent. |
| A6 | A failed `git status` is grouped with `git add` and `git commit` (7.2) | PLAN.md lists `add`, `commit`, and `push`. `git status` runs first in `push_changes` and can fail the same way, and its effect is the same: nothing was committed. |
| A7 | `click.UsageError` prints `Error: <message>` (8.2) | PLAN.md asks for "one error line". `Error:` matches the format `click` uses for usage errors. |
| A8 | `download_zip` removes its temporary file on failure or interruption, and creates none for a local source (5.4) | Added after release verification (task 11) on 2026-12-22. A failed download left a 0-byte `/tmp/tmp*.zip`, because `main()` never receives the path of a failed download. Reading the code showed that the local, invalid-source, and Ctrl+C paths leak the same file. |

---

## Out of Scope

- Deleting a local-source zip after the update, including with `--dryrun` (PLAN.md S1, its own issue)
- `update.py` headless hardening: errors to standard error as `Error:` lines with quiet standard output, and timeouts on the `requests.get` calls (PLAN.md S2+S3, one combined issue)
- Logging in to AWS before the first confirmation for GitHub sources (PLAN.md N2)
- The exit status of `deploy.py` after an interactive push failure
- Rewording the inner `try`'s existing `Error initializing update manager` message, which after this change covers only download errors
- Undoing a failed or partial update automatically

## Security baseline (cross-cutting)

- SEC-BASELINE-1 [SECURITY: safe-error-messages] WHEN `update.py` writes an exception-derived message to standard output, THE script SHALL redact credentials, authentication tokens, and credential-bearing URL components before emitting the message.
- SEC-BASELINE-2 [SECURITY: log-redaction] WHILE `update.py` writes command-line arguments, exception messages, or tracebacks to the log, THE script SHALL redact credentials, authentication tokens, and credential-bearing URL components.

<!-- spec-it-safe:reviewed v1
Requirements already hardened by Specification Hardening Engine, as hashes of their text.
A re-run hardens only requirements whose hash is missing here.
7151c64a6d2b 72feef867ffb 91d6e9ccabc4 2f7c76e3b440 b9fc75c03d7f 6a19104292de 8de56615f4a6 47397ad22d3d
d7c8e93c5540 2029ff5fbac4 ee5e9c44ee4c dbafeaf8904a ec5f0868d1cd 4f0b799de961 65a683e7eaab 8ee0453b9585
a8633d8d89f0 98daca0b5789 1cf7feae70f7 f777d408746c da9687e53658 a53cd96726a8 8357e49b9cd2 1ac6ffc8c51d
68cc0d8061f8 2be15d4e15d4 add4bceefa1b 0a797517352c 6af18ed5b663 68ac5dd85eb8 147f33722dcc 7de85fef1cd5
-->
