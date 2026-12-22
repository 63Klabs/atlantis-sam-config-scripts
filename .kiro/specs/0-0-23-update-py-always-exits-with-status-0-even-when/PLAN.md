# update.py: always exits with status 0, even when the update fails

> **Status**: Locked, 2026-12-22
> **Issue**: [ISSUE.md](ISSUE.md) (GitHub [#19](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/19))
> **Reviewed against**: `dev` at `a05a0da` on 2026-12-22 (`main` points at the same commit)

## 1. Summary

`cli/update.py` exits with status 0 after a failed download, a failed extraction, an unexpected error, a user cancellation, and Ctrl+C. The cause is the one the issue names: `main()` ends its outer `try` with `finally: return success`, which discards the `SystemExit` raised by `sys.exit(1)`, and the entry point calls `main()` without passing its result to `sys.exit`. Headless callers (agents, CI jobs) cannot tell a failed update from a good one. Errors raised while `UpdateManager` is constructed (for example an unknown `--profile`) already exit 1, because that code runs before the `try`, but they print a raw traceback.

The fix follows `deploy.py`: `main()` returns an exit code, the `finally` block only cleans up, and the entry point becomes `sys.exit(main())`. Every outcome gets a defined, documented status. Success, nothing to commit, and a declined push exit 0. Every failure and every cancellation exits 1, including a partial extraction and a failed `git pull` or `git push`. Flow tests cover each outcome.

## 2. Assessment of the issue

| # | Claim | Verdict | Evidence |
|---|-------|---------|----------|
| 1 | `main()` wraps its work in `try/except/finally`, and the `finally` ends with `return success` | **Confirmed** | `cli/update.py:794` (`try`), `:856-858` (`finally: print(); return success`) |
| 2 | A `return` in `finally` discards the in-flight `SystemExit` from the `sys.exit(1)` calls | **Confirmed**, runtime-verified | `sys.exit(1)` at `:826`, `:831`, `:855`. Probe (below) shows exit 0 after a simulated download exception. It also discards `KeyboardInterrupt`: Ctrl+C during the download exits 0. |
| 3 | The entry point ignores the return value | **Confirmed** | `:860-861` `if __name__ == '__main__': main()` |
| 4 | Examples: "after an AWS authentication error or a failed download" | **Partially confirmed** | The mechanism is right, but neither example reaches `sys.exit(1)`. AWS login happens in `UpdateManager.__init__` (`:68`), which runs at `:789`, before the `try`, so login failures already exit 1 with a traceback. The `except TokenRetrievalError` at `:822` is close to unreachable: the S3 download catches every exception itself (`:326-328`). A failed download returns `False` (`:304`, `:328`), the user is still asked for final confirmation (`:818`), `update_from_zip(False)` fails inside its own `try` and returns `False` (`:423-425`), "Update failed!" is printed (`:848`), and `main()` returns `False`. Exit 0 either way. |
| 5 | Verification: `--dryrun` with an invalid `--profile` prints `0` | **Not confirmed** | Runtime probe with the branch check patched: `--profile nonexistent-probe-xyz` exits **1** with a `botocore.exceptions.ProfileNotFound` traceback, after three retries (`cli/lib/aws_session.py:56-111`). On a branch other than `main` the branch check exits 1 even earlier (`:785`). Disabling the network on a GitHub source would hit `get_latest_github_release` in `__init__` (`:188-193`), which also raises before the `try` (empty source, then `click.UsageError` from `_validate_args`). |
| 6 | Impact: interactive users see errors; headless callers cannot detect failure | **Confirmed** | Headless skips both confirmations (`:442-443`, `:600-601`), so every headless failure inside the `try` exits 0. No script in `cli/` calls `update.py` (grep), so the affected callers are external. |
| 7 | #13 ran its branch check before the `try` so it exits 1 | **Confirmed** | `:785`; `tests/test_branch_check_flow.py` `TestUpdateBlocked` asserts a non-zero `SystemExit`. |

Runtime probe (read-only; patched `Git.exit_if_not_on_required_branch` and `UpdateManager`, called `update.main()` the way the entry point does, run on 2026-12-22):

| Case | Exit status |
|------|-------------|
| `download_zip` raises `RuntimeError` (headless) | 0 |
| `download_zip` returns `False`, `update_from_zip` returns `False` (headless) | 0 |
| `download_zip` raises `KeyboardInterrupt` (headless) | 0 |
| User does not type `UPDATE` (interactive) | 0 |
| Unknown `--profile` (real `UpdateManager`, via `runpy`) | 1, with traceback |

## 3. Current state

- **Flow of `main()`** (`cli/update.py:782-858`): parse arguments, branch check (`:785`), construct `GitOperationsManager` and `UpdateManager` (`:788-792`, AWS login inside), then `try`: header, `confirm_update` (`:805`, returns `False` on anything but `UPDATE`), `pull_changes` (`:810`, result ignored), inner `try`: `download_zip`, `final_confirm_update`, `update_from_zip`; inner `finally` removes the temporary zip (`:832-836`). Then on success `push_changes` (`:842`) and a warning when nothing was pushed; on failure "Update failed!".
- **Return values that hide failure.**
  - `download_zip` returns `False` on a GitHub or S3 error (`:300-304`, `:325-328`) and is annotated `-> None`.
  - `update_from_zip` catches per-file errors, logs them, and continues (`:418-420`), then returns `True` (`:427`). A partial extraction counts as success. The per-file errors include the path-traversal `ValueError` (`:398-400`), so a zip with an escaping member is skipped silently today.
  - `pull_changes` returns `False` both when the user answers `NO` and when `git pull` fails (`:478-488`). `main()` ignores it.
  - `push_changes` returns `False` for "no changes" (`:503-505`), "user declined" (`:582-583`), and "git failed" (`:585-589`). `main()` prints "No changes pushed to repository." for all three.
- **Prompts.** `Colorize.prompt` calls `click.prompt` (`cli/lib/tools.py:283`), which turns Ctrl+C and end of input into `click.Abort`. `click.Abort` is a `RuntimeError`, so today it lands in `except Exception` (`:851-855`) as "Unexpected error". A Ctrl+C outside a prompt (for example during the download) raises `KeyboardInterrupt`, which no handler catches.
- **Project conventions.**
  - `deploy.py` already uses `def main() -> int` and `exit(main())` (`cli/deploy.py:1718`, `:1777-1778`). The other scripts call `main()` and exit with `sys.exit(...)` from inside.
  - User cancellation exits 1 in `config.py` (`:541-542`, `:809-813`, `:823-827`), `delete.py` (`:143-146` and others), and `deploy.py` (`:577-579`). Ctrl+C is caught as `KeyboardInterrupt` and reported as "Operation cancelled by user" with exit 1.
  - Git pull in the shared helpers: headless failure exits 1 with an `Error:` line on standard error (`cli/lib/gitops.py:247-257`). Interactive failure prints the error and asks "Continue despite git pull failure?"; answering no exits 1 (`:193-207`). `update.py` follows the same pattern (Decision 8).
  - Git push in the shared helpers: headless failure exits 1 (`:260-288`). Interactive failure prints the error and returns, so `deploy.py` still exits 0 after a successful deploy whose push failed (`:210-237`).
- **Why `return success` is in `finally`.** Git history shows no rationale. The block dates from the original logging and cleanup rework (`a0fd514`). The issue's reading (an accident, not a design) is consistent with the code.
- **Tests.** 931 tests pass (`pytest`, 11 s). `tests/conftest.py` has an autouse `branch_check` fixture. The only `update.py` tests are in `tests/test_branch_check_flow.py`: `TestUpdateBlocked` and `TestUpdateGitOperations`.
  - `test_interactive_main_on_main_does_not_offer_to_switch_branch` (`:341-352`) calls `update.main()` with `confirm_update` returning `False` and expects a normal return. It keeps passing because `main()` returns a code instead of calling `sys.exit`.
  - `test_pull_changes_headless_runs_git_pull_in_repo_root` and `test_push_changes_headless_uses_repo_root_and_pushes_to_main` assert that a successful `pull_changes()` and `push_changes()` return `True`. The new return values for Decision 5 keep `True` for success, so these tests keep passing.
- **Versioning.** `cli/update.py` is `v0.2.0/2026-12-21` (from #13, unreleased in `v0.0.23`). The date differs from today, so the change bumps the version. A bug fix is a PATCH: `v0.2.1`, dated on the day of implementation.

## 4. Review

### 4.1 Security

- **Fail-open.** A headless caller that sees exit 0 after a failed update keeps running the old scripts and may record the update as done. This matters most when the update carries a security fix (this release has several, for example #12 and #18). Fixing the exit status makes the failure fail-closed for callers that check it.
- **Partial extraction.** Decision 4 makes any per-file failure fail the run, so a mixed `cli/` is never pushed to `main`. It also means a zip member that trips the path-traversal check (`:398-400`) now fails the run with exit 1 instead of being skipped silently. The check itself is unchanged.
- **Trust boundaries.** No change. The source comes from `defaults/settings.json`, which admins control, and is validated in `_validate_args` (`:72-93`).
- **Data exposure.** The new messages name failed file paths and the count. Error messages print exception text, which can include an S3 URL. No secrets are involved.
- **Disclosure.** Not an exploitable weakness. The repository and spec directory are public; nothing needs withholding.

### 4.2 Software engineering

- **Root fix (Decision 1).** Move `return` out of `finally`, give `main()` an `int` return, and end the file with `sys.exit(main())`. Use `sys.exit`, not the `exit` builtin `deploy.py` uses, because `exit` comes from the `site` module and is not guaranteed in every interpreter mode. The `sys.exit(1)` calls in the `except` handlers (`:826`, `:831`, `:855`) become `return 1`.
- **Cancellation (Decision 3).** Typed cancellation returns 1. `KeyboardInterrupt` and `click.Abort` are caught ahead of `except Exception`, print "Operation cancelled by user", and return 1. Because `UpdateManager` moves inside the `try` (Decision 6), Ctrl+C during the AWS login is covered too.
- **Partial extraction (Decision 4).** `update_from_zip` counts per-file failures and returns `False` when the count is above zero. The failure message gives the count and tells the admin how to restore the working tree.
- **Git outcomes (Decision 5).** `pull_changes` and `push_changes` must tell success, a user's choice, "no changes", and a git error apart. Success keeps returning `True` (Section 3, Tests). The exact mechanism is a design detail.
- **Construction errors (Decision 6).** `UpdateManager(...)` moves inside the outer `try`. The branch check stays before it. `click.UsageError` from settings validation prints its message as one error line.
- **Download failure (R1).** When `download_zip` returns `False`, return 1 before the final confirmation.
- **Tests.** New flow tests in `tests/test_update_exit_status.py`, one per row of the table in Section 6, plus one `runpy` test that runs the module as `__main__` and checks the exit status. Patch `UpdateManager`, `subprocess.run`, and the prompts so no network, AWS, or git command runs.
- **Docs.** `docs/SCRIPT-GUIDE.md` `update.py` section (`:199-214`) and the `-h` epilog get a short exit-status paragraph. CHANGELOG `v0.0.23 (unreleased)` gets a `Fixed` entry for `update.py v0.2.1`.

### 4.3 Cloud engineering

- **Topology.** No deployed resources change. `update.py` runs on an admin workstation or in a CI job against the organization's SAM config repository, reading from GitHub or S3 (`s3:GetObject`). IAM needs are unchanged.
- **Rollout.** The fix reaches existing installs through `update.py` itself, since it lives in `cli/`. The first run that installs the fix still runs the old code and exits as before. From the next run on, exit statuses are correct.
- **Operability.** CI jobs that run `update.py --headless` will start failing where they silently passed, including on a failed `git pull` or `git push`. That is the intended outcome. The CHANGELOG entry says so.
- **Observability.** The script log already records each failure (`Log.error`). No change.

## 5. Gaps and observations

- The issue's verification step does not reproduce (claim 5). The runtime probe in Section 2 replaces it, and the flow tests make it permanent.
- `update.py` exits 1 on an interactive push failure (Decision 5), while `deploy.py` exits 0 after a successful deploy whose interactive push failed (`cli/lib/gitops.py:234-237`). The two scripts differ, and that is acceptable: for `update.py`, the push is how the update reaches other admins. No change to `deploy.py` here.
- After a failed `git commit` or `git push`, the update stays in the working tree, and after a failed push the commit stays local. The failure message says which.
- `download_zip` is annotated `-> None` but returns a path or `False` (`:289`). Fixed while touching it (R2).
- Spin-offs S1 and S2+S3 are outside this spec (Decision 7).

## 6. Proposed approach

1. **`main()` returns an exit code.** Signature `def main() -> int`. The branch check stays first, before the `try`. Inside the outer `try`: construct `UpdateManager` (with `GitOperationsManager`), print the header, confirm, pull, download, confirm, extract, push. Every path ends in `return 0` or `return 1`. The outer `finally` keeps only `print()`. The inner `finally` keeps removing the temporary zip.
2. **Handlers.** In order: `KeyboardInterrupt` and `click.Abort` print "Operation cancelled by user" and return 1. `click.UsageError` prints its message and returns 1. `Exception` prints "Unexpected error: ...", logs the traceback, and returns 1. Errors are logged as today.
3. **Entry point.** `if __name__ == '__main__': sys.exit(main())`.
4. **Outcomes and statuses.**

   | Outcome | Status | Output |
   |---------|--------|--------|
   | Update applied and pushed | 0 | Existing success messages |
   | Update applied, nothing to commit | 0 | Existing "No changes to commit" |
   | Update applied, user declines the push (interactive) | 0 | Existing warning that nothing was pushed |
   | User declines the pull (interactive) | continues | None |
   | `git pull` fails, headless | 1 | Error, before the download |
   | `git pull` fails, interactive, user answers no to "Continue despite git pull failure?" (default no) | 1 | Error, before the download |
   | `git pull` fails, interactive, user answers yes | continues | The final status follows the rest of the run |
   | Download fails (GitHub, S3, or local) | 1 | Error, without the final confirmation prompt |
   | Zip cannot be opened | 1 | "Update failed!" |
   | One or more files fail to extract (including the path-traversal check) | 1 | "Update failed!" with the count of failed files, no push, and how to restore the working tree (`git checkout -- cli docs`, then `git status` to find new untracked files) |
   | `git add` or `git commit` fails | 1 | Error saying the files were updated locally but not committed |
   | `git push` fails | 1 | Error saying the update was committed locally but not pushed to `main` |
   | User does not type `UPDATE`, or types `CANCEL` | 1 | Existing cancellation message |
   | Ctrl+C or end of input at any point inside the `try` | 1 | "Operation cancelled by user" |
   | Error while constructing `UpdateManager` (login, settings, release lookup) | 1 | One error line; traceback in the log |
   | Unexpected exception | 1 | "Unexpected error: ..."; traceback in the log |
   | Branch check blocks the run | 1 | Unchanged |

5. **`update_from_zip`** counts per-file failures and returns `False` when any file failed. **`download_zip`** is annotated as returning a path or `False`.
6. **`pull_changes` and `push_changes`** report success (`True`), a user's choice or "no changes", and a git error as distinct results. `main()` maps them to the table above.
7. **Tests.** `tests/test_update_exit_status.py` with one flow test per row above, plus a `runpy` test of the real entry point. No network, AWS, or git calls. Existing tests keep passing.
8. **Docs and version.** Exit-status paragraph in `docs/SCRIPT-GUIDE.md` and the `-h` epilog: 0 when the update was applied (pushed, nothing to commit, or push declined), 1 on any failure or cancellation. `cli/update.py` `VERSION` to `v0.2.1/<implementation date>`. CHANGELOG `v0.0.23 (unreleased)` `Fixed` entry referencing this spec and #19. It states that headless CI jobs now fail on a failed update, pull, or push, that cancellation now exits 1, and that the first run which installs the fix still exits with the old behavior.

**Alternatives considered.**
- *Keep `sys.exit` inside `main()` and only remove `return success` from `finally`.* Smallest diff, but leaves two exit mechanisms and makes cancellation tests catch `SystemExit`. Not chosen.
- *Raise a custom exception and map it to a code at the entry point.* More structure than an 860-line script needs, and no other script does it. Not chosen.

## 7. Related improvements

| Item | Class | Rationale | Effort | Risk |
|------|-------|-----------|--------|------|
| R1. Stop before the final confirmation when the download fails | Include | Without it a failed download still prompts "Type 'CONTINUE'" and relies on `update_from_zip(False)` failing by accident. | S | Low |
| R2. Fix `download_zip`'s `-> None` annotation | Include | It returns a path or `False`. One line, in code being touched. | S | Low |
| R3. Partial extraction fails the run | Include (Decision 4) | Keeps a mixed `cli/` off `main`. | S | Low |
| R4. Git pull and push failures fail the run | Include (Decision 5) | A headless job must know the update did not reach `main`. | S | Low |
| R5. Construct `UpdateManager` inside the `try` | Include (Decision 6) | Same output for every failure; Ctrl+C during login is handled. | S | Low |
| S1. Local-source zip is deleted after the update (`:330-334`), including `--dryrun` | Spin off as its own issue (Decision 7) | Deletes a file the user owns. Separate behavior and its own test. | S | Low |
| S2+S3. `update.py` headless hardening: errors to standard error as `Error:` lines with quiet standard output, and timeouts on the two `requests.get` calls (`:274`, `:296`) | Spin off as one combined issue (Decision 7) | Matches `config.py`, `deploy.py`, and `gitops.py` headless behavior, and stops a stalled download from hanging a job. | M | Low |
| N1. `except TokenRetrievalError` at `:822` | Note | With Decision 6 it becomes reachable for login errors. It keeps its "AWS authentication error" message and returns 1. | - | - |
| N2. `update.py` logs in to AWS before the first confirmation even for GitHub sources | Note | Already recorded as S3 in the #13 plan. Not changed here. | - | - |

## 8. Risks and mitigations

| Risk | Mitigation |
|------|------------|
| CI jobs that ran `update.py --headless` start failing. | Intended. CHANGELOG entry states it. |
| A failed or partial update leaves modified, uncommitted files in `cli/` or `docs/`. Exit 1 does not undo them. | Existing behavior. The failure message names the restore steps (`git checkout -- cli docs`, then `git status`). The next headless run's `git pull` may fail on the dirty tree, which now exits 1 instead of continuing. |
| A failed push leaves a local commit on `main` that the next run must push or reset. | The failure message says the commit is local. The next run's `git pull` and push handle it if the remote has not moved. |
| The first run that installs this fix still uses the old exit behavior. | Stated in the CHANGELOG entry. |
| Cancellation now exits 1 where it exited 0. | Cancellation is interactive only (headless never prompts), so no automated caller can hit it. Matches the other scripts. |
| Changing the `pull_changes` and `push_changes` results breaks the two `TestUpdateGitOperations` tests that assert `True`. | Success keeps returning `True` (Section 6, step 6). |

## 9. Locked decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | `main()` returns an `int`; the entry point is `sys.exit(main())`; the outer `finally` only cleans up. | Matches `deploy.py`, keeps one exit path, and keeps `main()` testable. The root fix the issue proposes. |
| 2 | `cli/update.py` gets a PATCH bump to `v0.2.1`, dated on the day of implementation. | Versioning rule: date differs from `v0.2.0/2026-12-21`, and the change is a bug fix with no interface change. |
| 3 (Q1) | Every cancellation exits 1: not typing `UPDATE`, typing `CANCEL`, and Ctrl+C or end of input (`KeyboardInterrupt`, `click.Abort`), which prints "Operation cancelled by user". | Existing convention in `config.py`, `delete.py`, and `deploy.py`. Makes "nothing was installed" visible. Headless never prompts. |
| 4 (Q2) | A partial extraction is a failure: no push, exit 1, with the count of failed files and restore steps. | Keeps a mixed `cli/` off `main`, where every other admin would pull it. |
| 5 (Q3) | Git errors are failures, choices are not. A headless `git pull` failure exits 1 before the download. A `git add`, `commit`, or `push` failure exits 1 and says what stayed local. "No changes to commit" and a declined push exit 0. A declined pull continues. Decision 8 refines the interactive pull failure. | A headless job must know the update did not reach `main`. Declining is a user choice. |
| 6 (Q4) | `UpdateManager` is constructed inside the outer `try`, after the branch check, so construction errors print one error line, log the traceback, and exit 1. | Same output for every failure; small move in code being restructured. |
| 7 (Q5) | Spin-offs: S1 (local-source zip deleted after the update) becomes its own issue. S2 (headless output to standard error) and S3 (`requests.get` timeouts) become one combined "update.py headless hardening" issue. Neither is created by this plan. | Both are separable from the exit-status fix. |
| 8 (Q6) | An interactive `git pull` failure prints the error and asks "Continue despite git pull failure?" (default no). No exits 1 before the download. Yes continues, and the exit status follows the rest of the run. Headless still exits 1 before the download. | Same prompt and behavior as `Git.prompt_git_pull` in the other scripts (`cli/lib/gitops.py:203-207`). A later push failure still exits 1. |

## 10. Open questions and recommendations

No open questions.
