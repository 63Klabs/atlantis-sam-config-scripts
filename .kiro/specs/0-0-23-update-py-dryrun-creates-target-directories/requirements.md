# Requirements: update.py Extracts Safely into the Repository, and --dryrun Changes Nothing

## Introduction

`UpdateManager.update_from_zip()` in `cli/update.py` has three faults in the same loop, and `update.py` has one documentation gap. The decisions behind these requirements are locked in [PLAN.md](PLAN.md).

- [Issue #25](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/25): the loop creates the parent directory of every zip member before it checks the extension and `--dryrun`. A dry run creates an empty `cli/` and `docs/` tree, and a normal run creates directories for skipped members. A dry run also still prompts, runs `git pull`, and then runs `git add .`, `git commit`, and `git push`, so it can push unrelated working-tree changes to `main` (PLAN.md Decision 6).
- [Issue #22](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/22): the path-traversal check compares strings, so `cli/../cli-other/x.py` passes and is written to a sibling directory.
- [Issue #23](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/23): destinations are relative to the current directory, while every git command runs in the repository root. Run from anywhere but the root, the update lands in the wrong place.
- [Issue #24](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/24): scripts print and log the URLs they are given, and the documentation does not warn admins to keep credentials out of them.

The fix rewrites the loop body once. Destinations are anchored on `Git.get_repo_root()`, containment uses resolved paths as in `create_repo.py`, directories are created only for files that are written, and member names are escaped in output. A dry run becomes read-only for the repository. The documentation gains a URL warning, and the two `update.py` lines that print the update source pass through `_redact()`.

## Terminology

- **Repository root** - the path returned by `Git.get_repo_root()` in `cli/lib/gitops.py`: the parent of `cli/`.
- **Target directories** - the `target_dirs` list that `UpdateManager` reads from `defaults/settings.json` (`self.target_dirs`, default `['docs', 'cli']`, always a subset of `['docs', 'cli']`).
- **Base directory** - for one target directory, `(<repository root> / <target directory>).resolve()`.
- **Member** - one entry of the downloaded zip (`zipfile.ZipInfo`). Its **member name** is `ZipInfo.filename`. Member names and contents are untrusted input.
- **Relative name** - the part of a member name after `<zipped_dir><target directory>/`.
- **Contained** - a destination is contained when its resolved path is the base directory or inside it (`Path.is_relative_to`).
- **Per-file failure** - an exception caught by the per-file `try`/`except` in `update_from_zip()`, as defined by the #19 spec (`0-0-23-update-py-always-exits-with-status-0-even-when`).
- **Dry run** - a run with `--dryrun`, interactive or headless.
- **Git write step** - `git pull`, `git add`, `git commit`, or `git push`, and the `git status` that `push_changes()` runs before them.
- **Headless mode** - a run with `--headless`. All other runs are interactive.

---

## Requirements

### 1. Destinations anchored on the repository root (#23)

1.1 `update_from_zip()` SHALL compute each member's destination under the base directory, built from `Git.get_repo_root()`, and SHALL NOT build it from the current directory (PLAN.md Decision 10)

1.2 WHEN `update.py` runs from the repository root, from `cli/`, or from a directory outside the repository THEN extracted files SHALL be written to the same paths under the repository root, and no file or directory SHALL be created under the current directory (except as stated in 9.3)

1.3 `update.py` SHALL NOT call `os.chdir`

### 2. Containment check (#22)

2.1 For each target directory, `update_from_zip()` SHALL compute the base directory once

2.2 A private helper in `cli/update.py` SHALL resolve the destination of a relative name under the base directory with `Path.resolve()` and SHALL raise `ValueError("Attempted path traversal in zip file")` unless the destination is contained (PLAN.md Decision 9). The helper SHALL follow `RepositoryCreator._resolve_member_path()` in `cli/create_repo.py`, and `create_repo.py` SHALL NOT change

2.3 The helper SHALL reject, as a per-file failure:
- a relative name that resolves to a sibling of the base directory that shares its prefix (for example `cli/../cli-other/x.py` and `docs/../docs2/y.md`)
- a relative name that climbs above the repository root (for example `cli/../../evil.py`)
- an absolute relative name
- a relative name whose resolved path leaves the base directory through a symlink inside the base directory

2.4 A relative name that resolves to the base directory itself (the `cli/` and `docs/` directory entries) SHALL NOT be a per-file failure. It SHALL be handled by the extension check in 3.1

2.5 The containment check SHALL run before the extension check, so a member that is not contained counts as a per-file failure whatever its extension (PLAN.md Decision 2)

### 3. Directories created only for written files (#25)

3.1 After the containment check, `update_from_zip()` SHALL CONTINUE TO skip members rejected by `is_allowed_file()` with the `Skipping file based on extension` line, and skipped members SHALL NOT count as failures

3.2 `update_from_zip()` SHALL create a parent directory only in a normal run, only for a member that passed the containment and extension checks, and immediately before that member's file is written. Nested parents SHALL be created as needed (PLAN.md Decision 1)

3.3 A member that is skipped by extension, a member that fails the containment check, a directory entry, and every member in a dry run SHALL create no directory

3.4 A directory that exists only as an empty directory entry in the zip SHALL NOT be created. This is a change from today and SHALL be stated in the docstring of `update_from_zip()`

3.5 IF the zip cannot be opened or read THEN `update_from_zip()` SHALL CONTINUE TO print `Error updating from zip: ...` and return `False`

### 4. Member names in output

4.1 A private helper in `cli/update.py` SHALL escape a member name for output by returning `repr()` of the name, cut to a fixed maximum length and ending with `...` when cut. It SHALL follow `RepositoryCreator._escape_member_name()` in `cli/create_repo.py`, including its default maximum of 200 characters (PLAN.md Decision 13)

4.2 Every value derived from a member name that `update_from_zip()` prints or logs SHALL pass through the helper in 4.1. This covers the `Skipping file based on extension`, `Extracting ... to ...`, `Would extract ... to ... (DRYRUN)`, and `Failed to extract ...` lines, and the `Zipped dir:` and `Extracted directory:` lines (A1)

4.3 Exception text in the `Failed to extract` line SHALL CONTINUE TO pass through `_redact()`

### 5. Restore text

5.1 `_get_extraction_failure_lines()` SHALL take the repository root as an argument. Its signature MAY change, as it is private

5.2 WHEN the failure count is above zero and the run is not a dry run THEN the restore lines SHALL be, in this order (PLAN.md Decision 16):
- `To restore the working tree, run: git -C <root> checkout -- <target directories>`
- `Then run 'git -C <root> status' to find new untracked files added by the update.`

where `<root>` is the repository root quoted with `shlex.quote`, and the target directories are separated by spaces in settings order

5.3 WHEN the run is a dry run THEN `_get_extraction_failure_lines()` SHALL CONTINUE TO return only the count line

5.4 The count line and its text SHALL stay unchanged

### 6. Read-only dry run (#25)

6.1 A dry run SHALL NOT show the `Type 'UPDATE'` confirmation (`confirm_update()`) or the `Type 'CONTINUE'` confirmation (`final_confirm_update()`), in interactive or headless mode (PLAN.md Decision 11)

6.2 A dry run SHALL NOT run any git write step. It SHALL NOT show the pull prompt, the `Continue despite git pull failure?` prompt, or the commit and push prompt

6.3 In place of the pull, a dry run SHALL print and log one line that ends with `(DRYRUN)` and says that a real run would pull the latest changes from the repository. In place of the commit and push, it SHALL print and log one line that ends with `(DRYRUN)` and says that a real run would commit the changes and push them to `main` (from `REQUIRED_BRANCH`). The exact text SHALL be decided in the design

6.4 A dry run SHALL CONTINUE TO run the branch check, check AWS credentials as a normal run does and start an SSO sign-in if they have expired, whatever the source is, download a GitHub or S3 zip to the system temporary directory and remove it, list each member with its `Would extract`, `Skipping`, or `Failed to extract` line, and write the log under `<repository root>/cli/logs/`
   - SEC-REQUIREMENTS-REQ-9-SEM-377-1 [SECURITY: secure-temp-file] THE UpdateManager SHALL create every GitHub or S3 temporary zip with exclusive creation, an unpredictable name, and owner-only permissions.

6.5 Apart from the log in 6.4, a dry run SHALL create, change, or delete no file or directory under the repository root, and SHALL create no file or directory under the current directory

6.6 A dry run SHALL return 0 when every member would extract and 1 when any per-file failure occurs, the zip cannot be read, or the download fails. Cancellation (Ctrl+C) SHALL CONTINUE TO return 1. These are the statuses defined by the #19 spec

6.7 A normal run (no `--dryrun`) SHALL keep its prompts, prompt order, git steps, messages, and exit statuses

6.8 The `--dryrun` help text, in both the `-h` epilog and the `argparse` help, SHALL say that it shows what would be extracted and does not prompt, pull, write files or directories, commit, or push. The current text `Perform all actions (including git) but do not update files from zip.` SHALL be removed

6.9 A dry run SHALL NOT delete a local-source zip (a `updates.source` that starts with `/`). The zip SHALL still exist, unchanged, when the dry run ends, whether the run succeeds, fails, or is cancelled. A dry run SHALL remove only the temporary file that `download_zip()` created for a GitHub or S3 source, and SHALL NOT print or log `Temporary zip file removed` for a local source (A4)

### 7. URLs in output (#24)

7.1 The `Invalid GitHub repository URL` console and log line SHALL pass the source through `_redact()` (PLAN.md Decision 12)

7.2 The `Downloading zip file from` console line and its log line SHALL pass the source through `_redact()`

7.3 No new redaction function SHALL be added, and the patterns used by `_redact()` SHALL stay unchanged

7.4 The `Settings (defaults/settings.json)` block of the `update.py -h` epilog SHALL gain one line saying that `updates.source` is printed and written to `cli/logs/`, and that it must not contain tokens, passwords, or access keys

7.5 The documentation warning SHALL NOT suggest pre-signed HTTPS S3 URLs or any URL form that the scripts reject (PLAN.md Decision 14)

### 8. Unchanged behavior

8.1 Arguments, options, headless defaults, messages, and log entries SHALL stay as they are, except as stated in sections 1 to 7 and 11

8.2 The branch check (`Git.exit_if_not_on_required_branch`) SHALL CONTINUE TO run in `main()` immediately after argument parsing, before any output, prompt, AWS login, git command, or file access

8.3 The only script that changes SHALL be `cli/update.py`. No module in `cli/lib/` SHALL change

### 9. Leftovers and first run

9.1 The fix SHALL NOT delete directories or files left by earlier runs (PLAN.md Decision 5)

9.2 The first `update.py` run that installs this fix runs the old code. The fix SHALL NOT try to change that run's behavior

9.3 Requirement 1.2 SHALL NOT be read as forbidding the log directory that `ScriptLogger` creates under `<repository root>/cli/logs/` (#26)

---

## Testing Requirements

10.1 Tests SHALL run under the existing pytest setup (`cli/requirements-test.txt`) and SHALL NOT use AWS, the network, or real git commands. They SHALL rely on the autouse `branch_check` fixture in `tests/conftest.py`

10.2 Tests of `update_from_zip()` in `tests/test_update_from_zip.py` SHALL patch `Git.get_repo_root` to a temporary root and SHALL run with the current directory set to a different temporary directory. They SHALL assert, in addition to the existing cases:
- a normal run writes nested members under the patched root and nothing under the current directory
- a dry run creates no directory and no file anywhere under the patched root or the current directory
- a member skipped by extension creates no directory
- a member that fails the containment check creates no directory
- `cli/../cli-other/x.py` and `docs/../docs2/y.md` are per-file failures, in normal and dry runs, and `cli-other/` and `docs2/` are not created
- an absolute relative name is a per-file failure
- a run from a subdirectory of the patched root (for example `<root>/cli`) writes to the same paths as a run from the root
- a member name with a control character (for example `\x1b`) appears escaped in the console and log lines, and the raw character does not
- the restore text matches 5.2, including a root path that needs quoting (for example one with a space)

10.3 Unit tests SHALL cover the containment helper (2.2 to 2.4, including the symlink case where the platform supports symlinks) and the escape helper (4.1, including truncation)

10.4 Tests in `tests/test_update_exit_status.py` SHALL patch `Git.get_repo_root` (or the equivalent) in every flow test that runs the real `update_from_zip()`, so no test writes into the checkout. The existing `_snapshot_cli_files()` assertion SHALL stay

10.5 The `runpy` test of `--headless --dryrun` SHALL assert exit status 0, that no target directory was created, that `subprocess.run` was not called with `git pull`, `git status`, `git add`, `git commit`, or `git push`, and that no prompt was shown. The comment that the dry run "may create the empty target directory" SHALL be removed with its weakened assertion

10.6 Flow tests SHALL assert that an interactive dry run calls neither confirmation prompt nor any git write step, prints the two `(DRYRUN)` lines in 6.3, and returns 0 for a clean extraction and 1 for an extraction with a per-file failure

10.7 Tests in `tests/test_update_redaction.py` SHALL assert that the `Downloading zip file from` and `Invalid GitHub repository URL` lines are redacted on the console and in the log

10.8 All existing tests SHALL pass. Only assertions that encode the behavior changed by sections 1 to 6 (current-directory destinations, the restore text, the dry-run directory comment, dry-run git calls, and the dry-run removal of a local-source zip) MAY change

10.9 Flow tests SHALL assert that a dry run with a local source in `tmp_path` leaves the zip in place with the same bytes, for a clean extraction, an extraction with a per-file failure, and a cancellation (`KeyboardInterrupt`), and that `Temporary zip file removed` is not printed. A dry run with a GitHub source SHALL still remove its temporary file. A normal run with a local source SHALL keep today's behavior (Out of Scope)

---

## Version and Documentation Requirements

11.1 `cli/update.py` `VERSION` is `v0.2.1/2026-12-22`. IF the change lands on 2026-12-22 THEN it SHALL stay unchanged. Otherwise it SHALL become `v0.2.2/<date>` (PATCH)

11.2 The docstrings of `update_from_zip()`, `_get_extraction_failure_lines()`, the containment helper, the escape helper, and every changed `main()` or `GitOperationsManager` method SHALL be Google style with Args, Returns, and Raises per `documentation-standards-python`. New code SHALL follow `naming-conventions-python` and `naming-conventions-common`

11.3 The `update.py` section of `docs/SCRIPT-GUIDE.md` SHALL state:
- files always go to the repository's target directories, whatever the current directory
- what a dry run does and does not do (6.1 to 6.5 and 6.9)
- the restore commands in the plain form (`git checkout -- <target directories>`, `git status`) run at the repository root, with a note that the script prints a `git -C` form that works from any directory
- that its source lines are redacted, and that redaction only catches known forms

11.4 The `create_repo.py`, `config.py`, `deploy.py`, and `update.py` sections of `docs/SCRIPT-GUIDE.md`, and the `defaults/settings.json` section of `README.md`, SHALL each gain a short warning (PLAN.md Decision 8): URLs and locations given to the scripts (`--source`, `updates.source`, template locations) are printed and written to `cli/logs/`; CI systems keep console output; do not put tokens, passwords, or access keys in a URL; use the AWS CLI profile for `s3://` locations and the GitHub CLI login for GitHub. No new page under `docs/` SHALL be added (PLAN.md Decision 3)

11.5 `CHANGELOG.md` SHALL gain entries under `## v0.0.23 (unreleased)` for `Script: update.py v0.2.1` (or `v0.2.2` per 11.1). Each SHALL link this spec and say "addresses #N":
- `### Security`: #22 (resolved-path containment; members that leave a target directory through a symlink are now rejected) and the escaping of member names
- `### Security`: #24 (the documentation warning and the redacted `update.py` source lines) (A2)
- `### Fixed`: #23 (files go to the repository root whatever the current directory)
- `### Fixed`: #25 (no directories for dry runs, skipped members, or empty directory entries; a dry run no longer prompts, pulls, commits, or pushes, which changes headless CI jobs that used `--dryrun`; a dry run no longer deletes a local-source zip)
- the first-run note: the run that installs this fix still uses the old code, so run it from the repository root without `--dryrun`
- an admin action that lists leftovers with commands and does not delete them: empty directories under `cli/` and `docs/` (`find cli docs -type d -empty`), stray `cli/` and `docs/` trees in directories the script was run from, and committed `cli/cli/` or `cli/docs/` trees (`git ls-files -- 'cli/cli/*' 'cli/docs/*'`)

Existing changelog text SHALL NOT be edited

11.6 The changed files SHALL be `cli/update.py`, `docs/SCRIPT-GUIDE.md`, `README.md`, `CHANGELOG.md`, and files under `tests/`. `AGENTS.md` and `AGENTS-FOR-END-USE.md` SHALL NOT change

---

## Verification Requirements

12.1 Before release, the maintainer SHALL, in a scratch clone of a SAM config repository on `main`, record `find cli docs -type d -empty`, `git status --porcelain`, and `git rev-parse HEAD`, run `./cli/update.py --dryrun`, and confirm that all three are unchanged, that no confirmation prompt appeared, and that the two `(DRYRUN)` git lines were printed

12.2 Before release, the maintainer SHALL run `../cli/update.py --dryrun --headless` from `cli/` in the scratch clone and confirm that no `cli/cli/` or `cli/docs/` directory appears and that the exit status is 0

12.3 Before release, the maintainer SHALL run a normal `update.py` from `cli/` in the scratch clone and confirm that the files were updated under the repository's `cli/` and `docs/`, and that `git ls-files -- 'cli/cli/*' 'cli/docs/*'` prints nothing after the push

12.4 Before release, the maintainer SHALL set `updates.source` in the scratch clone to a local zip, run `./cli/update.py --dryrun`, and confirm the zip still exists afterwards

12.5 The implementing agent SHALL NOT run `update.py` against, or push to, a real SAM config repository for these checks without the maintainer's go-ahead

---

## Additions beyond PLAN.md

These were decided while writing the requirements. They can be vetoed before design starts.

| # | Addition | Why |
|---|----------|-----|
| A1 | The `Zipped dir:` and `Extracted directory:` lines are escaped too (4.2) | `zipped_dir` is taken from the top-level member name of a GitHub zip, so it is the same untrusted input as the four lines PLAN.md lists. |
| A2 | The #24 CHANGELOG entry goes under `### Security` (11.5) | PLAN.md asks for "a docs entry" without naming the section. The change is credential exposure guidance plus redaction, which matches the existing `update.py` redaction entries. |
| A3 | Empty directory entries in the zip are no longer created (3.4) | Follows from Decision 1, which creates directories only for written files. Stated so the change is documented and not a surprise. |
| A4 | A dry run does not delete a local-source zip (6.9) | Maintainer decision on 2026-12-22, while writing these requirements. `download_zip()` returns the configured local path, and the `finally` in `main()` removes whatever path it got, so a dry run deleted the admin's zip. A dry run must not destroy a file that existed before it started. |

---

## Out of Scope

- The `~/downloaded.zip` example in `update.py -h`, which validation rejects (PLAN.md Decision 15)
- The URL warning in the Atlantis documentation repository (PLAN.md Decision 15)
- A shared redaction helper in `cli/lib/` for `create_repo.py`, `deploy.py`, and `config.py` (PLAN.md Decision 15)
- The `Skipping file based on extension` line for directory entries (PLAN.md Section 7, note only)
- Deleting a local-source zip after a normal (non-dry) run. That stays the separate spin-off from the #19 spec (its PLAN.md S1). The dry-run case is in scope (6.9)
- Deleting leftovers from earlier runs (9.1)

<!-- spec-it-safe:reviewed v1
Requirements already hardened by Specification Hardening Engine, as hashes of their text.
A re-run hardens only requirements whose hash is missing here.
2da85054b06f 6e088b9c7564 82b7c9fdfc45 c832126ea4ab 961af872b419 c9474e391c5e 30ec5e1b1485 61419101fc70
ed01ee92196c 58ef68412798 c4c21f5e11f5 7a14dfd6aa6b 56b17d4db57f aa78cf5ac020 e8d3124332b5 19fe9c1af242
dd1bb5257775 49570ca495db
-->
