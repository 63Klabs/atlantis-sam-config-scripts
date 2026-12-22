# Implementation Plan

## Overview

Make `cli/update.py` extract only into the repository's target directories and make `--dryrun` read-only ([issues #22](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/22), [#23](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/23), [#24](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/24), and [#25](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/25)). Destinations are anchored on `Git.get_repo_root()`, containment uses resolved paths, directories are created only for written files, member names are escaped in output, a dry run skips the confirmations and every git write step, and the two source lines are redacted. Requirements are in [requirements.md](requirements.md). The design and exact output text are in [design.md](design.md).

**Order of work:** module helpers and their tests first, then the `update_from_zip()` loop, then the redacted call sites, then `main()`, then help text, version, documentation, changelog, and release checks. Each code task is followed by its tests so a failure points at one change.

**Test conventions:**
- Run tests with `source .ve/bin/activate && python -m pytest ...`.
- Changed test files: `tests/test_update_from_zip.py`, `tests/test_update_exit_status.py`, `tests/test_update_redaction.py`, and `tests/test_update_download_zip.py`. Leave `tests/test_update_git_outcomes.py` unchanged (design D1).
- Tests use no AWS, network, or real git commands. Patch `update.subprocess.run`, `update.Colorize.prompt`, `update.click.confirm`, `update.UpdateManager` or its methods, `update.Git.get_repo_root`, and `requests.get` as needed. Rely on the autouse `branch_check` fixture in `tests/conftest.py`.
- Check `click.echo` output with `capsys`. Check `ConsoleAndLog` text by patching `update.ConsoleAndLog` and asserting its calls. `ConsoleAndLog` writes the same string to the console and the log, so one assertion covers both.
- Running tests rewrites log files under `cli/logs/`. Ignore them when reviewing `git diff`.
- Do not run `update.py` against, or push to, a real SAM config repository (requirement 12.5).

## Tasks

- [ ] 1. Confirm the starting state
  - Run `git status --short -- cli tests docs README.md CHANGELOG.md`. Report unrelated uncommitted changes and do not overwrite them.
  - Record today's date, `git rev-parse --short HEAD`, and the current `VERSION` of `cli/update.py`. The design expects `v0.2.1/2026-12-22` at `d584dd4`. Apply the rule in task 8.1 to the actual version.
  - Run the baseline: `source .ve/bin/activate && python -m pytest tests cli/lib -q`. Record the pass count.
  - Read `cli/update.py` (`_redact()`, `_get_extraction_failure_lines()`, `UpdateManager.get_github_repo_info()`, `download_zip()`, `update_from_zip()`, `main()`, `parse_args()`, `EPILOG`, imports) and the four test files listed above. Confirm the integration points still match design.md. If sibling work has moved them, adapt the tasks without changing the required behavior.
  - No code is changed in this task.
  - _Requirements: 8.3, 10.8, 11.1_

- [ ] 2. Add and change module helpers in `cli/update.py`
  - [ ] 2.1 Add the import and constants
    - Add `import shlex`. Do not remove existing imports; `os` stays.
    - Add `DRYRUN_PULL_TEXT` and `DRYRUN_PUSH_TEXT` next to `COMMIT_FAILED_TEXT`, with the exact text in design.md (`DRYRUN_PUSH_TEXT` uses `REQUIRED_BRANCH`).
    - _Requirements: 5.2, 6.3_
  - [ ] 2.2 Add `_escape_member_name()`
    - Add the module function next to `_redact()` with the body and Google-style docstring in design.md (`repr()`, default `max_length=200`, ending with `...` when cut).
    - Do not change `cli/create_repo.py`.
    - _Requirements: 4.1, 11.2_
  - [ ] 2.3 Add `_resolve_member_path()`
    - Add the module function with the body and docstring in design.md: `(base_dir / relative_name).resolve()`, `is_relative_to(base_dir)`, and `ValueError("Attempted path traversal in zip file")` when not contained. Do not resolve `base_dir` again (design D3).
    - Return the resolved destination, so the checked path is the written path.
    - _Requirements: 2.2, 2.3, 2.4, 11.2_
  - [ ] 2.4 Change `_get_extraction_failure_lines()`
    - Add `repo_root: Path` as the last positional parameter (design D4). Quote it with `shlex.quote(str(repo_root))` and build the two restore lines in the `git -C <root>` form from design.md. Leave the count line and the dry-run branch unchanged.
    - Update the docstring, including the `/srv/my repo` example from design.md.
    - Update the existing call in `update_from_zip()` to pass `Git.get_repo_root()` so the suite keeps running. Task 3 replaces this call.
    - _Requirements: 5.1, 5.2, 5.3, 5.4, 11.2_
  - [ ] 2.5 Unit tests for the helpers (`tests/test_update_from_zip.py`)
    - `_get_extraction_failure_lines()`: both target directories, one target directory, a dry run (count line only), and a root with a space whose lines equal the `shlex.quote` form. Change the existing restore-text assertions to the 5.2 form.
    - `_resolve_member_path()`: a contained name, an empty name returning the base (2.4), a sibling prefix (`../cli-other/x.py`), a name above the root (`../../evil.py`), an absolute name (`/etc/x.py`), and a symlink inside the base that points outside. Skip the symlink test when `os.symlink` raises `OSError` or `NotImplementedError`.
    - `_escape_member_name()`: an ordinary name, a name with `\x1b` (result contains `\\x1b`, not the raw character), and a 500-character name that comes back at 200 characters ending with `...`.
    - Run the file and the full suite.
    - _Requirements: 2.2 to 2.4, 4.1, 5.1 to 5.4, 10.2, 10.3_

- [ ] 3. Rewrite the `update_from_zip()` loop
  - [ ] 3.1 Change `UpdateManager.update_from_zip()`
    - Inside the outer `try`, set `repo_root = Git.get_repo_root()` and build `base_dirs` once per target directory, as in design.md.
    - Escape the `Zipped dir:` and `Extracted directory:` values with `_escape_member_name()`.
    - Replace the loop body with the design.md order: compute `relative_name`; call `_resolve_member_path()` before the extension check; build the escaped `shortened_path` and `dest_shortened_path`; skip by extension with `Skipping file based on extension`; in a dry run log `Would extract ... (DRYRUN)` and `continue`; in a normal run log `Extracting ... to ...`, then `dest.parent.mkdir(parents=True, exist_ok=True)`, then write the bytes to `dest`.
    - In the per-file `except`, log `Failed to extract {_escape_member_name(file_info.filename)}: {_redact(str(e))}` and the redacted traceback, and count the failure.
    - Remove `os.path.abspath`, the string-prefix check, and the early `os.makedirs`. Do not call `os.chdir` or read the current directory.
    - Pass `repo_root` to `_get_extraction_failure_lines()` after the loop. Keep the outer `except` with `Error updating from zip: ...` and `return False`.
    - Update the docstring with the points listed in design.md (repository-root destinations, rejected members, directories created only for written files including empty directory entries, escaped names). Keep Args, Returns, and the "raises nothing" note.
    - _Requirements: 1.1 to 1.3, 2.1, 2.5, 3.1 to 3.5, 4.2, 4.3, 11.2_
  - [ ] 3.2 Update the fixtures and existing tests (`tests/test_update_from_zip.py`)
    - Change the `console` fixture as in design.md: create `tmp_path/'root'` and `tmp_path/'cwd'`, patch `update.Git.get_repo_root` to return the resolved root, and `chdir` to `cwd`. Have `_make_zip` write to `tmp_path/'zips'/update.zip`.
    - Add the `_tree(path)` helper that returns every file and directory under a path.
    - Move expected paths in existing tests from `tmp_path/'cli'` to `root/'cli'`. Change no other existing assertion (10.8).
    - _Requirements: 10.2, 10.8_
  - [ ] 3.3 New `update_from_zip()` tests (`tests/test_update_from_zip.py`)
    - Add one test per row of the design's `update_from_zip()` table: normal run with nested members (files under `root`, `cwd` empty); dry run with a skipped `.png` and a sibling-prefix member (`root` and `cwd` trees unchanged); skipped `.png` creates no directory; `cli/../../evil.py` creates no directory; sibling prefixes for `cli` and `docs`, parametrized over normal and dry runs (two failures, `False`, `cli-other/` and `docs2/` absent); absolute relative name `cli//etc/x.py` (one failure); run from `root/cli` writes the same paths and creates no `root/cli/cli`; control character in a member name and in a GitHub-style top directory (escaped in `ConsoleAndLog` messages and in `Zipped dir:` via `capsys`); empty directory entry `cli/empty/` (not created, not a failure); root with a space plus a traversal member (error lines match the 5.2 text).
    - Run the file and the full suite.
    - _Requirements: 1.1 to 1.3, 2.3 to 2.5, 3.1 to 3.4, 4.2, 5.2, 10.2_

- [ ] 4. Redact the source lines
  - [ ] 4.1 Change the call sites
    - In `get_github_repo_info()`, pass the source through `_redact()` in the `Invalid GitHub repository URL` line. Leave the `raise Exception("Invalid GitHub repository URL")` unchanged.
    - In `download_zip()`, pass `self.source` through `_redact()` in the `Downloading zip file from` console and log lines.
    - Do not change `_redact()`, its patterns, or the temporary file creation in `download_zip()`.
    - _Requirements: 6.4, 7.1, 7.2, 7.3_
  - [ ] 4.2 Redaction tests (`tests/test_update_redaction.py`)
    - `download_zip()` with a source holding `?token=SECRET` and `requests.get` failing: neither the `capsys` output nor the `Log.info` calls contain `SECRET`, and both contain `Downloading zip file from`.
    - `get_github_repo_info('https://github.com/ghp_' + 'a' * 36)` raises, and the `ConsoleAndLog.error` message contains `Invalid GitHub repository URL` and `***`, not the token.
    - _Requirements: 7.1, 7.2, 10.7_
  - [ ] 4.3 Temporary zip test (`tests/test_update_download_zip.py`)
    - Add the test from design.md, skipped on Windows: a GitHub download with `requests.get` patched to succeed returns a path with mode `0o600`, and two downloads return different names under `tempfile.gettempdir()`.
    - Run the two files and the full suite.
    - _Requirements: 6.4, SEC-REQUIREMENTS-REQ-9-SEM-377-1_

- [ ] 5. Make the dry run read-only in `main()`
  - [ ] 5.1 Change `main()`
    - Add the guards in design.md, in order: skip `confirm_update()` in a dry run; in a dry run log `DRYRUN_PULL_TEXT` with `ConsoleAndLog.info` in place of `pull_changes()` and its failure handling; skip `final_confirm_update()` in a dry run; in the inner `finally`, skip removal when `args.dryrun and update_manager.src_type == "local"` (design D5); after `Update completed successfully!`, log `DRYRUN_PUSH_TEXT` and return 0 in a dry run, in place of `push_changes()`.
    - Keep the branch check immediately after `parse_args()`. Keep every normal-run branch, message, prompt, and exit status as today. Do not change `GitOperationsManager`.
    - Update the `main()` docstring with the summary and Returns text in design.md.
    - _Requirements: 6.1 to 6.3, 6.5 to 6.7, 6.9, 8.1, 8.2, 11.2_
  - [ ] 5.2 `TestDryRun` flow tests (`tests/test_update_exit_status.py`)
    - Add the `TestDryRun` class with one test per row of the design's table, with `UpdateManager` mocked as in the rest of the file and prompts patched to fail the test if called: interactive dry run, clean (returns 0, no confirmation, no `subprocess.run`, both `DRYRUN_*` lines logged); interactive dry run with `update_from_zip` returning `False` (returns 1, no git call, `DRYRUN_PUSH_TEXT` not logged); headless dry run, clean (returns 0, no git call); local source kept, parametrized over clean, failure, and `KeyboardInterrupt` (zip in `tmp_path` exists with the same bytes, returns 0, 1, 1, `Temporary zip file removed` neither printed nor logged); GitHub source in a dry run (zip removed, message printed); normal run with a local source (zip removed, as today).
    - Confirm existing `TestMainExitStatus` tests pass without changes.
    - _Requirements: 6.1 to 6.3, 6.6, 6.7, 6.9, 10.6, 10.9_
  - [ ] 5.3 Entry-point test (`tests/test_update_exit_status.py`)
    - In `test_entry_point_exit_status`, add `patch.object(Git, 'get_repo_root', return_value=<tmp root>)` with `Git` from `lib.gitops`, and patch `lib.tools.Colorize.prompt` and `click.confirm` with `side_effect=AssertionError(...)`. Run from a separate `cwd` under `tmp_path`.
    - Assert the existing exit statuses, that `run_mock` was not called with `git pull`, `git status`, `git add`, `git commit`, or `git push`, that the tmp root has no `cli/` or `docs/` directory, and that `cwd` is empty.
    - Remove the comment that the dry run "may create the empty target directory" and its file-only filter. Keep `_snapshot_cli_files()`.
    - Run the file and the full suite.
    - _Requirements: 6.5, 6.6, 10.4, 10.5, 10.8_

- [ ] 6. Checkpoint behavior
  - Run `source .ve/bin/activate && python -m pytest tests cli/lib -q`. All tests pass, including the baseline from task 1.
  - Review `git diff --stat` and the code diff. Code changes are limited to `cli/update.py` and the four test files. No file under `cli/lib/`, no other script, and `tests/test_update_git_outcomes.py` changed.
  - Search `cli/update.py` for `os.chdir`, `os.path.abspath`, and `os.makedirs` in `update_from_zip()`. None remain there.
  - Confirm every line in `update_from_zip()` that prints a value derived from a member name uses `_escape_member_name()`.
  - Confirm no argument, option, or flag was added or removed.
  - Ensure all tests pass, ask the user if questions arise.
  - _Requirements: 1.3, 2.2, 4.2, 8.1 to 8.3, 10.8_

- [ ] 7. Update the help text
  - Replace the `--dryrun` text in the `EPILOG` flag list and in `parser.add_argument('--dryrun', help=...)` with the sentence in design.md. Remove `Perform all actions (including git) but do not update files from zip.` from both places.
  - Add the `"updates.source" is printed and written to cli/logs/ ...` line after the first sentence of the `Settings (defaults/settings.json):` block. Name no URL form.
  - Run `./cli/update.py -h` and confirm both changes appear and help exits successfully.
  - _Requirements: 6.8, 7.4, 7.5_

- [ ] 8. Version
  - [ ] 8.1 Check `VERSION`
    - If today is 2026-12-22, leave `VERSION` at `v0.2.1/2026-12-22`. Otherwise set it to `v0.2.2/<today>`. If task 1 found a different current version, apply a PATCH bump to it unless its date already matches today.
    - Record the final version for the changelog.
    - _Requirements: 11.1_

- [ ] 9. Update `docs/SCRIPT-GUIDE.md`
  - In the `update.py` section: add the repository-root sentence to the pull and push paragraph; add the `### Dry run` subsection from design.md; change `### Exit status` so the plain restore commands are introduced with "Run these at the root of your SAM config repository..." and the `git -C` note; add the shared warning plus the `update.py` redaction and public-GitHub-source sentences (design D6).
  - Add the shared warning blockquote after the usage block in the `create_repo.py`, `config.py`, and `deploy.py` sections.
  - If the guide reproduces the `update.py -h` output, update it to match task 7.
  - Add no new page. Use ATX headings and language-tagged code blocks. Keep implementation detail out of the guide.
  - _Requirements: 7.5, 11.3, 11.4_

- [ ] 10. Update `README.md`
  - Add the shared warning after the settings JSON in the `### Updates` section.
  - _Requirements: 7.5, 11.4_

- [ ] 11. Update `CHANGELOG.md`
  - Add the entries from design.md under `## v0.0.23 (unreleased)`, using the final version from task 8.1: two `### Security` entries (#22 and #24) and two `### Fixed` entries (#23 and #25). Put the first-run note and the admin-action `bash` block under the #25 entry.
  - Each entry names `Script: update.py <version>`, links the spec, and says "addresses [#N](...)". Do not edit existing changelog text.
  - Follow the neighboring entry format.
  - _Requirements: 9.1, 9.2, 11.5_

- [ ] 12. Final checkpoint
  - Run `source .ve/bin/activate && python -m pytest tests cli/lib -q`. All tests pass.
  - Run `./cli/update.py -h` and confirm the new `--dryrun` text and the `updates.source` line appear without errors.
  - Confirm the changed files are `cli/update.py`, `docs/SCRIPT-GUIDE.md`, `README.md`, `CHANGELOG.md`, files under `tests/`, and the spec files. `AGENTS.md`, `AGENTS-FOR-END-USE.md`, other scripts, and `cli/lib/` are unchanged.
  - Confirm the `VERSION` marker and the changelog version agree.
  - Confirm the docstrings of `_escape_member_name()`, `_resolve_member_path()`, `_get_extraction_failure_lines()`, `update_from_zip()`, and `main()` match the implementation (parameter names, return values, raised exceptions).
  - Confirm `update.py` was not run against, and nothing was pushed to, a real SAM config repository.
  - Ensure all tests pass, ask the user if questions arise.
  - _Requirements: 8.3, 10.8, 11.1 to 11.6, 12.5_

- [ ] 13. Release verification (maintainer task)
  - **The agent does not run `update.py` against, or push to, a real SAM config repository without the maintainer's go-ahead. Use a scratch clone on `main`.**
  - **Read-only dry run (requirement 12.1):** record `find cli docs -type d -empty`, `git status --porcelain`, and `git rev-parse HEAD`, run `./cli/update.py --dryrun`, and confirm all three are unchanged, no confirmation prompt appeared, and both `(DRYRUN)` git lines were printed.
  - **Dry run from `cli/` (requirement 12.2):** run `../cli/update.py --dryrun --headless` from `cli/` and confirm no `cli/cli/` or `cli/docs/` directory appears and the exit status is 0.
  - **Normal run from `cli/` (requirement 12.3):** run `../cli/update.py` from `cli/`, confirm the files were updated under the repository's `cli/` and `docs/`, and that `git ls-files -- 'cli/cli/*' 'cli/docs/*'` prints nothing after the push.
  - **Local-source zip (requirement 12.4):** set `updates.source` to a local zip, run `./cli/update.py --dryrun`, and confirm the zip still exists.
  - Record the commands and outcomes. Clean up the scratch clone. After the release ships, close issues #22, #23, #24, and #25 with a reference to this spec only with the maintainer's go-ahead.
  - _Requirements: 12.1 to 12.5_
