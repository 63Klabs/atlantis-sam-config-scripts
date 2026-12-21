# Implementation Plan

## Overview

Add one fail-closed branch check to `cli/lib/gitops.py` and call it from all seven CLI scripts before any prompt, AWS login, git command, or non-log file access ([issue #13](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/13)). Git commands will run in the repository that contains `cli/`, and `update.py` will no longer offer to switch or create branches. Requirements are in [requirements.md](requirements.md), the design and exact output text are in [design.md](design.md).

**Order of work:** shared git helper and its tests first, then the test fixture, then the three scripts that already import `Git`, then `update.py`, then the three remaining scripts, then documentation and release checks. Each code task is followed by its tests so a failure points at one change.

**Test conventions:**
- Run tests with `source .ve/bin/activate && python -m pytest ...`.
- New unit tests go in `tests/test_branch_check.py`; flow tests go in `tests/test_branch_check_flow.py`; the autouse fixture and marker go in `tests/conftest.py`.
- Tests need no AWS, network access, or particular checked-out branch. Patch `lib.gitops.subprocess.run`, except in the temporary-repository test. Patch `lib.gitops.Log` when asserting log entries.
- Tests that exercise the real branch check use `@pytest.mark.real_branch_check`. All other tests use the autouse fixture, which patches `Git.exit_if_not_on_required_branch`.
- Normalize interactive output with `click.unstyle` and `" ".join(text.split())` before comparing wrapped paragraphs.
- Running tests rewrites log files under `cli/logs/`. Ignore them when reviewing `git diff`.
- Do not create a branch, push, or deploy in a real SAM config repository for implementation tests.

## Tasks

- [x] 1. Confirm the starting state
  - Run `git status --short -- cli tests docs CHANGELOG.md AGENTS.md AGENTS-FOR-END-USE.md`. Report unrelated uncommitted changes and do not overwrite them.
  - Record today's date and the current `VERSION` of all seven scripts and `cli/lib/gitops.py`. Compare them with requirement 9.1; use the actual versions when applying the MINOR-bump rule.
  - Run the baseline: `source .ve/bin/activate && python -m pytest tests cli/lib -q`. The design records 750 passing tests at `b73bf7e`; if sibling work has changed the count, record the new baseline.
  - Read the current `main()` of each script and the existing exact-call assertions in `tests/test_gitops_headless.py`. Confirm the integration points still match design.md; if sibling work has moved them, adapt the call-site tasks without changing the required behavior.
  - No code is changed in this task.
  - _Requirements: 8.1, 8.10, 9.1_

- [x] 2. Implement the shared branch check in `cli/lib/gitops.py`
  - [x] 2.1 Add imports, `REQUIRED_BRANCH`, and `GitBranchError`
    - Add `sys`, `Path`, `List`, `Optional`, and `Strings` to the existing imports as shown in design.md. Keep the relative imports for `.logger` and `.tools`.
    - Add `REQUIRED_BRANCH = "main"` before `class Git`. Include the comment explaining that the branch is fixed because a configurable value could be changed on a side branch and that `origin/HEAD` is not always set.
    - Add `GitBranchError(Exception)` with `NOT_REPOSITORY`, `GIT_NOT_FOUND`, `reason`, `detail`, and exception chaining support. The detail must not be part of the normal banner text.
    - Do not add a flag, setting, environment variable, or file that weakens or skips the check.
    - _Requirements: 1.1, 1.3, 2.5_
  - [x] 2.2 Add `Git.get_repo_root()` and `Git.get_current_branch()`
    - `get_repo_root()` returns `Path(__file__).resolve().parents[2]` and performs no other I/O.
    - `get_current_branch()` runs `['git', 'branch', '--show-current']` with `cwd=Git.get_repo_root()`, `capture_output=True`, `text=True`, and `check=True`.
    - Return stripped non-empty output, return `None` for empty output, map `CalledProcessError` to `GitBranchError(NOT_REPOSITORY, stripped stderr)`, and map `FileNotFoundError` to `GitBranchError(GIT_NOT_FOUND)`. Chain the original exception.
    - Leave other `OSError` subclasses unmapped so they still fail closed. Do not print, prompt, exit, fetch, pull, check out, or change git state.
    - _Requirements: 1.2, 2.1 to 2.6_
  - [x] 2.3 Add the message-building helpers
    - Add `_get_blocked_state_log_text(branch, error)` and `_get_blocked_state_paragraphs(branch, error)` after `class Git`, as pure module-level helpers.
    - Return the state log text and ordered paragraph lines specified in design.md. Use `REQUIRED_BRANCH` where the design does, and keep the required literal text unchanged.
    - For detached HEAD use `(detached HEAD)` and the `git checkout main` closing sentence. For `not_repository` and `git_not_found` use the three paragraphs from requirement 3.5.
    - No helper may return a line containing `\n`, and neither may include `GitBranchError.detail`.
    - _Requirements: 3.2, 3.4, 3.5, 3.8_
  - [x] 2.4 Add `Git.exit_if_not_on_required_branch(headless=False)`
    - Call `get_current_branch()`. On `main`, return without output or error logging.
    - On a blocked state, write the state log entry, then the detail log entry only when `detail` is non-empty. Base the decision only on `get_current_branch()`.
    - Interactive mode: use the `Colorize.divider("*", fg=Colorize.ERROR)` border, blank lines, `Colorize.error`, and `Strings.break_lines` on each paragraph line separately, matching requirement 3.6, then `sys.exit(1)`.
    - Headless mode: call `sys.exit` with one `Error: ` line per paragraph line, no blank lines, borders, wrapping, or ANSI codes. Do not write to standard output.
    - Never include git stderr in the banner or headless message.
    - _Requirements: 3.1 to 3.3, 3.6 to 3.8_
  - [x] 2.5 Add documentation and apply repository-root `cwd` to existing git methods
    - Give `GitBranchError`, the three new `Git` methods, and both private helpers Google-style docstrings with Args, Returns, Raises, and Example where applicable. Document `SystemExit` for the exit method and add the branch-check sentence to the module docstring.
    - Add `cwd=Git.get_repo_root()` to every `subprocess.run` call in `prompt_git_pull`, `git_commit_and_push`, `headless_git_pull`, and `headless_git_commit_and_push`.
    - Change nothing else in those methods: arguments, prompts, messages, and exit behavior stay the same. `prompt_git_commit_and_push` needs no direct change.
    - Do not add call sites yet.
    - _Requirements: 4.1, 9.7_

- [x] 3. Add the test fixture and git helper tests
  - [x] 3.1 Create `tests/conftest.py`
    - Insert `<repo>/cli` into `sys.path` and import `Git` from `lib.gitops`.
    - Register the `real_branch_check` marker.
    - Add the autouse `branch_check` fixture: yield `None` for marked tests; otherwise patch `Git.exit_if_not_on_required_branch` to return `None` and yield the mock.
    - Patch the class attribute so scripts that imported the same `Git` class are covered. Do not change tests that replace a script's whole `Git` object with a mock.
    - _Requirements: 8.1, 8.2_
  - [x] 3.2 Unit tests for branch reading and constants (`tests/test_branch_check.py`, new file)
    - Cover `REQUIRED_BRANCH == "main"` and `get_repo_root()` equaling `Path(lib.gitops.__file__).resolve().parents[2]` and containing `cli/lib/gitops.py`.
    - Patch `lib.gitops.subprocess.run`: `main\n` returns `main`, another name returns that name, and `''` or `'\n'` returns `None`.
    - Assert the exact command and keyword arguments with `assert_called_once_with`.
    - Cover `CalledProcessError(128, ..., stderr='fatal: not a git repository')`: reason `not_repository`, stripped detail, and the original exception as `__cause__`. Cover `FileNotFoundError`: reason `git_not_found`, empty detail, and chaining.
    - _Requirements: 1.1, 1.2, 2.1 to 2.6, 8.3_
  - [x] 3.3 Unit tests for the exit method and message helpers
    - On `main`, for both modes, assert return value `None`, no standard output or standard error, and no `Log.error` call.
    - For interactive mode, parametrize over `feature-x`, `None`, `not_repository`, and `git_not_found`. Assert `SystemExit.code == 1`, two `*` border lines, the required paragraphs in order in normalized output, blank-line separation, and error logging.
    - For headless mode, parametrize over the same states. Assert empty standard output, `SystemExit.code` is a string, every line starts with `Error: `, lines after the prefix equal the paragraph lines in order, and there are no blank lines, `*` borders, or `\x1b` characters.
    - Spy on `Strings.break_lines` and assert it never receives a string containing `\n`. Assert every helper line has no newline.
    - Assert non-empty git stderr appears in a `Log.error` call but not in interactive output or the headless exit message. Empty detail writes exactly one log entry.
    - _Requirements: 3.1 to 3.8, 8.4, 8.5_
  - [x] 3.4 Unit tests for `cwd` on existing `Git` methods
    - Patch `lib.gitops.subprocess.run` and, where needed, `lib.gitops.click.confirm` to return `True`.
    - For each method in requirement 4.1, inspect every entry in `call_args_list` and assert `cwd=Git.get_repo_root()`. Cover successful runs and the `git diff --cached --quiet` return code 0 path with no commit.
    - Do not assert unrelated argument changes.
    - _Requirements: 4.1, 8.8_
  - [x] 3.5 Real-repository test
    - Skip when `shutil.which('git') is None`.
    - In `tmp_path`, initialize a repository, use `git symbolic-ref HEAD refs/heads/main`, create an empty commit with explicit `user.name` and `user.email` config, and create `feature-x`. Set `GIT_CEILING_DIRECTORIES` to `tmp_path.parent` and patch `Git.get_repo_root` to `tmp_path`.
    - Assert `main` on `main`, `feature-x` on `feature-x`, `None` after `git checkout --detach`, and `not_repository` in a separate empty directory.
    - Use the marker so the autouse fixture does not patch the method under test.
    - _Requirements: 8.9_
  - [x] 3.6 Update existing exact-call tests
    - In `tests/test_gitops_headless.py`, add only `cwd=Git.get_repo_root()` to expected `subprocess.run` calls, including the assertions near lines 40 and 86-89. Keep every other expected argument and assertion unchanged.
    - Run the new tests and the full suite: `source .ve/bin/activate && python -m pytest tests/test_branch_check.py tests/test_gitops_headless.py -q`, then `source .ve/bin/activate && python -m pytest tests cli/lib -q`.
    - Confirm no existing test needs a behavior change beyond the expected `cwd` keyword.
    - _Requirements: 4.1, 8.10_

- [x] 4. Add the check to `config.py`, `deploy.py`, and `delete.py`
  - [x] 4.1 Add the three call sites
    - `config.py`: immediately after `Utils.exit_on_name_argument_errors(...)`, before mode routing, call `Git.exit_if_not_on_required_branch(headless=args.headless)`.
    - `deploy.py`: immediately after the name check, before `Log.info(sys.argv)` and the git pull, call the same method with `headless=args.headless`.
    - `delete.py`: immediately after the name check, before `Log.info(sys.argv)`, the `Destroyer` header, and the caution box, call `Git.exit_if_not_on_required_branch()`.
    - Confirm `SystemExit` is not caught by the surrounding `except Exception`. Do not change the order of `validate_mode_flags`, the name check, and the branch check. Skeleton and skeleton-verbose runs use the interactive banner.
    - Leave the `config.py --headless --deploy` invocation unchanged. Both processes run their own check because each `main()` now has one.
    - _Requirements: 5.1 to 5.4, 5.7, 7.3_
  - [x] 4.2 Add flow tests for the three scripts (`tests/test_branch_check_flow.py`, new file)
    - Use the real-branch-check marker, patch `lib.gitops.Log`, and patch `Git.get_current_branch` to return `feature-x`.
    - Patch and assert not called: the script's `AWSSessionManager`, `Git.prompt_git_pull`, `Git.headless_git_pull`, `lib.gitops.subprocess.run`, the script's `subprocess.run` where present, and the main class.
    - `config.py`: cover interactive, `--skeleton`, and `--headless`. Also patch `DefaultsLoader`, `os.makedirs`, `run_skeleton_mode`, and `run_headless_mode`; assert none is called and `local-init/` is not created. Headless stdout is empty, and skeleton mode still gets the banner.
    - For `config.py --headless --deploy`, assert `os.system` is not called before the gate. The separate `deploy.py` flow tests cover the second process's check.
    - `deploy.py`: cover runs with and without `--headless` and assert `TemplateDeployer` is not constructed.
    - `delete.py`: assert `StackDestroyer` is not constructed and `Colorize.box_error` is not called.
    - Expect `SystemExit` with code 1 interactively, or a string of `Error:` lines headlessly.
    - _Requirements: 5.2 to 5.7, 8.6_
  - [x] 4.3 Add name-check ordering tests
    - Use the autouse `branch_check` fixture, without the marker, for `config.py`, `deploy.py`, and `delete.py`.
    - Pass `prefix='bad/name'` with otherwise valid arguments. Expect the existing name error and assert `branch_check.assert_not_called()`.
    - Run `source .ve/bin/activate && python -m pytest tests/test_branch_check_flow.py tests/test_name_argument_flow.py -q`.
    - _Requirements: 7.3, 8.7_

- [x] 5. Add the check and remove branch handling in `update.py`
  - [x] 5.1 Change imports, `main()`, and `GitOperationsManager`
    - Import `Git, REQUIRED_BRANCH` from `lib.gitops`.
    - In `main()`, call `Git.exit_if_not_on_required_branch(headless=args.headless)` immediately after `parse_args()`, before constructing `GitOperationsManager` or `UpdateManager`, and outside the `try`/`finally` block.
    - Remove `get_current_branch`, `confirm_branch`, `cleanup`, `self.original_branch`, and `self.target_branch`. Leave `self.headless` and the rest of `__init__` intact.
    - Remove the `confirm_branch()` call and the `cleanup()` call and its comment from `main()`. Keep `print()` and `return success` in `finally`, so non-blocked exit behavior is unchanged.
    - Keep `traceback`, which other methods still use. Do not change `confirm_update`, download, `final_confirm_update`, `update_from_zip`, temporary zip removal, prompts, messages, or ordering.
    - _Requirements: 5.1, 5.5, 6.1, 6.2, 6.4, 7.4_
  - [x] 5.2 Anchor update git commands and push to `main`
    - Add `cwd=Git.get_repo_root()` to `git pull` in `pull_changes`.
    - Add the same `cwd` to `git status --porcelain`, `git add .`, `git commit -m`, and `git push` in `push_changes`.
    - Change the push to `['git', 'push', 'origin', REQUIRED_BRANCH]`.
    - Confirm the diff contains no `git checkout` or `git branch` command in `update.py`.
    - _Requirements: 4.2, 6.1, 6.3_
  - [x] 5.3 Add `update.py` unit tests (in `tests/test_branch_check_flow.py`)
    - `pull_changes` in headless mode: assert `['git', 'pull']` receives `cwd=Git.get_repo_root()`.
    - `push_changes` in headless mode with `git status --porcelain` returning ` M cli/config.py`: assert every call receives the same `cwd` and the last call is `['git', 'push', 'origin', 'main']`.
    - Assert `GitOperationsManager` has no `confirm_branch`, `cleanup`, or `get_current_branch` attribute, and an instance has no `original_branch` or `target_branch`.
    - Interactive `main()` on `main`: use the autouse fixture, patch `UpdateManager` and `GitOperationsManager.confirm_update` to return `False`, spy on `Colorize.prompt`, and assert no `Continue with current branch?` prompt appears.
    - _Requirements: 4.2, 6.1 to 6.3, 8.8_
  - [x] 5.4 Add the `update.py` blocked-flow test
    - Cover `update.py` with and without `--headless`, patching `update.UpdateManager` and `update.GitOperationsManager` before the branch check runs.
    - Patch the common AWS, git, and subprocess entry points listed in task 4.2. Expect exit status 1: interactive `SystemExit.code == 1`, headless `SystemExit.code` a string of `Error:` lines.
    - Assert neither manager is constructed and `finally` does not turn the blocked run into success.
    - Import `update.py` with `importlib.import_module("update")` for consistency with the other dynamically imported scripts.
    - Run the targeted tests and the full suite.
    - _Requirements: 5.5, 7.4, 8.6_

- [x] 6. Add the check to `import.py`, `create_repo.py`, and `report_pipelines_managed_arns_param.py`
  - [x] 6.1 Add imports and call sites
    - Add `from lib.gitops import Git` to each script.
    - Call `Git.exit_if_not_on_required_branch()` immediately after `parse_args()` in each `main()`, before `Log.info(sys.argv)`, headers, prompts, AWS session construction, or file access.
    - In `report_pipelines_managed_arns_param.py`, keep the call immediately after `parse_args()` inside the outer `try`; `except Exception` must not catch `SystemExit`.
    - In `create_repo.py`, change only the main-script gate. Leave every git command that operates on temporary application-repository clones unchanged, including `gh_utils.py` calls.
    - _Requirements: 4.3, 5.1, 5.6_
  - [x] 6.2 Add flow tests
    - Extend `tests/test_branch_check_flow.py` using the common patch stack from task 4.2.
    - `import.py`: load with `importlib.import_module("import")` and patch `ConfigImporter` with `patch.object`.
    - `create_repo.py`: patch `RepositoryCreator`.
    - `report_pipelines_managed_arns_param.py`: load with `importlib.import_module(...)` and patch `PipelineReporter`.
    - Assert the main class is not constructed, no AWS/git/file side effect occurs, and the blocked run exits 1.
    - Run the targeted tests and the full suite.
    - _Requirements: 4.3, 5.6, 8.6_

- [x] 7. Checkpoint behavior on `main`
  - Run `source .ve/bin/activate && python -m pytest tests cli/lib -q`. All tests pass, including the baseline and new tests.
  - Review `git diff --stat` and the code diff. Feature changes are limited to the seven scripts, `cli/lib/gitops.py`, and the new/updated test files at this point.
  - Confirm `cli/lib/gh_utils.py`, `cli/lib/tools.py`, the temporary-clone commands in `create_repo.py`, script arguments, name validation, and unrelated update flow did not change.
  - Confirm `-h` still exits through argparse before the branch check on any branch. Use the flow tests to confirm the name check still runs first and no bypass option was added.
  - Ensure all tests pass, ask the user if questions arise.
  - _Requirements: 4.3, 7.1 to 7.4, 8.1, 8.10_

- [x] 8. Update `VERSION` markers and `-h` epilogs
  - [x] 8.1 Apply the version rule to every touched script and library
    - Using the versions recorded in task 1, set `cli/config.py` to `v0.3.0/<today>`, `cli/deploy.py` to `v0.3.0/<today>`, `cli/delete.py` to `v0.1.0/<today>`, `cli/update.py` to `v0.2.0/<today>`, `cli/import.py` to `v0.2.0/<today>`, `cli/create_repo.py` to `v0.3.0/<today>`, `cli/report_pipelines_managed_arns_param.py` to `v0.1.0/<today>`, and `cli/lib/gitops.py` to `v0.1.0/<today>`.
    - If a sibling change has already bumped a file, apply a MINOR bump from that current version instead. If its embedded date already matches the implementation date, leave its marker unchanged.
    - Record the final versions for the changelog.
    - _Requirements: 9.1_
  - [x] 8.2 Add the branch-rule line to each `EPILOG`
    - In `config.py`, add the line under `Notes:` after the length-warning text.
    - In the other six scripts, append the same line at the end of the epilog with the surrounding indentation:
      `Run this script from the 'main' branch of your SAM config repository. It stops on any other branch.`
    - In `create_repo.py`, use the design's variant that identifies the SAM config repository as the one containing `cli/`, because its epilog also describes application-repository branches.
    - Run `./cli/<script>.py -h` for all seven scripts and confirm the line appears and help exits successfully without running the branch gate.
    - _Requirements: 9.4_

- [x] 9. Update user and agent documentation
  - [x] 9.1 Update `docs/SCRIPT-GUIDE.md`
    - Remove the stale note near the top about pulling and pushing by hand, and the note near the `update.py` section saying the scripts do not yet pull and push.
    - Add `## Run scripts on the main branch` before `## create_repo.py`. State that every script stops unless the SAM config repository containing `cli/` has `main` checked out, and that application repositories still use `dev`, `test`, and `main`.
    - Add a table of blocked states and fixes: another branch (switch to `main`, ask an administrator to delete the extra branch); detached HEAD (`git checkout main`, including after CI checkout); not a git repository (run from a clone, not a downloaded zip, and check `cli/logs/` for git errors such as dubious ownership); git not found (install git and put it on `PATH`).
    - State that headless runs write `Error:` lines to standard error. State that agents must not create, check out, or commit to a branch other than `main`.
    - Include the `master`-to-`main` rename steps from design.md, including setting the default branch in CodeCommit or GitHub and deleting remote `master`. Show the CodeCommit `aws codecommit update-default-branch` command, the GitHub `gh repo edit --default-branch main` command, and the steps for other clones.
    - In the `update.py` section, state that it runs on `main` only and pushes the update to `main`.
    - Keep implementation detail out of the guide and follow the Markdown rules: ATX headings, language-tagged code blocks, relative links.
    - _Requirements: 9.3_
  - [x] 9.2 Update `AGENTS-FOR-END-USE.md`
    - Under `AI **SHOULD NOT**`, add: agents must not create branches, check out a branch other than `main`, or commit to any branch other than `main`, because the scripts stop on any other branch.
    - _Requirements: 9.5_
  - [x] 9.3 Update development `AGENTS.md`
    - Under `Script Requirements`, add that every script calls `Git.exit_if_not_on_required_branch()` in `main()` immediately after argument parsing and, where present, the name-argument check, before output, prompts, AWS login, git commands, or file access.
    - Do not add a rule forbidding development branches.
    - _Requirements: 9.6_
  - [x] 9.4 Check `README.md`
    - Confirm its branch description still refers to application repositories and remains accurate. Leave it unchanged unless a usage statement has become inaccurate.
    - _Requirements: 9.8_

- [x] 10. Update `CHANGELOG.md`
  - Add entries under the existing `## v0.0.23 (unreleased)` header. Do not edit existing changelog text.
  - Add `### Changed` entries for `config.py`, `deploy.py`, `delete.py`, `update.py`, `import.py`, `create_repo.py`, and `report_pipelines_managed_arns_param.py`, using the final versions from task 8.1.
  - Each entry links this spec and `addresses [#13](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/13)` and states that the script stops with exit status 1 unless the SAM config repository has `main` checked out, including on a detached HEAD, outside a git repository, or without git, and that headless runs write the error to standard error.
  - The `config.py`, `deploy.py`, and `delete.py` entries also state that their git commands run in the repository containing `cli/`.
  - The `update.py` entry states that it no longer offers to switch or create branches and pushes to `main`. Include the `master`-to-`main` rename steps from design.md and tell admins of existing installs to add the agent rule from requirement 9.5 to their own `AGENTS.md`, because `update.py` does not update that file.
  - Add a `### Added` entry for `Library: gitops.py v0.1.0` (or the final version from task 8.1), listing `REQUIRED_BRANCH`, `GitBranchError`, `Git.get_repo_root()`, `Git.get_current_branch()`, and `Git.exit_if_not_on_required_branch()`, and noting the repository-root `cwd` on existing git methods.
  - Follow `.kiro/steering/changelog-convention.md` and the neighboring entry format.
  - _Requirements: 9.2_

- [x] 11. Final checkpoint
  - Run `source .ve/bin/activate && python -m pytest tests cli/lib -q`. All tests pass.
  - Run all seven `./cli/<script>.py -h` commands and confirm the branch-rule epilog appears without errors.
  - Search the final diff for `confirm_branch`, `cleanup`, `original_branch`, and `target_branch` in `update.py`; none may remain. Confirm `update.py` contains `['git', 'push', 'origin', REQUIRED_BRANCH]` and that no script gained a bypass flag or option.
  - Confirm the `VERSION` markers, changelog versions, epilog wording, and guide wording agree. Confirm the only feature changes outside `cli/`, `docs/`, and `tests/` are `AGENTS.md`, `AGENTS-FOR-END-USE.md`, `CHANGELOG.md`, and the spec files. `README.md` is unchanged unless task 9.4 found an inaccuracy.
  - Confirm no real SAM config repository was branched, pushed, or deployed during implementation.
  - Ensure all tests pass, ask the user if questions arise.
  - _Requirements: 7.1 to 7.4, 8.1 to 8.10, 9.1 to 9.8_

- [~] 12. Release verification and housekeeping (maintainer task)
  - **The agent does not create branches in, push to, or deploy from a real SAM config repository without the maintainer's go-ahead. Use a scratch clone.**
  - **Interactive blocked runs (requirement 10.1):** in a scratch clone with `main` and a second branch, check out the second branch. Run `./cli/config.py pipeline acme myapp test` and `./cli/deploy.py pipeline acme myapp test`. Confirm each shows the red bordered banner, exits 1, and asks for no AWS login.
  - **Headless blocked run (requirement 10.2):** on the second branch, run `./cli/deploy.py pipeline acme myapp test --headless`. Confirm standard output is empty, standard error holds the `Error:` lines, and the exit status is 1.
  - **Update behavior (requirement 10.3):** on the second branch, run `./cli/update.py --dryrun` and confirm it exits 1 before any prompt. On `main`, confirm it no longer asks `Continue with current branch?`.
  - **Outside-directory run (requirement 10.4):** with `main` checked out, invoke one script by absolute path from a directory outside the clone. Confirm the branch check passes and any git pull operates on the clone that contains `cli/`, not the caller's directory.
  - Record the commands and outcomes. Clean up the scratch clone. After the release ships, close issue #13 with a reference to this spec only with the maintainer's go-ahead.
  - _Requirements: 10.1 to 10.5_
