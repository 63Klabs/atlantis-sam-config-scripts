# lib/logger.py: log directory is relative to the current directory

> **Status**: Locked (2026-12-22)
> **Issue**: [ISSUE.md](ISSUE.md) (GitHub #26)
> **Reviewed against**: `dev` at `2d99f85` on 2026-12-22 (the issue was written against `a05a0da`; `logger.py` has not changed since `807e782`, 2025-04-29)

## 1. Summary

`ScriptLogger.setup()` resolves its default `log_dir="cli/logs"` against the current working directory. Every CLI script calls it at import time without a `log_dir`, so running any script (even with `-h`) from a directory other than the repository root creates `<cwd>/cli/logs/` and writes the log there. Inside the repository those stray directories are not covered by `.gitignore` and get committed. This already happened in this repository, and the stray logs shipped in the v0.0.19 to v0.0.22 releases.

The fix anchors the log directory to the repository root, which is derived from the logger module's own location. The default becomes `<repo root>/cli/logs`, and a relative `log_dir` resolves against the repository root, the same way `samconfigs/`, `defaults/`, `local-init/`, and `Git.get_repo_root()` are already anchored. The root `.gitignore` pattern widens from `cli/logs` to `**/cli/logs/`. `logger.py` gets a `VERSION` bump. New tests cover runs from `cli/` and from outside the repository. The CHANGELOG gets an admin action note for removing stray log directories.

## 2. Assessment of the issue

| # | Claim | Verdict | Evidence |
|---|-------|---------|----------|
| 1 | `setup()` defaults to `log_dir="cli/logs"` and resolves it with `Path(log_dir)`, relative to the current directory | Confirmed | `cli/lib/logger.py:38`, `cli/lib/logger.py:49-50` |
| 2 | All seven scripts call `ScriptLogger.setup('<name>')` without a `log_dir` | Confirmed. The call is at module level, so it runs on import, before argument parsing and before the branch check | `cli/config.py:44`, `cli/create_repo.py:43`, `cli/delete.py:34`, `cli/deploy.py:230`, `cli/import.py:31`, `cli/report_pipelines_managed_arns_param.py:28`, `cli/update.py:36` |
| 3 | Running from another directory creates `<cwd>/cli/logs/` | Confirmed by reproduction: importing `lib.logger` with cwd set to a temp directory and calling `setup('repro')` created `<tmp>/cli/logs/script-repro.log` | Read-only probe in `mktemp -d`, removed afterwards |
| 4 | Running from `cli/` writes to `cli/cli/logs/`, which `.gitignore` does not ignore | Confirmed. `git check-ignore` matches `cli/logs/x.log` on `.gitignore:27` and reports `cli/cli/logs/x.log` as not ignored. A pattern with an inner slash is anchored to the `.gitignore` directory | `.gitignore:27` |
| 5 | `cli/cli/logs/*.log` were committed in `0fa1fdb`, `9bc6131`, `cdc4c46` and removed in the #19 work | Confirmed, with one addition: `11767eb` added the 10 lines of content to `script-create_repo.log` (the other files are empty). All three were deleted in `2d99f85` | `git log -- cli/cli/logs`, `git show --stat <commit> -- cli/cli/logs` |
| 6 | Running pytest from `cli/` writes `cli/cli/logs/script-update.log` | Confirmed by mechanism (not run, to keep the tree clean). Tests import `cli/update.py`, whose module-level `setup('update')` uses the cwd | `tests/test_update_exit_status.py:30`, `cli/update.py:36` |
| 7 | Possible fix: `Path(__file__).resolve().parent.parent / "logs"` or relative to `Git.get_repo_root()` | First option is viable. The second creates a circular import: `gitops.py` imports `Log` from `logger.py` | `cli/lib/gitops.py:22`, `cli/lib/gitops.py:87` |
| 8 | `.gitignore` is not delivered by `update.py` | Confirmed. `update.py` only writes under `docs/` and `cli/`. New installs get the root `.gitignore` from the release zip | `cli/update.py:43`, `.github/workflows/deploy-to-s3.yml` (`zip -r release.zip cli/* defaults/* docs/* README.md AGENTS.md .gitignore`) |
| 9 | Related to #23 (`update.py` extracts relative to the cwd) | Confirmed same class of bug: `dest_path = os.path.join(target_dir, relative_path)` is cwd-relative. Out of scope here | `cli/update.py:576-579` |

Not in the issue, found during review:

- **The stray logs shipped in four releases.** Tags `v0.0.19` (`c809e2f`), `v0.0.20` (`480e089`), `v0.0.21` (`b189708`), and `v0.0.22` (`050dae4`) contain `cli/cli/logs/script-create_repo.log` and `script-deploy.log` (`v0.0.22` also `script-config.log`). The release workflow zips `cli/*`, so new installs from those zips received `cli/cli/logs/`. `update.py` skips `.log` files (`cli/update.py:626-636`), so updates did not deliver them. The content is test output with placeholder names (`o/r`, `boom`); no account IDs, ARNs, or secrets.
- **Stray directories can land anywhere in the repository**, not only `cli/cli/logs/`. Running from `samconfigs/acme/` creates `samconfigs/acme/cli/logs/`.
- **Every other repository path is already anchored to the script location**: `script_dir.parent / SAMCONFIG_DIR` etc. (`cli/config.py:2461-2492`, `cli/deploy.py:914`, `cli/deploy.py:928`, `cli/delete.py:85-90`) and `Git.get_repo_root()` (`cli/lib/gitops.py:87`). Logs are the only outlier.
- **`.gitignore` uses CRLF line endings** (checked with `cat -A`). Edits must keep them.

The `**/cli/logs/` pattern and the admin `find` command were checked in a throwaway git repository: `cli/logs/`, `cli/cli/logs/`, and `samconfigs/acme/cli/logs/` were ignored, and `samconfigs/acme/logs/samconfig.toml` and `cli/lib/logger.py` were not. The `find` command listed only the two stray directories. No item needs runtime verification beyond the tests in Section 6.

## 3. Current state

- `ScriptLogger` is a process-wide singleton (`cli/lib/logger.py:30-60`). The first `setup()` call fixes the log path; later calls return the existing logger and ignore their arguments. `logging.getLogger(script_name)` handlers also persist for the process.
- `Log` (file only) copies the main logger's `FileHandler.baseFilename` (`cli/lib/logger.py:99-106`), so it follows whatever path `setup()` chose. `baseFilename` is already absolute (the `logging` module applies `os.path.abspath`), so only the directory choice needs fixing.
- `logger.py` has not changed since the scripts moved to `cli/` in `807e782` (2025-04-29). The `"cli/logs"` default dates from that rename and assumed scripts run from the repository root, which `README.md` and `AGENTS.md` examples (`./cli/config.py ...`) also assume. Nothing in the history indicates the cwd-relative behavior is intentional.
- `docs/SCRIPT-GUIDE.md:25` tells users to "look in `cli/logs/`". After the fix that is true from any directory.
- No test covers `logger.py`. Tests that import scripts write to the real `cli/logs/` (ignored at the root).

## 4. Review

### 4.1 Security

- Logs record stack names, S3 URIs, template paths, error text, and sometimes ARNs and account IDs (for example `cli/config.py:1588`, `cli/config.py:2371`). Stray logs committed to an organization's SAM config repository expose this to everyone with repository access. Severity is low: the repository is internal to the organization and holds the same identifiers in samconfig files.
- The four published releases contain only test output with placeholder values. No disclosure handling is needed, and the spec directory can stay public.
- `log_dir` comes from code, not from user input, so there is no path traversal concern. Anchoring relative values to the repository root (Decision 4) does not add one: callers are the scripts in this repository. Failure behavior is unchanged: an unwritable log directory still raises at import.
- The `.gitignore` pattern `**/cli/logs/` (Decision 5) does not hide samconfigs. A broad `**/logs/` would have ignored `samconfigs/<prefix>/logs/` for a project named `logs`, which `NAME_ARGUMENT_PATTERN` allows.

### 4.2 Software engineering

- Fit: derive the repository root with `Path(__file__).resolve().parents[2]`, matching `Git.get_repo_root()` (`cli/lib/gitops.py:87`). `resolve()` follows symlinks the same way `gitops.py` does.
- Interface: the default changes from the string `"cli/logs"` to `None`, and `log_dir` accepts `str` or `Path`. A relative `log_dir` now resolves against the repository root instead of the cwd (Decision 4). No caller passes `log_dir` today, so this changes no existing behavior beyond the fix itself.
- Path edge cases for an explicit `log_dir`: `~` is not expanded (same as today). On Windows a drive-relative value such as `C:logs` is treated by `pathlib` as rooted on that drive when joined. Neither is used by any caller; the docstring states that relative values are joined to the repository root.
- Compatibility: backward compatible, PATCH bump of `cli/lib/logger.py` `VERSION` from `v0.1.0/2025-02-28` to `v0.1.1/2026-12-22` (per `.kiro/steering/ascs-cli-script-versioning.md`). Scripts are not edited, so their `VERSION`s stay.
- Upgrade path: `update.py` imports the old `logger.py` before it replaces it, so the first update run still uses the old behavior. Later runs use the fix. Same caveat as the #19 entry.
- Testability: tests must reset `ScriptLogger._instance` and remove the handlers they add to `logging.getLogger(<name>)`, or run in a subprocess. Without that, the singleton leaks into other tests.
- Docs: update the module docstring example and the `setup()` docstring (`Args:` and an example). `docs/SCRIPT-GUIDE.md:25` needs no change. Add CHANGELOG entries (Section 6, step 4).

### 4.3 Cloud engineering

- No AWS resources, IAM, or templates are involved. The change is local file I/O.
- Release packaging: `.github/workflows/deploy-to-s3.yml` zips `cli/*` and `.gitignore` from a fresh checkout. With `2d99f85` the stray logs are untracked, so the next release will not contain them, and the new `.gitignore` pattern ships to new installs. No workflow change is needed.
- Rollback: reverting `logger.py` restores cwd-relative logs, and reverting `.gitignore` restores the narrower pattern. No data migration.

## 5. Gaps and observations

- Existing installs do not receive the root `.gitignore` change through `update.py`. The CHANGELOG action note (Decision 6) covers it with a manual edit.
- Tests that import scripts keep writing to the real `cli/logs/`, now from any cwd. This is ignored and was dropped from scope (Decision 7).
- Existing test files to keep passing: the whole `tests/` suite and `cli/lib/test_gh_utils_*.py`. None references `log_dir` or `cli/logs`.

## 6. Proposed approach

1. **`cli/lib/logger.py`**
   - Add module-level constants for the repository root and the default directory: `REPO_ROOT = Path(__file__).resolve().parents[2]` and `DEFAULT_LOG_DIR = REPO_ROOT / "cli" / "logs"`.
   - Change the signature to `setup(cls, script_name: str, log_dir: Optional[Union[str, Path]] = None)`.
     - `None`: use `DEFAULT_LOG_DIR`.
     - Absolute path: use it as given.
     - Relative path: use `REPO_ROOT / log_dir`.
   - Keep `mkdir(parents=True, exist_ok=True)`, handler setup, and singleton behavior unchanged.
   - Do not import `lib.gitops` (circular import).
   - Update the module docstring example and the `setup()` docstring to state the three cases. Bump `VERSION` to `v0.1.1/2026-12-22`.
2. **Tests** in a new `tests/test_logger_log_dir.py` (pytest, matching the existing suite):
   - With cwd set to `cli/`, `setup()` writes to `<repo root>/cli/logs/script-<name>.log` and creates no `cli/cli/logs/`.
   - With cwd set to a temporary directory outside the repository, `setup()` writes to `<repo root>/cli/logs/` and creates nothing under the temporary directory.
   - An absolute `log_dir` (a `tmp_path`) is used as given.
   - A relative `log_dir` resolves under the repository root regardless of the cwd. Use a unique, throwaway relative name and remove the created directory afterwards.
   - `Log` writes to the same file as the main logger.
   - Each test uses a unique script name, resets `ScriptLogger._instance`, and closes and removes the handlers it added. Tests that write under the repository delete their files and directories afterwards.
   - Run the full suite from the repository root and from `cli/`. Afterwards `git status` shows no new files and `cli/cli/` does not exist.
3. **Root `.gitignore`**: replace the line `cli/logs` (`.gitignore:27`) with `**/cli/logs/`. Keep the comment block above it and the file's CRLF line endings. Confirm with `git check-ignore --no-index` that `cli/logs/x.log`, `cli/cli/logs/x.log`, and `samconfigs/acme/cli/logs/x.log` are ignored and `samconfigs/acme/logs/x.toml` is not.
4. **CHANGELOG** (v0.0.23 unreleased):
   - `Fixed`: `Library: logger.py v0.1.1`, addresses #26. Logs always go to `<repo root>/cli/logs/` regardless of the current directory, for all seven scripts. A relative `log_dir` now resolves against the repository root. The first `update.py` run that installs the fix still runs the old code.
   - `Changed`: `.gitignore`, `cli/logs` widened to `**/cli/logs/`, with the existing suffix "(This will only affect new installs, not updates from the update.py script)".
   - Admin action note under the `Fixed` entry, covering installs that ran scripts from a directory other than the repository root and new installs from the v0.0.19 to v0.0.22 release zips:
     - Find stray directories: `find . -path ./cli/logs -prune -o -type d -path '*/cli/logs' -print`
     - Find tracked stray logs: `git ls-files -- '*/cli/logs/*'`
     - Remove them from the index (`git rm -r --cached <dir>`), delete the directories, and commit.
     - In the root `.gitignore`, replace `cli/logs` with `**/cli/logs/`.

Alternatives considered:

| Alternative | Why not chosen |
|-------------|----------------|
| Anchor via `Git.get_repo_root()` | Circular import (`gitops.py` imports `logger.py`) |
| Pass `log_dir=script_dir / "logs"` from each of the seven scripts | Seven edits and seven `VERSION` bumps for a library default; new scripts would repeat the bug |
| `os.chdir()` to the repository root at script start | Changes the cwd for every relative path the user typed (for example `--source` paths); larger blast radius |
| Keep a relative `log_dir` cwd-relative | A future caller passing `"logs"` would reintroduce the bug (Q1, option A) |
| `**/logs/` in `.gitignore` | Would ignore a `samconfigs/<prefix>/logs/` project directory |
| Ship `cli/.gitignore` through `update.py` | Covers only stray dirs under `cli/` and needs a release workflow change (Q2, option C) |

## 7. Related improvements

| Item | Class | Rationale | Effort | Risk |
|------|-------|-----------|--------|------|
| Widen the root `.gitignore` pattern to `**/cli/logs/` | Include (Decision 5) | Protects existing stray dirs and old code still in use; safe for samconfig directories | S | S |
| CHANGELOG admin action note for stray `cli/logs/` dirs | Include (Decision 6) | Stray dirs exist in installs that ran from other directories and in v0.0.19 to v0.0.22 new installs | S | S |
| Redirect test logging to a temp directory | Dropped (Decision 7) | Test output in the ignored `cli/logs/` is acceptable | - | - |
| `update.py` extracts relative to the cwd | Note only | Already tracked as #23 | - | - |
| `setup()` runs at import, before `-h` and the branch check | Note only | With the fix it only writes inside the repository's ignored `cli/logs/`; moving it would touch all seven scripts | M | M |

## 8. Risks and mitigations

| Risk | Mitigation |
|------|------------|
| A test leaves the singleton or handlers set and breaks unrelated tests | Reset `_instance`, close and remove handlers in a fixture; run the full suite in both cwds |
| Tests leave files or directories under the repository | Unique names and cleanup in the fixture; check `git status` after the run |
| The `.gitignore` edit changes line endings or drops the comment block | Keep CRLF and the comments; review the diff |
| Existing installs keep the narrow `cli/logs` pattern | Admin action note in the CHANGELOG (Decision 6) |
| The first `update.py` run after release still writes cwd-relative logs | State it in the CHANGELOG entry, as #19 did |
| A read-only checkout makes `mkdir` fail at import | Unchanged from today; no new failure mode |

## 9. Locked decisions

| # | Decision | Rationale |
|---|----------|-----------|
| D1 | Derive the repository root with `Path(__file__).resolve()` in `logger.py`, not `Git.get_repo_root()` | Avoids the circular import and matches the anchor used by `gitops.py` and the scripts |
| D2 | Keep the `log_dir` parameter; default becomes `None` | The issue asks to keep it; no caller passes it, so the change is backward compatible |
| D3 | PATCH bump of `logger.py` to `v0.1.1/2026-12-22`; no script `VERSION` changes | Bug fix with no breaking interface change; scripts are not edited |
| D4 (Q1: B) | A relative `log_dir` resolves against the repository root; an absolute one is used as given | Log placement must not depend on the cwd, matching every other repository path in the scripts |
| D5 (Q2: B) | Replace `cli/logs` with `**/cli/logs/` in the root `.gitignore`; no `cli/.gitignore` | One-line change that covers every stray location and is safe for samconfig directories; existing installs are covered by D6 |
| D6 (Q3: A) | Add a CHANGELOG admin action note to find, untrack, and delete stray `cli/logs` directories and to update the root `.gitignore` | Stray logs shipped in four releases and may hold real account and stack details in installs that ran from `cli/` |
| D7 (Q4: C) | Drop redirecting test logging; no spin-off issue | Test output lands in the ignored `cli/logs/`, which is acceptable |

## 10. Open questions and recommendations

No open questions.
