# Ensure scripts are running on the main branch

> **Status**: Locked, 2026-12-21
> **Issue**: [ISSUE.md](ISSUE.md) (GitHub issue #13)
> **Reviewed against**: `main` at `b73bf7e` on 2026-12-21. The working tree has one uncommitted change in a sibling spec (`0-0-23-config-py-validate-prefix-and-project-id/tasks.md`) that does not touch `cli/`. `CHANGELOG.md` already has a `v0.0.23 (unreleased)` header. The issue has no code references, so nothing in it has drifted.

## 1. Summary

The organization's SAM config repository is meant to be the single source of truth for what is deployed. No script checks which branch it is running on. A user or an agent can create a branch, run `config.py` or `deploy.py` there, and deploy infrastructure from configuration that never reaches `main`. `update.py` goes further: it offers to check out or create another branch and pushes the update to it.

The fix adds one branch check to `cli/lib/gitops.py`. All seven CLI scripts call it right after argument parsing and before any prompt, AWS login, git pull, or file access. When the current branch is not `main`, or the branch cannot be determined, the script stops with exit status 1. Interactive runs print a red, wrapped banner bordered by `*` lines. Headless runs print plain `Error:` lines on standard error. There is no bypass. `update.py` loses its branch-switching prompt. Git commands run against the repository that contains the scripts, not the shell's working directory. `AGENTS-FOR-END-USE.md` and `docs/` gain a rule that agents must not create or switch branches.

## 2. Assessment of the issue

| # | Claim | Verdict | Evidence |
|---|-------|---------|----------|
| 1 | Scripts can run on branches other than `main` today | **Confirmed** | No script reads the current branch except `update.py`. `cli/lib/gitops.py` runs `git pull`, `git add .`, `git commit`, `git push` with no branch check (`:25`, `:39-52`, `:72`, `:84-97`). |
| 2 | Multiple branches make the repository unmaintainable as a 1:1 record of what is deployed | **Confirmed** (design reasoning) | `deploy.py` deploys from the local samconfig and then commits and pushes to whatever branch is checked out (`cli/deploy.py:1569-1606`). A deploy from a side branch leaves `main` out of sync with the stack. `docs/SCRIPT-GUIDE.md:9` already calls the repository "the SOURCE of CONFIGURATION TRUTH". |
| 3 | "Implemented in all of the CLI scripts" | **Partially confirmed**: scope is wider than the issue's labels | Labels name `config.py`, `deploy.py`, `delete.py`. The `cli/` directory has seven scripts: those three plus `update.py`, `import.py`, `create_repo.py`, `report_pipelines_managed_arns_param.py`. Only the first four run git or write tracked files. All seven get the check (Decision 1). |
| 4 | Behavior is "check the branch; if not main, error and stop" | **Confirmed as feasible**, with cases the issue does not cover | Detached HEAD, a directory that is not a git repository, and a missing `git` binary all stop the run (Decision 3). |
| 5 | Message should be red, framed by `*` lines like `delete.py`, and wrap using Atlantis formatting | **Confirmed feasible with existing helpers** | `delete.py` frames its title with `Colorize.divider("X", fg=Colorize.ERROR)` (`cli/delete.py:704-706`). `Colorize.divider` (`cli/lib/tools.py:341-353`) sizes to the terminal, capped at 80. `Strings.break_lines` (`cli/lib/tools.py:49-83`) wraps on spaces to the terminal width. `Colorize.error` (`:326-329`) is red and bold. No new formatting code is needed. |
| 6 | Add a note to the AGENTS file so agents do not create branches | **Confirmed**, with a delivery limit | Two files exist. `AGENTS.md` is for development of this template, which itself uses a `dev` branch (`git branch -a` shows `dev`, `origin/dev`). `AGENTS-FOR-END-USE.md` becomes `AGENTS.md` in the release zip (`.github/workflows/deploy-to-s3.yml:43-50`), but `update.py` only refreshes `cli/` and `docs/` (`cli/update.py` `TARGET_DIRS`), so existing installs never receive a change to it. Handled by Decision 8. |

No runtime verification is required before implementation. All behavior can be covered by unit tests that mock `subprocess.run`.

## 3. Current state

- **Git helpers.** `cli/lib/gitops.py` (`v0.0.2/2025-08-26`) has a `Git` class with five static methods: `prompt_git_pull`, `git_commit_and_push`, `prompt_git_commit_and_push`, and the headless pair (`headless_git_pull`, `headless_git_commit_and_push`) added in v0.0.17. None of them passes `cwd=`, so they act on the repository that contains the process's working directory. All file paths in the scripts are anchored to the script location instead (`Path(__file__).resolve().parent.parent`, for example `cli/config.py:2586-2590`, `cli/delete.py:87-90`, `cli/deploy.py:811-815`). Running `./cli/config.py` from the repository root keeps the two aligned. Running it from elsewhere does not.
- **Startup order per script.**
  - `config.py` `main()` (`:3417`): `parse_args`, `validate_mode_flags`, name check (`:3422`), then routes to skeleton (`run_skeleton_mode`, `:3038`, reads the samconfig at about `:3076`, no git), headless (`run_headless_mode`, `:3135`, git pull first at `:3157`), or interactive (constructs `ConfigManager`, which logs in to AWS at `:124`, then prompts for a git pull at `:3457`). The interactive body is wrapped in `try/except Exception` (`:3585`). `SystemExit` is not an `Exception`, so a `sys.exit` inside it still exits.
  - `deploy.py` `main()` (`:1560`): name check (`:1563`), then git pull (`:1569-1571`) before `TemplateDeployer` logs in.
  - `delete.py` `main()` (`:696`): name check (`:699`), caution banner, then `StackDestroyer` logs in (`:58`) before `destroy_pipeline` prompts for a git pull (`:563`).
  - `update.py` `main()` (`:872`): constructs `UpdateManager`, which logs in to AWS (`:67`), then `confirm_update`, `confirm_branch` (`:899`), `pull_changes`, download, update, `push_changes`, and `cleanup` in `finally` (`:952`). The `finally` block ends with `return success`, which swallows any `SystemExit` raised inside the `try`. `if __name__ == '__main__': main()` ignores the return value, so `update.py` always exits 0.
  - `import.py` `main()` (`:332`) logs in through `ConfigImporter` (`:49`) and writes only to the git-ignored `local-imports/` (`:36`, `:247-251`; `.gitignore`).
  - `create_repo.py` `main()` (`:1623`) creates and seeds remote repositories in temporary directories. It reads `defaults/` settings from the config repository and does not commit to it.
  - `report_pipelines_managed_arns_param.py` `main()` (`:187`) is read-only against CloudFormation.
- **`update.py` branch handling.** `GitOperationsManager.get_current_branch` uses `git branch --show-current` (`:465-478`). `confirm_branch` (`:481-537`) asks "Continue with current branch?", and on `NO` checks out or creates a branch the user names. `push_changes` pushes to `origin <target_branch>` (`:650`). `cleanup` switches back to the original branch (`:666-681`). Its other git calls (`pull_changes`, `push_changes`) also use the process working directory. This is the only branch logic in the codebase and it directly contradicts the issue. Git history gives no rationale beyond its introduction with the update script.
- **Headless conventions.** Headless errors go to standard error as `Error: ...` lines through `sys.exit(str)` (for example `Git.headless_git_pull`, `cli/lib/gitops.py:75`; `Utils.exit_on_name_argument_errors`, `cli/lib/atlantis.py:321-359`). Spec 0-0-22 kept headless standard output unchanged and wrote its warnings to standard error.
- **Documentation.** `README.md:151` describes `dev`, `test`, and `main` branches, but for application repositories, not this config repository. `docs/SCRIPT-GUIDE.md:9` and `:136` contain notes saying the scripts do not yet pull and push. Both notes are stale since v0.0.11.
- **Tests.** 750 tests pass (`pytest`, 14 s). Flow tests that call `main()` patch `config.Git` or `deploy.Git` with a `MagicMock` (`tests/test_deploy_headless.py`, `tests/test_headless_flow.py`, `tests/test_name_length_flow.py`), so a check that lives on `Git` is skipped automatically there. Some tests in `tests/test_name_argument_flow.py` call `config.main()` or `delete.main()` without patching `Git`. Those would run real git against this development repository and fail when a maintainer is on `dev`. There is no `tests/conftest.py`. No test imports `update.py`'s `GitOperationsManager`.
- **Sibling specs.** `0-0-23-config-py-validate-prefix-and-project-id` (locked, in implementation) added the name check at the same lines in the three `main()` functions and bumped `config.py` to `v0.2.1`, `deploy.py` to `v0.2.1`, `delete.py` to `v0.0.4`, all dated 2026-12-19. This spec edits the lines right after that check, so it lands after that spec merges.

## 4. Review

### 4.1 Security

- **What the check is.** It is a guardrail against mistakes by people and agents. It is not an access control. Anyone who can edit `cli/` on a branch can delete the check, and anyone with AWS credentials can run `sam deploy` directly. The control that actually prevents side branches is on the repository host: CodeCommit IAM policies that deny `codecommit:GitPush` and related actions on references other than `refs/heads/main` using the `codecommit:References` condition key ([AWS docs](https://docs.aws.amazon.com/codecommit/latest/userguide/how-to-conditional-branch.html)), or GitHub branch rulesets. That is admin documentation, spun off as S1 (Decision 10).
- **Fail closed.** Any result other than "on `main`" stops the run: another branch, detached HEAD, not a git repository, `git` missing, or `git` returning an error (Decision 3). A guardrail that passes when it cannot tell is easy to defeat by accident, for example by running from a downloaded zip.
- **Check before side effects.** The check runs before AWS login, so a user on the wrong branch is not sent through SSO first, and before `git pull`, so nothing is fetched or merged into the side branch.
- **No bypass.** There is no flag, environment variable, or setting that skips the check (Decision 5). The required branch is a code constant, not a setting stored in the repository being checked (Decision 6).
- **Output.** The banner includes the current branch name. Git ref names cannot contain ASCII control characters (`git check-ref-format`, rule 4), so echoing the name cannot inject terminal escape sequences. The value comes from local git, not from the network.
- **Repository anchoring.** The check and every git command run in the repository that contains the scripts (Decision 7). Without that, the check could pass on one repository while the samconfig of another is changed and the commit lands in the first.
- **Disclosure.** The issue is a public feature request with no exploitable weakness. No special handling.

### 4.2 Software engineering

- **Shared helper in `cli/lib/gitops.py`:**
  - `REQUIRED_BRANCH = "main"` (module constant).
  - `Git.get_repo_root() -> Path`: the parent of `cli/`, from `Path(__file__)`.
  - `Git.get_current_branch() -> Optional[str]`: runs `git branch --show-current` with `cwd=` the repository root. Returns the branch name, or `None` for detached HEAD (empty output). Raises a small `GitBranchError` with a reason when the directory is not a repository (`CalledProcessError`) or `git` is missing (`FileNotFoundError`). `git branch --show-current` needs git 2.22 or later. `update.py` already depends on it, so the requirement is not new.
  - `Git.exit_if_not_on_required_branch(headless: bool = False) -> None`: returns when on `main`. Otherwise logs with `Log.error`, prints the banner (interactive) or `Error:` lines to standard error (headless), and exits with status 1.
  - The existing `Git` methods pass `cwd=Git.get_repo_root()` to every `subprocess.run`.
- **Call sites.** Immediately after argument parsing and any existing name check, before anything else:
  - `config.py` `main()` after `:3422`, before routing, so skeleton, headless, and interactive modes are all covered. `headless=args.headless`. Skeleton mode is interactive (it prompts for a template), so it gets the banner.
  - `deploy.py` `main()` after `:1563`, `headless=args.headless`. When `config.py --headless --deploy` starts `deploy.py --headless`, both check; the second check is harmless.
  - `delete.py` `main()` after `:699`, before the caution banner.
  - `update.py` `main()` before `GitOperationsManager` and `UpdateManager` are constructed and outside the `try/finally`, because `finally: return success` would swallow the exit. `headless=args.headless`.
  - `import.py`, `create_repo.py`, `report_pipelines_managed_arns_param.py` `main()` right after `parse_args`. These have no `--headless` flag, so they use the banner.
  - `-h` still works on any branch, because argparse exits before the check.
- **`update.py` branch flow.** Remove `confirm_branch`, the branch create and checkout code, `cleanup`, and the `original_branch` and `target_branch` attributes. Remove `GitOperationsManager.get_current_branch` in favor of the shared helper. `pull_changes` and `push_changes` pass `cwd=Git.get_repo_root()`. `push_changes` pushes with `git push origin main`, using `REQUIRED_BRANCH`. The `-h` epilog and `docs/SCRIPT-GUIDE.md` `update.py` section are updated.
- **Interactive banner.** Based on the issue, with the current branch shown:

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

  Each paragraph is wrapped separately with `Strings.break_lines`, which splits on spaces only, so embedded newlines must not be passed to it. Lines are styled with `Colorize.error`. The borders use `Colorize.divider("*", fg=Colorize.ERROR)`. For detached HEAD the "Current branch" line reads `Current branch: (detached HEAD)`. When the directory is not a git repository or `git` is not installed, the first line is `CANNOT DETERMINE THE GIT BRANCH!`, followed by the reason and the instruction to run the scripts from a clone of the organization's SAM config repository with `main` checked out.
- **Headless output.** The same sentences as plain `Error:` lines on standard error, with no ANSI codes and no borders. Nothing is written to standard output. For detached HEAD the text says to check out `main` (for example `git checkout main` after a CI checkout step).
- **Tests.** New `tests/test_branch_check.py`:
  - Unit tests for `get_current_branch` with `subprocess.run` mocked: `main`, another name, empty output (detached), `CalledProcessError` (not a repository), `FileNotFoundError` (no git). Assert the call passes `cwd=` the repository root.
  - Unit tests for `exit_if_not_on_required_branch`: returns on `main`; exits 1 for every other case; interactive output contains the `*` borders and the required sentences; headless output goes to standard error, starts with `Error:`, and has no ANSI codes; nothing is written to standard output in headless mode.
  - Unit tests that every existing `Git` method passes `cwd=` the repository root.
  - Flow tests per script: `main()` exits 1 on a non-`main` branch before `AWSSessionManager`, `Git.prompt_git_pull`, `Git.headless_git_pull`, `ConfigManager`, `TemplateDeployer`, `StackDestroyer`, `UpdateManager`, `ConfigImporter`, the repository creator, `PipelineReporter`, and file creation are called. `update.py` exits with status 1.
  - A `tests/conftest.py` autouse fixture that patches the check to pass by default, so existing tests do not depend on which branch the maintainer has checked out. Tests of the check itself opt out of the fixture.
  - Removing the `update.py` branch prompt breaks no existing tests.
- **Docs and release.**
  - `docs/SCRIPT-GUIDE.md`: a short "Run scripts on the main branch" section near the top that states the rule, says it applies to this SAM config repository (not application repositories), lists the states that stop a run, gives the `master` rename steps, and tells agents not to create, check out, or commit to other branches. Update the `update.py` section. Remove the two stale pull/push notes (`:9`, `:136`).
  - `AGENTS-FOR-END-USE.md`: add to "AI SHOULD NOT" that agents must not create, check out, or commit to any branch other than `main`.
  - `AGENTS.md` (development): add to "Script Requirements" that every script calls `Git.exit_if_not_on_required_branch` right after argument parsing. No "no branches" rule here, because development of this template uses `dev`.
  - Each script's `-h` epilog: one line stating the script must run on the `main` branch.
  - `CHANGELOG.md` `v0.0.23 (unreleased)`: entries per touched file, linking this spec and #13. They state that organizations whose config repository uses another default branch (for example `master`) must rename it to `main` before updating, and ask admins of existing installs to add the agent rule to their own `AGENTS.md`.
  - All code and doc changes stay in `cli/` and `docs/`, so `update.py` delivers them. `AGENTS-FOR-END-USE.md` reaches new installs only.

### 4.3 Cloud engineering

- **Topology.** No AWS resources, templates, IAM, or pipelines change. The check runs locally before any AWS call, so blocked runs skip the SSO login and make no API calls.
- **CI and automation.** Headless users (agents, CodeBuild, GitHub Actions) are the most likely to run on a detached HEAD, since CI checkouts are often detached. Today the headless `git commit` succeeds in that state but the bare `git push` fails because no branch is checked out (`cli/lib/gitops.py:93-102`), and the run exits with an error after the deploy. Blocking at startup moves the failure before the deploy. The headless error says how to fix it.
- **Stage behavior.** All stages (test, beta, prod) are configured from the same repository and the same `main` branch. The `stage_id` argument is unrelated to git branches in this repository, but users may confuse them because application repositories do map stages to branches (`README.md:151`). The banner and docs say "this SAM config repository" to keep the two apart.
- **Rollout.** Organizations pull the change through `update.py`. If an organization's config repository is on `master`, every script, including `update.py`, stops after the update. The fix is a branch rename (`git branch -m master main` plus changing the remote's default branch), stated in the CHANGELOG entry and `docs/SCRIPT-GUIDE.md`. Rolling back with `update.py` is also blocked in that state. The admin can instead restore the previous `cli/` from git history.
- **Observability.** Each block is logged with `Log.error` to `cli/logs/`, matching other script failures.

## 5. Gaps and observations

- **Developer workflow.** This template is developed on `dev`. Maintainers running scripts by hand from a `dev` checkout are blocked. Automated tests use the fixture in 4.2. Manual testing happens in a clone on `main`.
- **Repository anchoring side effect.** Anchoring `git add .` to the repository root means a run from `cli/` now stages changes across the whole repository, not only under `cli/`. That is the intended behavior. Untracked files outside the git-ignored directories are staged too, as they already are when running from the root.
- **`config.py` deploy prompt.** After configuration, `config.py` offers to run `./cli/deploy.py ...` through `os.system` (`cli/config.py:2158-2159`, `:3577-3580`). The relative path still depends on the working directory. Not changed by this spec (Note S6).
- **Local `main` behind or ahead of the remote.** Out of scope. The existing `git pull` prompt handles staleness.
- **Uncommitted changes on a side branch.** When the user switches to `main`, git carries uncommitted changes over or refuses the checkout. The banner tells the user to switch branches; it does not try to do it. Moving work from the side branch to `main` is the user's or the admin's job.
- **`VERSION` values.** The values in Decision 9 assume no other change bumps these files before this spec is implemented. If one does, apply the same level (MINOR) to the version current at implementation time, with the implementation date.

## 6. Proposed approach

1. **Shared check in `cli/lib/gitops.py`.** Add `REQUIRED_BRANCH = "main"`, `Git.get_repo_root()`, `Git.get_current_branch()`, a `GitBranchError` exception, and `Git.exit_if_not_on_required_branch(headless=False)`. The check fails closed on every state other than "on `main`": another branch, detached HEAD, not a git repository, `git` missing, or a `git` error. Interactive output is the red `*`-bordered, wrapped banner in 4.2. Headless output is the same sentences as `Error:` lines on standard error with no ANSI codes. Exit status 1. No bypass.
2. **Anchor git to the script's repository.** Every `subprocess.run` in the `Git` class, and the remaining git calls in `update.py`, pass `cwd=Git.get_repo_root()`.
3. **Call the check from all seven scripts** (`config.py`, `deploy.py`, `delete.py`, `update.py`, `import.py`, `create_repo.py`, `report_pipelines_managed_arns_param.py`) right after argument parsing and any name check, before any login, prompt, git command, or file access. Scripts with `--headless` pass `headless=args.headless`. In `update.py` the call sits before `GitOperationsManager` and `UpdateManager` are constructed and outside the `try/finally`.
4. **Remove `update.py` branch switching.** Delete `confirm_branch`, branch creation and checkout, `cleanup`, `original_branch`, `target_branch`, and the local `get_current_branch`. Push with `git push origin main`.
5. **Docs.** `docs/SCRIPT-GUIDE.md` main-branch section and updated `update.py` section, with the stale pull/push notes removed. One line in each script's `-h` epilog. The "no other branches" rule in `AGENTS-FOR-END-USE.md`. The script requirement in development `AGENTS.md`. CHANGELOG entries under `v0.0.23 (unreleased)` with the `master` rename note and the request to admins of existing installs to add the agent rule to their `AGENTS.md`.
6. **Tests.** `tests/test_branch_check.py` (unit and per-script flow tests) and a `tests/conftest.py` autouse fixture, as in 4.2.
7. **Versions.** MINOR bump for every touched file, per Decision 9.
8. **Order.** Implement after `0-0-23-config-py-validate-prefix-and-project-id` merges.

Alternatives considered and rejected:

- **Auto-checkout `main` instead of stopping.** It can carry uncommitted changes across branches or fail mid-run, and the issue asks for a stop.
- **Check only before git commit and push.** By then the user has already logged in, answered prompts, and possibly deployed from the wrong configuration.
- **Required branch from `defaults/settings.json` or from the remote's `origin/HEAD`.** A setting in the repository can be changed on the side branch to pass the check. `origin/HEAD` needs a remote and is not always set locally.
- **A wrapper or git hook.** Hooks are not versioned with the clone, and the scripts would still run unchecked.
- **An environment variable bypass for maintainers.** Agents that read the code would find and use it.

## 7. Related improvements

| Item | Class | Rationale | Effort | Risk |
|------|-------|-----------|--------|------|
| R1. Anchor all `Git` helper commands and `update.py` git calls to the script's repository (`cwd=`) | Include (Decision 7) | Without it the check and the commit can target different repositories. Also fixes `git add .` staging only a subdirectory when run from `cli/`. | S | Low |
| R2. Run the `update.py` check outside its `try/finally` | Include | `finally: return success` swallows `SystemExit`, so the check would otherwise not stop the run. | S | Low |
| R3. Remove stale "scripts do not yet pull/push" notes in `docs/SCRIPT-GUIDE.md:9` and `:136` | Include | The same paragraphs are edited for this change, and the notes contradict the new text. | S | Low |
| S1. Admin guide for enforcing a single branch on the host (CodeCommit IAM deny with `codecommit:References`; GitHub rulesets) | Spin off, [#20](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/20) (Decision 10) | The script check is a guardrail. Host-side rules are the real control. Separate docs work. | M | Low |
| S2. `update.py` always exits 0 (`finally: return success`; `main()` return ignored) | Spin off, [#19](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/19) (Decision 10) | Affects every `update.py` failure, not just this check. Headless callers cannot detect a failed update. This spec only makes the branch check exit 1. | S | Low |
| S3. `update.py` logs in to AWS before any confirmation (`:67`, `:877`) | Note | The branch check now runs before it, so a blocked run no longer logs in. Login before the "type UPDATE" prompt otherwise stays. | - | - |
| S4. `Colorize.box_text` calls `split('\n', width)`, using width as `maxsplit` (`cli/lib/tools.py:435`) | Note | Harmless below 80 lines. Not used by this change. | - | - |
| S5. `cli/lib/test_gh_utils_*.py` ship to end users inside `cli/` | Note | Unrelated to this issue. Worth a look when tests are reorganized. | - | - |
| S6. `config.py` runs `./cli/deploy.py` by a relative path through `os.system` (`cli/config.py:2158-2159`, `:3577-3580`) | Note | Still depends on the working directory after R1. The `--profile` part of the same command was already spun off by the name-validation spec. | - | - |

## 8. Risks and mitigations

| Risk | Mitigation |
|------|------------|
| Organizations whose config repository uses `master` are fully blocked after updating, including `update.py`. | Accepted with Decision 6. The CHANGELOG entry and `docs/SCRIPT-GUIDE.md` give the rename steps. |
| Maintainers on the `dev` branch of this template repo cannot run scripts by hand. | Accepted with Decision 5. Tests use the autouse fixture. Manual tests run from a clone on `main`. |
| CI jobs on a detached HEAD start failing at startup. | They already failed at the push, after deploying. The headless error names the fix (`git checkout main`). |
| Existing tests start depending on the checked-out branch. | `tests/conftest.py` autouse fixture patches the check; check tests opt out. |
| The check in `update.py` is swallowed by `finally: return success`. | Call it before the `try`; a flow test asserts exit status 1. |
| Anchoring `git add .` to the repository root stages more files when a user runs from `cli/`. | Intended: the samconfig changes live outside `cli/`. Matches the behavior when run from the root, which is the documented usage. |
| Existing installs keep an `AGENTS.md` without the new rule. | The scripts enforce the rule regardless. The CHANGELOG asks admins to add it. |
| Users confuse config-repo branches with application stage branches. | Banner and docs say "this SAM config repository". |
| Merge conflicts with the in-flight name-validation spec at the same `main()` lines. | Implement after `0-0-23-config-py-validate-prefix-and-project-id` merges. |

## 9. Locked decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 (Q1) | All seven CLI scripts get the check: `config.py`, `deploy.py`, `delete.py`, `update.py`, `import.py`, `create_repo.py`, `report_pipelines_managed_arns_param.py`. | Matches the issue. One uniform rule is easier for people and agents to follow, and the cost is one call plus a test per script. |
| 2 (Q2) | Remove `update.py`'s branch switching. `update.py` requires `main` and pushes to `main`. | The only option consistent with "one branch", and it removes code. |
| 3 (Q3) | Fail closed when the branch cannot be determined: detached HEAD, not a git repository, `git` missing, or a `git` error. Each case has its own message and fix. | The repository is the source of truth. Running outside a clone already loses every change, and a headless push already fails on a detached HEAD. |
| 4 (Q4) | Interactive runs show the red `*`-bordered banner. Headless runs write the same sentences as plain `Error:` lines on standard error, with nothing on standard output. | Matches the existing headless conventions from v0.0.17, spec 0-0-22, and the name-validation spec. |
| 5 (Q5) | No bypass of any kind. Tests patch the check; manual testing uses a clone on `main`. | A guardrail with a switch next to it protects little. |
| 6 (Q6) | The required branch is hardcoded as `REQUIRED_BRANCH = "main"` in `gitops.py`. The CHANGELOG tells admins to rename other default branches before updating. | Matches the issue, leaves no setting to tamper with, and `create_repo.py` already standardizes on `main` (`cli/lib/gh_utils.py:470`). |
| 7 (Q7) | The check and all existing `Git` helper commands, plus `update.py`'s remaining git calls, run with `cwd=` the repository that contains `cli/`. | Makes the check apply to the same repository the scripts change. A few `cwd=` arguments. |
| 8 (Q8) | The agent rule goes in `AGENTS-FOR-END-USE.md` and `docs/SCRIPT-GUIDE.md`. A CHANGELOG line asks admins of existing installs to add it to their `AGENTS.md`. Development `AGENTS.md` gets only the script requirement. `update.py` does not edit `AGENTS.md`. | Keeps `update.py` limited to `cli/` and `docs/`. The scripts enforce the rule regardless of what an agent reads. |
| 9 (Q9) | MINOR bump for every touched file: `config.py` `v0.3.0`, `deploy.py` `v0.3.0`, `delete.py` `v0.1.0`, `update.py` `v0.2.0`, `import.py` `v0.2.0`, `create_repo.py` `v0.3.0`, `report_pipelines_managed_arns_param.py` `v0.1.0`, `gitops.py` `v0.1.0`, each dated on the day of implementation. | A blocking check is more than a fix, and every file is pre-1.0. Avoids a `v1.0.0` for `update.py` caused by removing a prompt. |
| 10 (Spin-offs) | S1 (admin guide for host-side single-branch enforcement) and S2 (`update.py` always exits 0) become separate issues: S1 is [#20](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/20), S2 is [#19](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/19), both created 2026-12-21. | Both are valuable and separable from this change. |

## 10. Open questions and recommendations

No open questions.
