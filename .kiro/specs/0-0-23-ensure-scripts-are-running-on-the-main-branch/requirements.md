# Requirements: Ensure Scripts Are Running on the Main Branch

## Introduction

The organization's SAM config repository is the single source of truth for what is deployed. No CLI script checks which branch it runs on, so a user or an agent can create a branch, configure and deploy from it, and leave `main` out of sync with the deployed stacks. `update.py` even offers to check out or create another branch and pushes the update there. [Issue #13](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/13) asks every script to stop with a clear, red, bordered error when it is not on `main`. The decisions behind these requirements are locked in [PLAN.md](PLAN.md).

The feature adds one branch check to `cli/lib/gitops.py`. All seven CLI scripts call it right after argument parsing, before any prompt, AWS login, git command, or file access. The check fails closed: any state other than "on `main`" stops the run with exit status 1. Git commands run in the repository that contains the scripts. `update.py` loses its branch-switching prompt. Documentation and `AGENTS-FOR-END-USE.md` state the rule for people and agents.

## Terminology

- **CLI scripts** - the seven scripts in `cli/`: `config.py`, `deploy.py`, `delete.py`, `update.py`, `import.py`, `create_repo.py`, and `report_pipelines_managed_arns_param.py`.
- **Required branch** - the branch name `main`, defined once as `REQUIRED_BRANCH` in `cli/lib/gitops.py` (PLAN.md Decision 6).
- **Repository root** - the parent directory of the `cli/` directory that contains `cli/lib/gitops.py`, computed from `Path(__file__).resolve()`. This is the same directory the scripts already use to build paths to `samconfigs/`, `defaults/`, and `local-init/`.
- **Branch check** - the method `Git.exit_if_not_on_required_branch(headless=False)` defined in section 3.
- **Blocked state** - any of: a branch other than the required branch is checked out; HEAD is detached; the repository root is not inside a git working tree; the `git` executable is not found; or `git` exits with a non-zero status when asked for the current branch (PLAN.md Decision 3).
- **Headless mode** - a run of `config.py`, `deploy.py`, or `update.py` with `--headless`. All other runs, including `config.py --skeleton` and `--skeleton-verbose`, are interactive.
- **Banner** - the interactive error output defined in 3.4 and 3.5.

---

## Requirements

### 1. Required branch and repository root

1.1 The system SHALL define the module-level constant `REQUIRED_BRANCH = "main"` in `cli/lib/gitops.py`. The required branch SHALL NOT be read from `defaults/settings.json`, defaults files, arguments, environment variables, or the git remote (PLAN.md Decision 6)

1.2 The system SHALL provide a static method `Git.get_repo_root()` that returns the repository root as a `pathlib.Path`. It SHALL perform no I/O beyond resolving the path of `cli/lib/gitops.py`

1.3 The system SHALL NOT provide any flag, option, environment variable, setting, or file whose presence skips or weakens the branch check (PLAN.md Decision 5)

### 2. Reading the current branch

2.1 The system SHALL provide a static method `Git.get_current_branch()` that runs `git branch --show-current` with `cwd` set to the repository root, `capture_output=True`, `text=True`, and `check=True`

2.2 WHEN the command succeeds with non-empty output THEN the method SHALL return the output with surrounding whitespace removed

2.3 WHEN the command succeeds with empty output (detached HEAD) THEN the method SHALL return `None`

2.4 IF the command raises `subprocess.CalledProcessError` THEN the method SHALL raise `GitBranchError` with the reason `not_repository`. IF the command raises `FileNotFoundError` THEN the method SHALL raise `GitBranchError` with the reason `git_not_found`. The original exception SHALL be chained (`raise ... from e`)

2.5 The system SHALL define `GitBranchError(Exception)` in `cli/lib/gitops.py` with a `reason` attribute holding one of `not_repository` or `git_not_found`, and a `detail` attribute holding the git standard error text (empty for `git_not_found`)

2.6 The method SHALL NOT print, prompt, call `sys.exit`, or change any git state

### 3. Branch check and exit

3.1 The system SHALL provide a static method `Git.exit_if_not_on_required_branch(headless: bool = False) -> None`. WHEN `Git.get_current_branch()` returns the required branch THEN the method SHALL return without output and without logging at `ERROR` level

3.2 WHEN the repository is in any blocked state THEN the method SHALL write one `Log.error` entry that names the state (the current branch name, `detached HEAD`, `not a git repository`, or `git not found`), SHALL write a second `Log.error` entry with `GitBranchError.detail` when it is non-empty, and SHALL then produce the output in 3.4 to 3.7 and exit with status 1

3.3 The method SHALL make the blocked-state decision only from the result of `Git.get_current_branch()`. It SHALL NOT fetch, pull, check out, or contact the remote

3.4 IF the state is a named branch other than the required branch or a detached HEAD THEN the banner SHALL contain, in order, these paragraphs, separated by blank lines:
- `CANNOT RUN SCRIPTS ON BRANCHES OTHER THAN MAIN!`
- `Scripts MUST run from the 'main' branch of this SAM config repository.` followed on the next line by `Current branch: <name>`, where `<name>` is the branch name, or `(detached HEAD)` for a detached HEAD
- `There should be only one branch: 'main'`
- For a named branch: `Please switch to the main branch before continuing, and have an account administrator delete the extra branch.` For a detached HEAD: `Please check out the main branch before continuing, for example with: git checkout main`

3.5 IF the state is `not_repository` or `git_not_found` THEN the banner SHALL contain, in order, these paragraphs, separated by blank lines:
- `CANNOT DETERMINE THE GIT BRANCH!`
- For `not_repository`: `This directory is not a git repository, or git could not read it.` For `git_not_found`: `The git command was not found. Install git and make sure it is on your PATH.`
- `Scripts MUST run from a clone of your organization's SAM config repository with the 'main' branch checked out.`

3.6 WHEN `headless` is `False` THEN the method SHALL write to standard output with `click.echo`: a blank line; a border line from `Colorize.divider("*", fg=Colorize.ERROR)`; each banner paragraph wrapped with `Strings.break_lines` and styled with `Colorize.error`, with blank lines between paragraphs; a closing border line from the same divider call; and a blank line. Each paragraph SHALL be passed to `Strings.break_lines` on its own, so that no string passed to it contains a newline. It SHALL then call `sys.exit(1)`

3.7 WHEN `headless` is `True` THEN the method SHALL write nothing to standard output and SHALL call `sys.exit` with a string made of one line per banner paragraph line, each prefixed with `Error: `, with no blank lines, no borders, and no ANSI escape codes. `sys.exit` with a string prints it to standard error and exits with status 1 (PLAN.md Decision 4)

3.8 The banner and headless text SHALL NOT include `GitBranchError.detail`. The detail is written to the log only

### 4. Git commands run in the repository root

4.1 Every `subprocess.run` call in `Git.prompt_git_pull`, `Git.git_commit_and_push`, `Git.headless_git_pull`, and `Git.headless_git_commit_and_push` SHALL pass `cwd=Git.get_repo_root()`. Their other arguments, messages, prompts, and exit behavior SHALL stay unchanged (PLAN.md Decision 7)

4.2 Every remaining `git` call in `cli/update.py` (`git pull` in `pull_changes`; `git status --porcelain`, `git add .`, `git commit`, and `git push` in `push_changes`) SHALL pass `cwd=Git.get_repo_root()`

4.3 The git commands in `cli/lib/gh_utils.py` and `cli/create_repo.py` that run in temporary clones SHALL stay unchanged

### 5. Call sites

5.1 Each CLI script SHALL import `Git` from `lib.gitops` and SHALL call the branch check in `main()` after `parse_args()` (so `-h` and argument errors work on any branch) and before: any `Log.info` of `sys.argv`; any banner or header output; any prompt; construction of `AWSSessionManager` or of any class that constructs it; any `git` command; and any read or write of a file other than the log

5.2 `config.py` `main()` SHALL call `Git.exit_if_not_on_required_branch(headless=args.headless)` immediately after `Utils.exit_on_name_argument_errors(...)` and before routing to skeleton, headless, or interactive mode. Skeleton mode SHALL get the banner. `validate_mode_flags` and the name check SHALL keep running first

5.3 `deploy.py` `main()` SHALL call `Git.exit_if_not_on_required_branch(headless=args.headless)` immediately after `Utils.exit_on_name_argument_errors(...)` and before the git pull

5.4 `delete.py` `main()` SHALL call `Git.exit_if_not_on_required_branch()` immediately after `Utils.exit_on_name_argument_errors(...)` and before the `Destroyer` header and caution banner

5.5 `update.py` `main()` SHALL call `Git.exit_if_not_on_required_branch(headless=args.headless)` immediately after `parse_args()`, before `GitOperationsManager` and `UpdateManager` are constructed, and outside the `try`/`finally` block, so the exit is not swallowed by `finally: return success`. A blocked `update.py` run SHALL exit with status 1

5.6 `import.py`, `create_repo.py`, and `report_pipelines_managed_arns_param.py` `main()` SHALL call `Git.exit_if_not_on_required_branch()` immediately after `parse_args()`. In `report_pipelines_managed_arns_param.py`, where `parse_args()` is inside a `try`/`except Exception` block, the call SHALL follow `parse_args()` inside that block; `SystemExit` is not caught by `except Exception`

5.7 WHEN `config.py --headless --deploy` starts `deploy.py --headless` THEN both scripts SHALL run the branch check. No change to the `deploy.py` invocation is required

### 6. update.py branch handling

6.1 `update.py` SHALL NOT ask whether to continue on the current branch, SHALL NOT check out a branch, SHALL NOT create a branch, and SHALL NOT switch branches after the update (PLAN.md Decision 2)

6.2 The system SHALL remove `GitOperationsManager.confirm_branch`, `GitOperationsManager.cleanup`, `GitOperationsManager.get_current_branch`, the `original_branch` and `target_branch` attributes, and the calls to `confirm_branch()` and `cleanup()` from `main()`

6.3 `push_changes` SHALL push with `git push origin <REQUIRED_BRANCH>`

6.4 The rest of the `update.py` flow (`confirm_update`, `pull_changes`, download, `final_confirm_update`, `update_from_zip`, `push_changes`, temporary zip removal) SHALL keep its prompts, messages, headless defaults, and order

### 7. Unchanged behavior

7.1 WHEN the repository root is a git working tree with the required branch checked out THEN the output, prompts, generated files, git commit messages, and exit codes of every CLI script SHALL be identical to the output before this change, except for the `update.py` changes in section 6 and the `-h` epilog lines in 9.4

7.2 The CLI scripts SHALL CONTINUE TO accept the same arguments and options. The system SHALL NOT add a flag or option

7.3 The name argument check from spec `0-0-23-config-py-validate-prefix-and-project-id` SHALL CONTINUE TO run before the branch check, with the same messages and exit status

7.4 `update.py` SHALL CONTINUE TO exit with status 0 in the cases it does today. Fixing that is [#19](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/19)

---

## Testing Requirements

8.1 Tests SHALL run on Linux under the existing pytest and Hypothesis setup (`cli/requirements-test.txt`) and SHALL NOT require AWS, network access, or a particular branch of this repository. Git SHALL be mocked through `subprocess.run`, except in 8.9

8.2 A new `tests/conftest.py` SHALL provide an autouse fixture that patches `Git.exit_if_not_on_required_branch` to return `None`, so existing and new tests pass on any branch. Tests that exercise the real method SHALL opt out with a pytest marker (for example `@pytest.mark.real_branch_check`) registered in the same file

8.3 Unit tests for `Git.get_current_branch` in `tests/test_branch_check.py` SHALL cover: output `main\n` returns `main`; another branch name returns that name; empty output returns `None`; `CalledProcessError` raises `GitBranchError` with reason `not_repository` and the stderr as detail; `FileNotFoundError` raises `GitBranchError` with reason `git_not_found`; the command and `cwd` equal `['git', 'branch', '--show-current']` and `Git.get_repo_root()` (section 2)

8.4 Unit tests for `Git.exit_if_not_on_required_branch` SHALL cover, for both `headless=False` and `headless=True`: the required branch returns without output; a named other branch, a detached HEAD, `not_repository`, and `git_not_found` each exit with status 1 and log at `ERROR` level. Interactive cases SHALL assert the `*` border lines and each paragraph from 3.4 or 3.5 in the output. Headless cases SHALL assert that standard output is empty, that every line of the exit message starts with `Error: `, and that the message contains no `\x1b` character (section 3)

8.5 A test SHALL assert that `GitBranchError.detail` appears in the log and not in the banner or headless text (3.8)

8.6 Flow tests SHALL assert, for each CLI script, that `main()` exits with status 1 on a blocked state before: `AWSSessionManager` is constructed; `Git.prompt_git_pull`, `Git.headless_git_pull`, or any other `subprocess.run` git call happens; and the script's main class (`ConfigManager`, `TemplateDeployer`, `StackDestroyer`, `UpdateManager`, `ConfigImporter`, `RepositoryCreator`, `PipelineReporter`) is constructed. For `config.py` the test SHALL cover interactive, `--skeleton`, and `--headless` modes, and SHALL assert that `local-init/` is not created. For `update.py` the test SHALL assert exit status 1 (section 5)

8.7 Flow tests SHALL assert that an invalid name argument still exits with the name message before the branch check is called, for `config.py`, `deploy.py`, and `delete.py` (7.3)

8.8 Unit tests SHALL assert that each method listed in 4.1 passes `cwd=Git.get_repo_root()` to every `subprocess.run` call. Tests for `update.py` SHALL assert that `pull_changes` and `push_changes` pass the same `cwd`, that `push_changes` pushes `origin main`, and that `GitOperationsManager` has no `confirm_branch` or `cleanup` attribute (sections 4 and 6)

8.9 One test MAY create a temporary git repository with `git init -b main` and a second branch, and exercise `get_current_branch` against it by patching `Git.get_repo_root()`. It SHALL be skipped when `git` is not installed

8.10 All existing tests SHALL continue to pass (750 tests in `tests/` and `cli/lib/` pass at `b73bf7e`), except that the exact-call assertions in `tests/test_gitops_headless.py` SHALL gain `cwd=Git.get_repo_root()` (or an equivalent matcher), because requirement 4.1 adds that keyword. Only the expected `cwd` keyword SHALL be added. The other expected arguments and assertions SHALL stay as they are

---

## Version and Documentation Requirements

9.1 On the implementation date the `VERSION` markers SHALL be set per PLAN.md Decision 9 and `.kiro/steering/ascs-cli-script-versioning.md`:
- `cli/config.py` `v0.2.1/2026-12-19` to `v0.3.0/<date>`
- `cli/deploy.py` `v0.2.1/2026-12-19` to `v0.3.0/<date>`
- `cli/delete.py` `v0.0.4/2026-12-19` to `v0.1.0/<date>`
- `cli/update.py` `v0.1.5/2025-06-10` to `v0.2.0/<date>`
- `cli/import.py` `v0.1.0/2025-03-30` to `v0.2.0/<date>`
- `cli/create_repo.py` `v0.2.6/2026-11-15` to `v0.3.0/<date>`
- `cli/report_pipelines_managed_arns_param.py` `v0.0.1/2025-08-08` to `v0.1.0/<date>`
- `cli/lib/gitops.py` `v0.0.2/2025-08-26` to `v0.1.0/<date>`

IF another change has bumped one of these files before implementation THEN that file SHALL get a MINOR bump from its current version. IF a file's embedded date already matches the implementation date THEN its marker SHALL stay unchanged

9.2 `CHANGELOG.md` SHALL gain entries under `## v0.0.23 (unreleased)` that link this spec and address [#13](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/13), one per touched script and one for `cli/lib/gitops.py`, with versions matching the `VERSION` markers. They SHALL state: every CLI script stops with exit status 1 unless the SAM config repository has `main` checked out, including on a detached HEAD, outside a git repository, or without git; headless runs write the error to standard error; git commands now run in the repository that contains `cli/`; `update.py` no longer offers to switch or create branches and pushes to `main`; organizations whose config repository uses another default branch (for example `master`) must rename it to `main` before running `update.py`, with the steps; and admins of existing installs should add the agent rule from 9.5 to their own `AGENTS.md`, because `update.py` does not update that file. The `gitops.py` entry SHALL list `REQUIRED_BRANCH`, `GitBranchError`, `Git.get_repo_root()`, `Git.get_current_branch()`, and `Git.exit_if_not_on_required_branch()`. Existing changelog text SHALL NOT be edited

9.3 `docs/SCRIPT-GUIDE.md` SHALL:
- gain a "Run scripts on the main branch" section before the `create_repo.py` section that states the rule, says it applies to the SAM config repository and not to application repositories, lists the blocked states and how to fix each, gives the steps to rename a `master` branch to `main`, and states that agents must not create, check out, or commit to any branch other than `main`
- update the `update.py` section to say that it runs on `main` only and pushes to `main`
- remove the stale notes at the top of the guide and in the `update.py` section that say the scripts do not yet pull and push (PLAN.md R3)

9.4 The `-h` epilog of each CLI script SHALL gain one line stating that the script must run on the `main` branch of the SAM config repository. In `config.py` the line SHALL go under the existing `Notes:` heading

9.5 `AGENTS-FOR-END-USE.md` SHALL gain an entry under "AI **SHOULD NOT**" stating that agents must not create branches, check out a branch other than `main`, or commit to any branch other than `main`, and that the scripts stop on any other branch (PLAN.md Decision 8)

9.6 Development `AGENTS.md` SHALL gain an entry under "Script Requirements" stating that every script calls `Git.exit_if_not_on_required_branch()` right after argument parsing. It SHALL NOT gain a rule against branches, because development of this template uses `dev`

9.7 New Python code SHALL carry Google-style docstrings with Args, Returns, Raises, and Example per `.kiro/steering/documentation-standards-python.md`, and SHALL follow `naming-conventions-python` and `naming-conventions-common`. The `REQUIRED_BRANCH` comment SHALL say why the branch is fixed and not configurable

9.8 `README.md` SHALL NOT change unless a usage statement in it becomes inaccurate. All code and user documentation changes SHALL stay inside `cli/` and `docs/`, so `update.py` delivers them. The other changed files SHALL be `AGENTS-FOR-END-USE.md`, `AGENTS.md`, `CHANGELOG.md`, and files under `tests/`

---

## Verification Requirements

10.1 Before release, the maintainer SHALL, in a scratch clone of a SAM config repository with `main` and a second branch, run `./cli/config.py pipeline acme myapp test` and `./cli/deploy.py pipeline acme myapp test` on the second branch and confirm each shows the banner, exits 1, and asks for no AWS login

10.2 Before release, the maintainer SHALL run `./cli/deploy.py pipeline acme myapp test --headless` on the second branch and confirm standard output is empty, standard error holds `Error:` lines, and the exit status is 1

10.3 Before release, the maintainer SHALL run `./cli/update.py --dryrun` on the second branch and confirm it exits 1 before any prompt, and on `main` confirm it no longer asks "Continue with current branch?"

10.4 Before release, the maintainer SHALL run one script from a directory outside the clone (for example `/path/to/clone/cli/config.py ...` from the home directory) with `main` checked out and confirm the branch check passes and any git pull acts on the clone

10.5 The implementing agent SHALL NOT create branches in, push to, or deploy from a real SAM config repository for these checks without the maintainer's go-ahead

---

## Additions beyond PLAN.md

These were decided while writing the requirements. They can be vetoed before design starts.

| # | Addition | Why |
|---|----------|-----|
| R1 | A detached HEAD gets its own closing sentence with `git checkout main` instead of "have an administrator delete the extra branch" (3.4) | There is no extra branch to delete, and CI users need the concrete command. |
| R2 | Git's standard error is logged but not shown (2.5, 3.2, 3.8) | It helps diagnose cases such as git's "dubious ownership" error, and keeping it out of the banner keeps the banner text fixed and free of unchecked text. |
| R3 | Any non-zero exit from `git branch --show-current` is treated as `not_repository` (2.4) | Git uses status 128 for several causes. Parsing its messages would be fragile, and the logged detail shows the real cause. |
| R4 | The branch check runs before `Log.info(sys.argv)` and the script headers (5.1) | The rule is "before any output or side effect". A blocked run still logs through 3.2. |
| R5 | A pytest marker opts tests out of the autouse fixture (8.2) | Keeps existing tests independent of the maintainer's branch without patching each one. |

---

## Out of Scope

- Exit status of `update.py` in general ([#19](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/19))
- Admin guide for host-side single-branch enforcement ([#20](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/20))
- Checking whether local `main` is behind or ahead of the remote
- Moving work from a side branch to `main`, or deleting branches
- `config.py` running `./cli/deploy.py` by a relative path through `os.system` (PLAN.md S6, note only)
- Having `update.py` edit an installed `AGENTS.md`
- Changes to `cli/lib/gh_utils.py`, `cli/lib/tools.py`, and other `cli/lib/` modules beyond `gitops.py`

<!-- spec-it-safe:reviewed v1
Requirements already hardened by Specification Hardening Engine, as hashes of their text.
A re-run hardens only requirements whose hash is missing here.
5341ab1ec2a4 2ee51f7f82f0 8fc650075b91 98e566da2f72 561d5ba77e75 9ff2e8dd363f ae5b645e0896 8fd7f78d06db
0e09465a7978 156ceb2df4c2 c38e0115fdfb 7546372462ac 0841adca1e11 67caf9066a50 3605c905f7f0 c567cf05396b
79edfd2a1711 edb246e4c540 ccc73cf53d7e c40e58eadc1b 3b8c84abd902 3d11c3f13971 11ef0fe290d2 c3a416a9256b
218dde607511 8dd25e956254 7e7a17389380 aa324bcf2104 7218b0ab98d7
-->
