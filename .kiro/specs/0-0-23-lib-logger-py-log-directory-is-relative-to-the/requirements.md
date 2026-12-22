# Requirements: Log Directory Anchored to the Repository Root

## Introduction

`ScriptLogger.setup()` in `cli/lib/logger.py` defaults to `log_dir="cli/logs"` and resolves it with `Path(log_dir)`, so the log directory is relative to the current working directory. All seven CLI scripts call `ScriptLogger.setup('<name>')` at import time without a `log_dir`. Running any script, even with `-h`, from a directory other than the repository root creates `<cwd>/cli/logs/` and writes the log there. The root `.gitignore` ignores `cli/logs` only at the repository root, so stray directories inside the repository (for example `cli/cli/logs/`) are not ignored and get committed. This already happened, and the stray logs shipped in the v0.0.19 to v0.0.22 release zips. [Issue #26](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/26) asks for logs to always go to `<repo root>/cli/logs/`. The decisions behind these requirements are locked in [PLAN.md](PLAN.md).

The fix derives the repository root from the logger module's own location, the same anchor `Git.get_repo_root()` uses. The default log directory becomes `<repo root>/cli/logs`, and a relative `log_dir` resolves against the repository root. The root `.gitignore` pattern widens from `cli/logs` to `**/cli/logs/`. The CHANGELOG gets an admin action note for removing stray log directories from existing installs.

## Terminology

- **Repository root** - the parent of the `cli/` directory that contains `cli/lib/logger.py`, computed as `Path(__file__).resolve().parents[2]` in `logger.py`. In an install this is the organization's SAM config repository.
- **Default log directory** - `<repository root>/cli/logs`.
- **Stray log directory** - any directory whose path ends in `cli/logs` other than the default log directory, for example `cli/cli/logs/` or `samconfigs/acme/cli/logs/`.
- **The seven scripts** - `cli/config.py`, `cli/create_repo.py`, `cli/delete.py`, `cli/deploy.py`, `cli/import.py`, `cli/report_pipelines_managed_arns_param.py`, and `cli/update.py`.

---

## Requirements

### 1. Log directory resolution

1.1 `cli/lib/logger.py` SHALL define two module-level constants: `REPO_ROOT = Path(__file__).resolve().parents[2]` and `DEFAULT_LOG_DIR = REPO_ROOT / "cli" / "logs"` (PLAN.md D1)

1.2 `ScriptLogger.setup` SHALL have the signature `setup(cls, script_name: str, log_dir: Optional[Union[str, Path]] = None) -> logging.Logger` (PLAN.md D2)

1.3 WHEN `log_dir` is `None` THEN `setup` SHALL use `DEFAULT_LOG_DIR`

1.4 WHEN `log_dir` is an absolute path THEN `setup` SHALL use it as given

1.5 WHEN `log_dir` is a relative path THEN `setup` SHALL use `REPO_ROOT / log_dir` (PLAN.md D4)

1.6 The directory `setup` selects SHALL NOT depend on the current working directory. A run of any of the seven scripts from the repository root, from `cli/`, from any other directory inside the repository, or from a directory outside the repository SHALL write its log to `<repository root>/cli/logs/script-<name>.log` and SHALL create no directory relative to the current working directory

1.7 `logger.py` SHALL NOT import `lib.gitops` or `Git`, directly or indirectly. `gitops.py` imports `Log` from `logger.py`, so the import would be circular (PLAN.md D1)

1.8 `Log` SHALL CONTINUE TO copy the main logger's `FileHandler.baseFilename`, so file-only messages go to the same file as the main logger

### 2. Unchanged behavior

2.1 `setup` SHALL CONTINUE TO create the selected directory with `mkdir(parents=True, exist_ok=True)`. IF the directory cannot be created THEN the exception SHALL CONTINUE TO propagate, as today

2.2 The singleton behavior SHALL stay: the first `setup` call in a process fixes the log path, and later calls return the existing logger and ignore their arguments

2.3 The log file name (`script-<name>.log`), the file and console handlers, their levels, their formats, and the console stream (standard output) SHALL stay as they are

2.4 `ConsoleAndLog`, `Log`, `log_info`, `log_warn`, and `log_error` SHALL keep their signatures and behavior

2.5 None of the seven scripts and no module in `cli/lib/` other than `logger.py` SHALL change. The scripts SHALL CONTINUE TO call `ScriptLogger.setup('<name>')` without a `log_dir`

### 3. Root `.gitignore`

3.1 The line `cli/logs` in the root `.gitignore` SHALL be replaced with `**/cli/logs/` (PLAN.md D5)

3.2 The comment block above the line and every other line SHALL stay unchanged. The file SHALL keep its CRLF line endings, including on the changed line

3.3 With the new pattern, `git check-ignore --no-index` SHALL report `cli/logs/x.log`, `cli/cli/logs/x.log`, and `samconfigs/acme/cli/logs/x.log` as ignored, and SHALL NOT report `samconfigs/acme/logs/x.toml` or `cli/lib/logger.py` as ignored

3.4 No `cli/.gitignore` SHALL be added, and `update.py` and the release workflow (`.github/workflows/deploy-to-s3.yml`) SHALL NOT change

---

## Testing Requirements

4.1 Tests SHALL be in a new file `tests/test_logger_log_dir.py`, SHALL run under the existing pytest setup (`cli/requirements-test.txt`), and SHALL NOT use AWS, the network, or git commands

4.2 The tests SHALL cover:
- With the current directory set to `cli/`, `setup()` writes to `<repository root>/cli/logs/script-<name>.log`, and `cli/cli/logs/` does not exist afterwards.
- With the current directory set to a temporary directory outside the repository, `setup()` writes to `<repository root>/cli/logs/script-<name>.log`, and the temporary directory is still empty afterwards.
- An absolute `log_dir` (under `tmp_path`) is used as given.
- A relative `log_dir` resolves under the repository root while the current directory is set elsewhere. The test SHALL use a unique, throwaway relative name and SHALL remove the created directory afterwards.
- `Log.info` writes to the same file as the main logger.
- `DEFAULT_LOG_DIR` equals `Git.get_repo_root() / "cli" / "logs"` (A2).

4.3 Each test SHALL use a unique script name. A fixture SHALL save `ScriptLogger._instance` before the test and restore the saved value afterwards, and SHALL close and remove every handler the test added to `logging.getLogger(<name>)` and `logging.getLogger(<name>_file_only)` (A1)

4.4 Tests that change the current directory SHALL restore it (for example with `monkeypatch.chdir`). Tests that write under the repository SHALL delete the files and directories they created

4.5 All existing tests in `tests/` and `cli/lib/test_gh_utils_*.py` SHALL continue to pass without changes to their assertions

4.6 The full suite SHALL pass when run from the repository root (`python -m pytest`) and from `cli/` (`python -m pytest ../tests`). After both runs, `git status --porcelain` SHALL list no file that was not listed before the runs, and `cli/cli/` SHALL NOT exist

---

## Version and Documentation Requirements

5.1 On the implementation date, `cli/lib/logger.py` `VERSION` SHALL change from `v0.1.0/2025-02-28` to `v0.1.1/<date>` (PLAN.md D3, which expects `v0.1.1/2026-12-22`). IF the embedded date already matches the implementation date THEN the marker SHALL stay unchanged. No script `VERSION` SHALL change

5.2 The module docstring of `logger.py` SHALL state that logs are written to `<repository root>/cli/logs/` by default, regardless of the current directory, and its usage example SHALL stay valid

5.3 The `setup` docstring SHALL be Google-style per `.kiro/steering/documentation-standards-python.md`, with `Args`, `Returns`, `Raises`, and an `Example`. `Args` SHALL state the three `log_dir` cases from 1.3 to 1.5, and that a relative value is joined to the repository root without expanding `~`. `Raises` SHALL name the `OSError` from 2.1. New code SHALL follow `naming-conventions-python` and `naming-conventions-common`

5.4 `CHANGELOG.md` SHALL gain these entries under `## v0.0.23 (unreleased)`, each linking this spec and addressing [#26](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/26). Existing changelog text SHALL NOT be edited:
- `Fixed`: `Library: logger.py v0.1.1`. It SHALL state that logs from all seven scripts always go to `<repository root>/cli/logs/` regardless of the current directory, that a relative `log_dir` now resolves against the repository root, and that the first `update.py` run that installs the fix still runs the old code.
- An admin action note under the `Fixed` entry (PLAN.md D6), for installs that ran scripts from a directory other than the repository root and for new installs from the v0.0.19 to v0.0.22 release zips. It SHALL give these steps in a `bash` code block or list:
  - Find stray log directories: `find . -path ./cli/logs -prune -o -type d -path '*/cli/logs' -print`
  - Find tracked stray logs: `git ls-files -- '*/cli/logs/*'`
  - Remove them from the index with `git rm -r --cached <dir>`, delete the directories, and commit.
  - In the root `.gitignore`, replace `cli/logs` with `**/cli/logs/`.
- `Changed`: `.gitignore`, `cli/logs` widened to `**/cli/logs/`, ending with "(This will only affect new installs, not updates from the update.py script)".

5.5 The changed files SHALL be `cli/lib/logger.py`, `.gitignore`, `CHANGELOG.md`, and `tests/test_logger_log_dir.py`. `docs/SCRIPT-GUIDE.md`, `README.md`, `AGENTS.md`, and `AGENTS-FOR-END-USE.md` SHALL NOT change

---

## Verification Requirements

6.1 After the change, the implementing agent SHALL run `./config.py -h` from `cli/` and `<repository root>/cli/config.py -h` from a temporary directory outside the repository, and SHALL confirm all of the following:
- Both runs exit with status 0, and the size of `<repository root>/cli/logs/script-config.log` is the same before and after the runs. `-h` writes no log lines.
- `cli/cli/` does not exist, and the temporary directory is still empty.
- A probe that imports `lib.logger` with `<repository root>/cli` on `sys.path`, calls `ScriptLogger.setup('config')`, and prints the `baseFilename` of its `FileHandler` prints `<repository root>/cli/logs/script-config.log` when run from `cli/` and when run from the temporary directory. The temporary directory is still empty after the probe.

6.2 The implementing agent SHALL run the `find` and `git ls-files` commands from 5.4 at the repository root and confirm they print nothing

6.3 The implementing agent SHALL NOT run any script beyond `-h`, contact AWS, or push for these checks without the maintainer's go-ahead

---

## Additions beyond PLAN.md

These were decided while writing the requirements. They can be vetoed before design starts.

| # | Addition | Why |
|---|----------|-----|
| A1 | The test fixture restores the saved `ScriptLogger._instance` instead of setting it to `None` (4.3) | `tests/conftest.py` imports `lib.gitops`, and other test modules import scripts that call `setup()` at import. A reset to `None` would leave later tests that call `ConsoleAndLog` without a logger and raise `RuntimeError`. |
| A2 | A test asserts `DEFAULT_LOG_DIR == Git.get_repo_root() / "cli" / "logs"` (4.2) | D1 duplicates the anchor instead of importing it. The test fails if the two drift apart. Importing `Git` in the test is fine; only `logger.py` must not import it. |
| A3 | A runtime check of the fix with `-h` from `cli/` and from outside the repository, plus a probe of the log file path (6.1) | `-h` exits before the branch check and any AWS call, but `setup()` runs at import, so it exercises the real path. `-h` writes no log lines, so the log size must not change, and the probe shows where the file handler points. The only side effect is creating the ignored log directory and an empty log file if they are missing. |

---

## Out of Scope

- Redirecting test logging to a temporary directory (PLAN.md D7)
- `update.py` extracting files relative to the current directory ([#23](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/23))
- Moving `ScriptLogger.setup()` out of import time in the seven scripts, so that `-h` and the branch check run before any log file is opened
- Delivering the root `.gitignore` to existing installs through `update.py`
- Removing stray log directories from existing installs automatically
- Expanding `~` or environment variables in `log_dir`

<!-- spec-it-safe:reviewed v1
Requirements already hardened by Specification Hardening Engine, as hashes of their text.
A re-run hardens only requirements whose hash is missing here.
076c910d8047 1276142504d0 9924511d0730 c7abf88fe000 0a013933b20e 199f8fa4a20b 9d1032038ec7 714ed4cee09f
3072537b339a 253f1a5ce67a b18f6c8d6ca5 a5c4fa4b4b03
-->
