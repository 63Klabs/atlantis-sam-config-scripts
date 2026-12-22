# Implementation Plan

## Overview

Anchor the log directory in `cli/lib/logger.py` to the repository root instead of the current directory ([issue #26](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/26)). `logger.py` gains `REPO_ROOT` and `DEFAULT_LOG_DIR`, and `ScriptLogger.setup()` resolves `log_dir` against them. The root `.gitignore` widens `cli/logs` to `**/cli/logs/`. Requirements are in [requirements.md](requirements.md), and the design, exact code, and changelog text are in [design.md](design.md).

**Order of work:** confirm the starting state, change `logger.py`, add its tests, change `.gitignore`, checkpoint, update `CHANGELOG.md`, then run the runtime verification and the final checkpoint.

**Test conventions:**
- Run tests with `source .ve/bin/activate && python -m pytest ...`.
- New test file: `tests/test_logger_log_dir.py`. No existing test file changes (requirement 4.5).
- Tests use no AWS, network, or git commands (requirement 4.1). Importing `Git` from `lib.gitops` is allowed, because `Git.get_repo_root()` only resolves a path.
- Running tests rewrites log files under `cli/logs/`. Ignore them when reviewing `git diff`.
- Do not run any script beyond `-h`, contact AWS, or push (requirement 6.3).

**Files that may change (requirement 5.5):** `cli/lib/logger.py`, `.gitignore`, `CHANGELOG.md`, `tests/test_logger_log_dir.py`, and the spec files. No script under `cli/` and no other module in `cli/lib/` changes (requirement 2.5).

## Tasks

- [x] 1. Confirm the starting state
  - Run `git status --short -- cli tests .gitignore CHANGELOG.md`. Report unrelated uncommitted changes and do not overwrite them.
  - Record today's date (`date +%F`) and the current `VERSION` of `cli/lib/logger.py`. The design expects `v0.1.0/2025-02-28`. If sibling work has changed it, apply the PATCH-bump rule in task 2.1 to the actual version.
  - Confirm `.gitignore` line 27 is `cli/logs` and that `git ls-files --eol .gitignore` prints `i/crlf w/crlf`.
  - Read `cli/lib/logger.py` (`ScriptLogger.setup`, `_add_handlers`, `Log`) and `Git.get_repo_root()` in `cli/lib/gitops.py`. Confirm they still match design.md. If sibling work has moved them, adapt the tasks without changing the required behavior.
  - Confirm none of the seven scripts passes `log_dir` to `ScriptLogger.setup()` (for example `grep -n "ScriptLogger.setup" cli/*.py`).
  - Record `test -e cli/cli && echo present || echo absent` and save `git status --porcelain` to `/tmp/status-before.txt` for task 5.
  - Run the baseline: `source .ve/bin/activate && python -m pytest -q`. Record the passing count.
  - No code is changed in this task.
  - _Requirements: 2.5, 3.2, 4.5, 5.1_

- [x] 2. Anchor the log directory in `cli/lib/logger.py`
  - [x] 2.1 Update the header and module docstring
    - Set `VERSION` to `v0.1.1/<today>`. If task 1 found a different current version, apply a PATCH bump to it. If its embedded date already matches today, leave the marker unchanged.
    - Replace the module docstring with the one in design.md. It states that logs go to `<repository root>/cli/logs/script-<name>.log` by default regardless of the current directory. Keep the usage example as it is.
    - _Requirements: 5.1, 5.2_
  - [x] 2.2 Add the import and the module constants
    - Extend the `typing` import with `Union`. Make no other import change. `logger.py` must not import `lib.gitops` or `Git`.
    - After the imports and before `class ScriptLogger`, add `REPO_ROOT = Path(__file__).resolve().parents[2]` and `DEFAULT_LOG_DIR = REPO_ROOT / "cli" / "logs"` with the comment from design.md (why the anchor is duplicated and which test keeps the two equal).
    - _Requirements: 1.1, 1.7_
  - [x] 2.3 Change `ScriptLogger.setup()`
    - Change the signature to `setup(cls, script_name: str, log_dir: Optional[Union[str, Path]] = None) -> logging.Logger`.
    - Inside the `if cls._instance is None:` block, pick the directory as in design.md: `None` uses `DEFAULT_LOG_DIR`; an absolute `Path(log_dir)` is used as given; a relative one becomes `REPO_ROOT / log_path`. Do not call `resolve()`, `expanduser()`, or `expandvars()` on it.
    - Keep `mkdir(parents=True, exist_ok=True)`, the singleton check, `logging.getLogger(script_name)`, `setLevel(logging.INFO)`, the `if not logger.handlers` guard, and the `_add_handlers` call unchanged. Let `OSError` from `mkdir` propagate as today.
    - Replace the docstring with the Google-style docstring in design.md (Args with the three `log_dir` cases and the no-expansion note, Returns, Raises naming `OSError`, and Example).
    - Do not edit `_add_handlers`, `get_logger`, `Log`, `ConsoleAndLog`, `log_info`, `log_warn`, or `log_error`. Do not add a class docstring.
    - _Requirements: 1.2 to 1.6, 1.8, 2.1 to 2.4, 5.3_
  - [x] 2.4 Quick check
    - Run `source .ve/bin/activate && python -c "import sys; sys.path.insert(0, 'cli'); import lib.logger as m; print(m.REPO_ROOT, m.DEFAULT_LOG_DIR)"` from the repository root and confirm both paths are absolute and point at this checkout.
    - Run `python -m pytest -q` and confirm the baseline from task 1 still passes.
    - _Requirements: 1.1, 4.5_

- [x] 3. Add `tests/test_logger_log_dir.py`
  - [x] 3.1 Add the imports, fixture, and helper
    - Use the imports in design.md: `logging`, `shutil`, `uuid`, `pathlib.Path`, `pytest`, `Git` from `lib.gitops`, and `DEFAULT_LOG_DIR`, `REPO_ROOT`, `Log`, `ScriptLogger` from `lib.logger`. Rely on `tests/conftest.py` for `sys.path`.
    - Add the `fresh_logger` fixture with the docstring and behavior in design.md: save `ScriptLogger._instance` and set it to `None`; yield a helper with `new_name(label)` (returns `test-logdir-<label>-<8 hex>` and records it) and `register_dir(path)`; in a `try`/`finally` teardown, remove then close every handler on `logging.getLogger(name)` and `logging.getLogger(f"{name}_file_only")`, delete `DEFAULT_LOG_DIR / f"script-{name}.log"` with `unlink(missing_ok=True)`, remove registered directories with `shutil.rmtree(path, ignore_errors=True)`, and restore the saved `_instance`.
    - Add `_file_handler(logger)`, which returns the first `logging.FileHandler` in `logger.handlers`.
    - _Requirements: 4.1, 4.3, 4.4_
  - [x] 3.2 Add the test cases
    - Add each test from the design's test case table with its setup and assertions:
      - `test_default_dir_from_cli_directory`: `monkeypatch.chdir(REPO_ROOT / "cli")`; the log path is `DEFAULT_LOG_DIR / f"script-{name}.log"`, the file exists, and `REPO_ROOT / "cli" / "cli" / "logs"` does not exist (assertion message names the stray directory).
      - `test_default_dir_from_outside_repository`: `monkeypatch.chdir(tmp_path)`; guard that `REPO_ROOT` is not a parent of `tmp_path.resolve()`; the log path is the default file; `tmp_path` is empty.
      - `test_absolute_log_dir_used_as_given`: parametrized over `str` and `Path` for `tmp_path / "abs-logs"`; the log path is under that directory; no `script-{name}.log` exists under `DEFAULT_LOG_DIR`.
      - `test_relative_log_dir_resolves_under_repo_root`: `monkeypatch.chdir(tmp_path)`; `relative = f"cli/logs/test-relative-{uuid.uuid4().hex[:8]}"`, registered for removal before `setup()`; the log path is `REPO_ROOT / relative / f"script-{name}.log"`; `tmp_path` is empty.
      - `test_file_only_log_uses_main_log_file`: `setup(name, tmp_path)`, then `Log.info(marker)`; the `<name>_file_only` logger has one `FileHandler` with the main logger's `baseFilename`; the marker is in the file. Close the handlers or flush before reading if needed.
      - `test_default_dir_matches_git_repo_root`: `DEFAULT_LOG_DIR == Git.get_repo_root() / "cli" / "logs"` and `(REPO_ROOT / "cli" / "lib" / "logger.py").is_file()`.
      - `test_logger_imports_only_standard_library`: parse `logger.py` with `ast`; the top-level module names from `import` and `from ... import` statements are a subset of `{"logging", "sys", "pathlib", "typing"}`.
    - Give each test a one-line docstring stating what it checks.
    - _Requirements: 1.3 to 1.8, 4.2, 4.3, 4.4_
  - [x] 3.3 Prove the tests catch the bug
    - Temporarily change the relative and default branches of `setup()` back to `Path(log_dir or "cli/logs")` (cwd-relative), run `python -m pytest tests/test_logger_log_dir.py -q`, and confirm the two default-directory tests and the relative test fail. Remove any `cli/cli/` or `tmp_path` leftovers this creates.
    - Restore the task 2.3 code and confirm `git diff cli/lib/logger.py` shows only the intended changes.
    - Run the new file and confirm all its tests pass.
    - _Requirements: 4.2_

- [x] 4. Widen the root `.gitignore` pattern
  - Replace line 27 `cli/logs` with `**/cli/logs/`, keeping CRLF. Use the byte-safe `sed` command from design.md, run at the repository root.
  - Confirm `git diff --stat .gitignore` shows one line changed, `cat -A .gitignore | grep -n 'cli/logs'` shows `**/cli/logs/^M$`, and the comment block on lines 24 to 26 is unchanged.
  - Check the pattern with `git check-ignore --no-index -v` on `cli/logs/x.log`, `cli/cli/logs/x.log`, and `samconfigs/acme/cli/logs/x.log` (all ignored), and on `samconfigs/acme/logs/x.toml` and `cli/lib/logger.py` (not ignored). The paths need not exist.
  - Do not add `cli/.gitignore`. Do not change `cli/update.py` or `.github/workflows/deploy-to-s3.yml`.
  - _Requirements: 3.1 to 3.4_

- [x] 5. Checkpoint behavior
  - Run the two suite commands from design.md ("Suite runs"): `python -m pytest` at the repository root and `(cd cli && python -m pytest ../tests)`. Both pass with the baseline count from task 1 plus the new tests.
  - Save `git status --porcelain` to `/tmp/status-after.txt` and diff it with `/tmp/status-before.txt` from task 1. The only new entries are the files this spec changes. No file outside requirement 5.5 appears.
  - Confirm `cli/cli/` does not exist.
  - Review `git diff`. Code changes are limited to `cli/lib/logger.py`, `.gitignore`, and the new test file. No script and no other `cli/lib/` module changed.
  - Ensure all tests pass, ask the user if questions arise.
  - _Requirements: 1.6, 2.5, 4.5, 4.6, 5.5_

- [x] 6. Update `CHANGELOG.md`
  - Under `## v0.0.23 (unreleased)`, add the `Library: logger.py v0.1.1` entry with its admin action note from design.md at the end of the `### Fixed` list, after the `Script: update.py v0.2.1` entry. Use the final version from task 2.1.
  - Add the `.gitignore` entry from design.md at the end of the `### Changed` list, after the `defaults/pipeline/sample.defaults.json` entry.
  - Keep LF line endings. Do not edit existing changelog text.
  - Confirm both entries link this spec and address #26, and that the `Fixed` entry states every point in requirement 5.4 (all seven scripts, relative `log_dir`, the first `update.py` run, the `find`, `git ls-files`, `git rm -r --cached`, and `.gitignore` steps).
  - Follow `.kiro/steering/changelog-convention.md` and the neighboring entry format.
  - _Requirements: 5.4_

- [x] 7. Runtime verification
  - Run the commands in design.md ("Verification") with `.ve` active, and record the output:
    - `./config.py -h` from `cli/` and `<root>/cli/config.py -h` from a `mktemp -d` directory both exit 0, and the size of `cli/logs/script-config.log` is unchanged.
    - `cli/cli/` does not exist, and the temporary directory is empty.
    - The probe prints `<root>/cli/logs/script-config.log` from `cli/` and from the temporary directory, and the temporary directory is still empty afterwards. Remove it with `rmdir`.
    - At the repository root, `find . -path ./cli/logs -prune -o -type d -path '*/cli/logs' -print` and `git ls-files -- '*/cli/logs/*'` print nothing.
  - If `cli/logs/script-config.log` does not exist before the first run, record that and compare sizes from after the first `-h` run instead.
  - Do not run any script beyond `-h`, contact AWS, or push.
  - _Requirements: 6.1 to 6.3_

- [x] 8. Final checkpoint
  - Run `source .ve/bin/activate && python -m pytest -q`. All tests pass.
  - Confirm the changed files are `cli/lib/logger.py`, `.gitignore`, `CHANGELOG.md`, `tests/test_logger_log_dir.py`, and the spec files. `docs/SCRIPT-GUIDE.md`, `README.md`, `AGENTS.md`, `AGENTS-FOR-END-USE.md`, the seven scripts, and other `cli/lib/` modules are unchanged.
  - Confirm the `VERSION` marker in `logger.py` and the changelog entry agree.
  - Confirm the `setup()` docstring matches the implementation: parameter names, the three `log_dir` cases, the return value, and `OSError`.
  - Confirm `.gitignore` still has CRLF line endings and `CHANGELOG.md` still has LF.
  - Ensure all tests pass, ask the user if questions arise.
  - _Requirements: 2.5, 3.2, 5.1 to 5.5_
