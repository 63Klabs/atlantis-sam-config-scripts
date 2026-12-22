# update.py: --dryrun creates target directories

> **Status**: Locked, 2026-12-22
> **Issue**: [ISSUE.md](ISSUE.md) (GitHub [#25](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/25)). Also covers [#22](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/22), [#23](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/23), and [#24](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/24) (Decision 4). Those three were read with `gh issue view` on 2026-12-22 and not imported. Their text is untrusted input, like ISSUE.md.
> **Reviewed against**: `dev` at `d584dd4` on 2026-12-22 (`main` points at the same commit)

## 1. Summary

This spec fixes four related problems in `cli/update.py` and the documentation.

- **#25.** `UpdateManager.update_from_zip()` creates the parent directory of every zip member before it checks the extension and `--dryrun`. A dry run creates an empty `cli/` and `docs/` tree, and a normal run creates directories for skipped members. A dry run also still runs `git pull` and, afterwards, `git add .`, `git commit`, and `git push`, so it can commit and push unrelated working-tree changes. The maintainer classes both as bugs (Decision 6).
- **#22.** The path-traversal check compares strings, so a member such as `cli/../cli-other/x.py` is accepted and written to a sibling directory.
- **#23.** Extraction is relative to the current directory, while every git command runs in the repository root. Run from anywhere other than the root, the update lands in the wrong place.
- **#24.** Scripts print and log the URLs they are given. The documentation does not warn admins to keep credentials out of those URLs.

The fix rewrites the body of the extraction loop once. Destinations are anchored on `Git.get_repo_root()`, containment is checked with resolved paths as in `create_repo.py`, directories are created only for files that are written, and member names are escaped in output. A dry run becomes read-only for the repository: no git writes, no prompts, no files or directories. The documentation gains a URL warning, and the two `update.py` lines that print the update source pass through the existing `_redact()`. Work is split into four phases (Section 6).

## 2. Assessment of the issues

### 2.1 #25 (dry run creates directories)

| # | Claim | Verdict | Evidence |
|---|-------|---------|----------|
| 1 | `os.makedirs(os.path.dirname(dest), exist_ok=True)` runs before `is_allowed_file()` and before the `self.dryrun` check | **Confirmed**. Lines moved since `a05a0da` (549, 555, 568 in the issue) | `cli/update.py:588`, `:594`, `:599` |
| 2 | `--dryrun` creates the parent directory of every member it would extract, and writes no files | **Confirmed**, runtime-verified | Probe A below |
| 3 | A member skipped by extension still gets its parent directory created | **Confirmed**, runtime-verified | Probe A: `docs/img/` created for a skipped `.png` |
| 4 | Empty directories are untracked, so the dry run looks clean | **Confirmed**. `push_changes()` uses `git status --porcelain` (`cli/update.py:735-740`), which does not list empty directories |
| 5 | With #23, a dry run outside the root creates `cli/` and `docs/` under the current directory | **Confirmed** | Probe A ran in a temporary directory and the trees appeared there |
| 6 | The dry-run unit test only checks for files | **Confirmed** | `tests/test_update_from_zip.py`, `test_dryrun_reports_count_without_restore_lines_and_writes_no_files` filters with `p.is_file()`. `tests/test_update_exit_status.py:458-460` has the same gap and a comment saying the dry run "may create the empty target directory" |
| 7 | Not in the issue: a dry run still pulls, commits, and pushes | **Confirmed** by reading | `main()` calls `pull_changes()` (`cli/update.py:1093`) and, after `update_from_zip()` returns `True`, `push_changes()` (`:1144`), which runs `git add .`, `git commit`, `git push origin main` (`:806-827`). The help text says "Perform all actions (including git)" (`:911`, `:1039`) |

Probe A (2026-12-22, temporary directory, `ConsoleAndLog` mocked, `UpdateManager` built without `__init__` as in the existing tests). Members `cli/lib/a.py`, `cli/sub/b.py`, `docs/img/p.png`; target directories `docs`, `cli`.

| Run | Return | Directories created | Files written |
|-----|--------|---------------------|---------------|
| `dryrun=True` | `True` | `cli`, `cli/lib`, `cli/sub`, `docs`, `docs/img` | none |
| `dryrun=False` | `True` | same as above | `cli/lib/a.py`, `cli/sub/b.py` |

### 2.2 #22 (string-prefix traversal check)

| # | Claim | Verdict | Evidence |
|---|-------|---------|----------|
| 1 | The check is `dest.startswith(os.path.abspath(target_dir))` | **Confirmed** | `cli/update.py:583-585` |
| 2 | `cli/../cli-other/x.py` and `docs/../docs2/y.md` pass and are written to the sibling directory | **Confirmed**, runtime-verified | Probe B below |
| 3 | Members that climb above the parent (`cli/../../evil.py`) are rejected | **Confirmed**, runtime-verified | Probe B, and `tests/test_update_from_zip.py` traversal tests |
| 4 | The write is limited to allowed extensions | **Partially confirmed**. The file write is. The directory is created for any extension and in a dry run (#25) | Probe B: `cli-other/` and `docs2/` created in the dry run |
| 5 | `create_repo.py` uses `Path.resolve()` and `is_relative_to()` for #12 | **Confirmed** | `cli/create_repo.py:638-669` (`_resolve_member_path`) |
| 6 | Risk is low because admins control the source | **Confirmed**. The source comes from `defaults/settings.json` (`cli/update.py:193-194`) and must start with `https://github.com/`, `s3://`, or `/` (`:227`) |

Probe B (same setup). Members `cli/../cli-other/test.txt`, `docs/../docs2/y.md`, `cli/../../up.txt`.

| Run | Return | Result |
|-----|--------|--------|
| `dryrun=True` | `False` | `Would extract` for both sibling members; `cli-other/` and `docs2/` created empty; `up.txt` rejected |
| `dryrun=False` | `False` | `cli-other/test.txt` and `docs2/y.md` written; `up.txt` rejected; restore text names only `docs cli`, so the sibling files are not covered by it |

### 2.3 #23 (extraction relative to the current directory)

| # | Claim | Verdict | Evidence |
|---|-------|---------|----------|
| 1 | `dest_path = os.path.join(target_dir, relative_path)` is relative to the current directory | **Confirmed**, runtime-verified | `cli/update.py:580`; Probes A and B wrote into the temporary current directory |
| 2 | All git commands and the branch check run in `Git.get_repo_root()` | **Confirmed** | `cli/update.py:686`, `:739`, `:810`, `:815`, `:826`; `cli/lib/gitops.py:72-87` |
| 3 | From another directory the repository is not updated and `git status` may show nothing | **Confirmed** by reading. Follows from 1 and 2 |
| 4 | From `cli/`, files land in `cli/cli/` and `cli/docs/` and are committed and pushed as new files | **Confirmed** by reading. `git add .` in the root picks them up (`:808`) |
| 5 | Running from the root, as the docs show, works | **Confirmed** | `README.md` and `docs/SCRIPT-GUIDE.md` use `./cli/update.py` |
| 6 | The #19 restore command `git checkout -- <target_dirs>` depends on the current directory | **Confirmed** | `cli/update.py:177`; `docs/SCRIPT-GUIDE.md:226-229` shows it without saying where to run it |

`target_dirs` can only be a subset of `['docs', 'cli']` (`cli/update.py:43`, `:219-220`), so joining it to the repository root cannot leave the root.

### 2.4 #24 (URLs are printed and logged)

| # | Claim | Verdict | Evidence |
|---|-------|---------|----------|
| 1 | `update.py` prints and logs `updates.source` | **Confirmed**. These are the only unredacted `update.py` output lines that contain the source or a URL (grep) | `cli/update.py:449-450` (`Downloading zip file from`), `:398` (`Invalid GitHub repository URL`) |
| 2 | `create_repo.py` prints and logs `--source` and repository URLs | **Confirmed** | `cli/create_repo.py:232-233`, `:270-271`, `:438-439`, `:461-462`, `:708-709`, `:730-731`, `:1271`, `:1698-1699` (and `:489-490` writes the clone URLs into the seeded README) |
| 3 | `deploy.py` logs the template URL | **Confirmed** | `cli/deploy.py:1743` |
| 4 | `config.py` logs template S3 locations | **Partially confirmed**. Log file only, not the console | `cli/config.py:1588`, `:2371`, `:2404` (`Log.warning`) |
| 5 | Exception text in `update.py` is redacted since v0.2.1 | **Confirmed** | `_redact()` and `_redacted_traceback()`, `cli/update.py:79-133` |
| 6 | The docs do not warn about credentials in URLs | **Confirmed**. No match in `docs/` or `README.md` |
| 7 | "Admin documentation for `defaults/settings.json`" | In this repository that is `README.md:242` (ships to new installs only) and the `update.py -h` epilog (`cli/update.py:890-1012`, updated by `update.py`). The Atlantis documentation repository is outside this repository |
| 8 | Suggested wording: use "a pre-signed S3 URL with a short expiry" | **Not confirmed as applicable.** Neither script accepts an HTTPS S3 URL. `update.py` accepts only `https://github.com/`, `s3://`, or `/` (`cli/update.py:227`). `create_repo.py` accepts `s3://...zip` or `github.com` URLs (`cli/create_repo.py:227-271`). `s3://` URIs carry no credentials; S3 access uses the AWS CLI profile. The docs must not suggest a URL form the scripts reject (Decision 14) |

No runtime verification remains open.

## 3. Current state

- **Extraction loop** (`cli/update.py:570-611`). For each member under `<zipped_dir><target_dir>/`: build `dest_path` relative to the current directory (`:580`), apply the string-prefix traversal check (`:583-585`), create the parent directory (`:588`), compute shortened paths for log lines (`:590-591`), skip disallowed extensions (`:594-596`), then write the file (`:599-605`) or log `Would extract ... (DRYRUN)` (`:606-607`). Exceptions are logged and counted (`:609-612`). After the loop, a non-zero count prints `_get_extraction_failure_lines()` (`:156-179`) and returns `False`. Raw member names appear in output at `:596`, `:603`, `:607`, and `:610`.
- **Why the order is what it is.** `git blame`: the loop and `makedirs` date from 2025-03-25 (`c667884e`). The extension check was inserted after `makedirs` on 2025-03-26 (`de153265`), and the dry-run branch on 2025-03-28 and 2025-03-29 (`f15821a8`, `204c6f18`). Nothing was moved deliberately. The current-directory base predates #13, which anchored git on the root but did not touch extraction.
- **Directory entries.** GitHub zips contain directory entries (names ending in `/`). Today `cli/lib/` creates `cli/` and is logged as `Skipping file based on extension`.
- **Dry-run flow** (`main()`, `cli/update.py:1049-1170`). Interactive: "Type 'UPDATE'" (`:651-659`), pull prompt and `git pull` (`:661-695`), download to the system temporary directory (`:429-508`), "Type 'CONTINUE'" (`:835-882`), `update_from_zip()`, then `push_changes()` with its prompts. Headless skips every prompt and pulls, commits, and pushes. `--dryrun` only changes the write inside the loop. The log file is written under `<repo root>/cli/logs/` (gitignored, #26).
- **Redaction.** `_redact()` (`cli/update.py:97-115`) applies three compiled regular expressions defined just above it (`:76-95`): URL user info (`scheme://user:pass@` becomes `scheme://***@`), values of query parameters whose names contain `token`, `signature`, `secret`, `password`, `credential`, `auth`, or `key`, and standalone AWS access key IDs, GitHub tokens (`ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_`, `github_pat_`), and bearer tokens. `tests/test_update_redaction.py` has 7 tests, including the console and log paths of `download_zip()`.
- **Prior decisions to keep.** #19 (spec `0-0-23-update-py-always-exits-with-status-0-even-when`, locked) defines exit statuses and counts a rejected member as a failure. Its design left #22 and #23 for later (`design.md:762-763`). #13 requires `main` and anchors git on the root.
- **Existing tests that encode current behavior.** `tests/test_update_from_zip.py` uses `monkeypatch.chdir(tmp_path)` and expects files under `tmp_path/cli`. It asserts the exact restore text. `tests/test_update_exit_status.py:420-462` runs the real script with `--headless --dryrun` via `runpy`, mocks `subprocess.run`, and expects exit 0 for an applied dry run.
- **Versioning.** `cli/update.py` is `v0.2.1/2026-12-22`. Edits made on 2026-12-22 leave it unchanged. On a later date it becomes `v0.2.2/<date>` (PATCH: fixes, no new option). No other script or library changes.

## 4. Review

### 4.1 Security

- **Trust boundary.** Zip member names and contents come from the configured source. They are untrusted data even though admins choose the source.
- **#22.** Resolved-path containment closes the sibling-prefix escape. `Path.resolve()` also follows symlinks, so a member written through a symlink inside `cli/` that points outside is now rejected (today `abspath` does not follow it). Absolute member names and backslash separators on Windows are caught the same way. The containment check stays ahead of the extension check, so a traversal member of any extension still counts as a failure, as #19 requires.
- **#25.** Creating directories only after both checks means a rejected or skipped member creates nothing, which also removes the directory side effect of #22 in dry runs.
- **#23.** Anchoring on the root ends silent writes into whatever directory the user is in, and ends the case where a stray `cli/cli/` tree is committed and pushed to `main`.
- **Dry run and git.** Today a dry run can push unrelated local changes to `main`. The read-only dry run (Decision 11) removes that.
- **Member names in output.** Escaping (Decision 13) stops a crafted member name from sending terminal control characters to the console or into CI logs.
- **#24.** The docs warning is the main control. `_redact()` on the two source lines (Decision 12) limits exposure in `update.py`. In practice `update.py` sources rarely carry credentials, because user info in a GitHub URL fails validation (`https://user:token@github.com/...` does not start with `https://github.com/`) and `s3://` URIs carry none. Redaction still covers a token in a query string or path. `_redact()` is pattern based and only catches the forms listed in Section 3. The docs warning covers the rest.
- **Disclosure.** All four issues are already public. #22 is hardening with no known incident. No special handling of this PLAN is needed.
- **IAM.** No change.

### 4.2 Software engineering

- **One rewrite of the loop body.** All three code issues touch `:578-610`. Order inside the loop: compute `base = (repo_root / target_dir).resolve()` once per target directory, resolve the destination, check containment, check the extension, then either create the parent and write, or log the dry-run line.
- **Helpers.** A small private containment helper and a small private member-name escape helper keep the loop readable and are unit-testable. They follow `RepositoryCreator._resolve_member_path()` and `RepositoryCreator._escape_member_name()` but stay in `update.py`, so no second script or library changes.
- **Edge cases.** The `cli/` entry itself resolves to the base and is skipped by extension. A top-level file (`cli/x.py`) needs `cli/` to exist; creating the parent covers it. Nested parents are created on the first written file.
- **Dry-run flow.** The change is in `main()` and `GitOperationsManager`. Exit status of a clean dry run stays 0, and a dry run with failed members stays 1, as #19 defined.
- **Restore text.** `_get_extraction_failure_lines()` takes the repository root so it can print `git -C <root>` commands. It is private, so its signature can change.
- **Redaction maintenance.** Decision 12 adds no new function. It wraps two existing f-strings in the existing `_redact()`. Adding a new secret form later means adding one alternative to one of the three patterns and one test case in `tests/test_update_redaction.py`.
- **Tests.**
  - `tests/test_update_from_zip.py`: patch `Git.get_repo_root` to a temporary root and run from a different current directory, so tests prove #23. Assert no new directories for a dry run, a skipped extension, and a rejected member. Add sibling-prefix (`cli/../cli-other/x.py`), absolute member, normal nested member, run-from-subdirectory, and control-character member name cases. Update the expected restore text.
  - `tests/test_update_exit_status.py:420-462`: with #23, the real script extracts into the real repository. Every non-dry-run flow test must patch `lib.gitops.Git.get_repo_root` (or equivalent) so it never writes into the checkout. Tighten the "may create the empty target directory" assertion. Assert that a dry run calls no `git pull`, `git add`, `git commit`, or `git push`, and shows no prompt.
  - `tests/test_update_redaction.py`: the `Downloading zip file from` and `Invalid GitHub repository URL` lines are redacted in console and log.
- **Documentation.** `docs/SCRIPT-GUIDE.md` (`update.py` section and four script sections), `README.md:242` settings section, the `--dryrun` help text (`:911`, `:1039`), the `update.py -h` settings block, the `update_from_zip()` and `_get_extraction_failure_lines()` docstrings, and `CHANGELOG.md`.
- **Backward compatibility.** Running from the root behaves as before. Running elsewhere now updates the repository instead of the current directory. A dry run no longer prompts, pulls, commits, or pushes. Headless CI jobs that used `--dryrun` to pull or push stop doing so; the CHANGELOG says this.

### 4.3 Cloud engineering

- `update.py` runs on a workstation or in a CI job against the SAM config repository. No AWS resources, templates, IAM, or cost change. A dry run still signs in to AWS and downloads the zip (S3 `GetObject` or GitHub), which is needed to list what would change.
- **CI logs.** Headless runs in CI retain stdout and stderr. The #24 warning and the redacted source lines apply there.
- **Rollout.** `update.py` replaces itself from the zip, so the first run that installs this fix still runs the old code: it extracts relative to the current directory, uses the old traversal check, and (if `--dryrun`) still pulls and pushes. Later runs use the new code. The CHANGELOG recommends running that installing update from the repository root without `--dryrun`.
- **Rollback.** Revert the change. No stored data changes.

## 5. Gaps and observations

- The spec directory is named for #25 but covers four issues. It stays as is (Decision 7).
- Leftovers from earlier runs: empty directories from dry runs and skipped members, stray `cli/` and `docs/` trees in whatever directory the script was run from (#23), and possibly committed `cli/cli/` or `cli/docs/` trees. The CHANGELOG action lists them with `find` and `git ls-files` and does not delete them (Decision 5).
- `docs/` is updated by `update.py`; `README.md` is not. The settings warning in `README.md` reaches new installs only, so the same warning also goes in `docs/SCRIPT-GUIDE.md` (Decision 8).
- Spin-offs confirmed (Section 9, Decision 15): the `~/downloaded.zip` help example, the Atlantis documentation repository warning, and a shared redaction helper for the other scripts.

## 6. Proposed approach

Phases can be one change or separate commits. Each phase leaves the test suite green.

**Phase 1: extraction loop (#23, #22, #25 directories, member-name escaping)** in `UpdateManager.update_from_zip()`:
1. For each target directory, resolve `base = (Git.get_repo_root() / target_dir).resolve()`.
2. Resolve each member's destination under `base` through a private helper, and raise the existing `ValueError("Attempted path traversal in zip file")` unless it is inside `base` (`Path.is_relative_to`).
3. Check the extension after containment, unchanged.
4. In a normal run, create the parent directory and write the file. In a dry run, log the `Would extract` line only. Nothing else creates directories.
5. Escape every member name before it is printed or logged (the `Skipping`, `Extracting`, `Would extract`, and `Failed to extract` lines), with a private helper that follows `RepositoryCreator._escape_member_name()`: `repr()` of the name, truncated with `...` past a fixed length.
6. `_get_extraction_failure_lines()` takes the repository root and prints `git -C <root> checkout -- <target_dirs>` and `git -C <root> status`, with the root quoted for the shell (`shlex.quote`). The dry-run case still prints only the count line.
7. Update the docstrings of `update_from_zip()` and `_get_extraction_failure_lines()`.
8. Update `tests/test_update_from_zip.py` as in Section 4.2.

**Phase 2: read-only dry run (#25, Decisions 6 and 11)** in `main()` and `GitOperationsManager`:
1. With `--dryrun`, skip the `Type 'UPDATE'` and `Type 'CONTINUE'` prompts, `git pull`, and `push_changes()` (no `git status`, `git add`, `git commit`, or `git push`). Print one `(DRYRUN)` line in place of each skipped git step, stating what a real run would do.
2. A dry run still signs in to AWS, downloads the zip to the system temporary directory and removes it, and writes the log under `cli/logs/`. It creates and changes no other file or directory in the repository.
3. Exit 0 when every member would extract, and 1 otherwise, as #19 defined.
4. Update the `--dryrun` help text (`cli/update.py:911`, `:1039`) to say it shows what would be extracted and does not prompt, pull, write files or directories, commit, or push.
5. Update `tests/test_update_exit_status.py` as in Section 4.2, including the `Git.get_repo_root` patch for non-dry-run flows.

**Phase 3: URLs in output (#24)**:
1. Pass the `update.py` lines at `:398` and `:449-450` through `_redact()`. Add tests in `tests/test_update_redaction.py`.
2. Add a short warning to `docs/SCRIPT-GUIDE.md` in the `create_repo.py`, `config.py`, `deploy.py`, and `update.py` sections, and to the `defaults/settings.json` section of `README.md`. Content: URLs and locations given to the scripts (`--source`, `updates.source`, template locations) are printed and written to `cli/logs/`; CI systems keep console output; do not put tokens, passwords, or access keys in a URL; authenticate with the AWS CLI profile for `s3://` locations and the GitHub CLI login for GitHub. The warning does not suggest pre-signed HTTPS URLs (Decision 14). The `update.py` section notes that its source lines are redacted, and that redaction only catches known forms.
3. Add one line with the same rule to the `Settings (defaults/settings.json)` block of the `update.py -h` epilog.

**Phase 4: documentation and CHANGELOG**:
1. `docs/SCRIPT-GUIDE.md` `update.py` section: files always go to the repository's `cli/` and `docs/` regardless of the current directory; what a dry run does and does not do; the restore commands in the plain form, run at the repository root, with a note that the script prints a `git -C` form that works from any directory.
2. `CHANGELOG.md` under `v0.0.23 (unreleased)`:
   - `### Security`: #22 (resolved-path containment, symlinks now followed) and member-name escaping.
   - `### Fixed`: #23, and #25 (no directories for dry runs or skipped members; dry run no longer prompts, pulls, commits, or pushes, which changes headless CI jobs that used `--dryrun`).
   - A docs entry for #24 and the redacted `update.py` source lines.
   - Each names `Script: update.py v0.2.1` (or `v0.2.2` if it lands later), links this spec, and says "addresses #N".
   - The first-run note from Section 4.3 and the admin action from Section 5: commands that list empty directories under `cli/` and `docs/` (`find cli docs -type d -empty`), stray `cli/` and `docs/` trees outside the repository root, and committed `cli/cli/` or `cli/docs/` trees (`git ls-files -- 'cli/cli/*' 'cli/docs/*'`). No deletion commands.
3. Set `VERSION` per Section 3.

**Alternatives considered**

- **Fix each issue in its own spec.** Rejected by the maintainer (Decision 4): three edits to the same lines.
- **Keep `makedirs` and guard it with `not dryrun and is_allowed_file()`.** Repeats the extension check. Rejected.
- **`os.path.commonpath` or a trailing `os.sep` for #22.** Works, but does not follow symlinks and differs from `create_repo.py`. Rejected for consistency.
- **`os.chdir(Git.get_repo_root())` at the start of `main()` for #23.** Smaller diff, but a process-wide side effect that hides the dependency and affects later code and tests. Rejected.
- **Plain restore commands with a "run at the root" line.** Rejected in Q5 for the `git -C` form.
- **Shared redaction helper in `cli/lib/` now.** Spun off (Decision 15).

## 7. Related improvements

| Item | Class (Include / Spin off / Note) | Rationale | Effort | Risk |
|------|-----------------------------------|-----------|--------|------|
| Tests for no new directories, sibling prefix, absolute member, run from a subdirectory | Include | Proves all three code fixes | S | Low |
| Patch `Git.get_repo_root` in non-dry-run flow tests | Include | After #23, an unpatched flow test would write into the checkout | S | Low |
| Docstrings and `--dryrun` help text | Include | Keep documented behavior accurate | S | Low |
| Redact the `update.py` lines that print the source | Include (Q6) | Existing helper, two lines | S | Low |
| Escape member names in `update.py` output | Include (Q7a) | Same lines, untrusted zip | S | Low |
| `~/downloaded.zip` example in `update.py -h` is rejected by validation (`cli/update.py:227`, no `expanduser`) | Spin off (Q7b) | Help text and validation disagree; fix is a separate choice | S | Low |
| Same URL warning in the Atlantis documentation repository | Spin off (Q7c) | Outside this repository | S | Low |
| Shared redaction helper for `create_repo.py`, `deploy.py`, `config.py` | Spin off (Q7d) | Moves `_redact` to `cli/lib/` and touches four scripts | M | Low |
| Directory entries log `Skipping file based on extension` | Note only | Log noise, unchanged | S | Low |

## 8. Risks and mitigations

| Risk | Mitigation |
|------|------------|
| A flow test writes into the real `cli/` after #23 | Patch `Git.get_repo_root` in every non-dry-run flow test; keep the existing `_snapshot_cli_files()` assertion |
| A normal run fails to create a needed parent directory | Create the parent immediately before the write; nested-directory test |
| An install with a symlink inside `cli/` or `docs/` that points outside now rejects those members | Unlikely in a SAM config repository. The error names the member, and the CHANGELOG states the stricter check |
| Headless jobs that relied on `--dryrun` to pull or push change behavior | CHANGELOG entry under Fixed with the new dry-run behavior |
| The first update run after release still uses the old code | CHANGELOG first-run note; run that update from the repository root without `--dryrun` |
| Redaction misses a secret form it has no pattern for | Docs warning tells admins not to put secrets in URLs at all; new forms are one pattern alternative plus a test |
| Escaped member names make log lines harder to read for ordinary names | `repr()` only adds quotes for ordinary names; same format as `create_repo.py` |
| Four issues in one change are harder to review | Phases in Section 6, one CHANGELOG entry per issue |

## 9. Locked decisions

| # | Decision | Rationale |
|---|----------|-----------|
| D1 | Create parent directories only in the branch that writes the file, after the containment and extension checks | Meets "a dry run creates nothing; skipped members create nothing". The order was accidental per `git blame` |
| D2 | Containment check runs before the extension check | Keeps #19's rule that a traversal member of any extension is a failure |
| D3 | No new `docs/` page | Changes go into existing sections of `docs/SCRIPT-GUIDE.md` |
| D4 | (Q1) Fix #22, #23, #24, and #25 in this spec, phased. #22 to #24 are read from GitHub, not imported | Maintainer answer: fewer round trips. All four are assigned and approved |
| D5 | (Q2, A) The CHANGELOG lists leftover directories and trees with commands and does not delete them | Matches the #26 entry. Admins may keep empty directories on purpose |
| D6 | (Q3, C) Fold the dry-run git behavior into this spec as a bug. A dry run must not create or change files or directories in the repository, and must not commit | Maintainer answer: an oversight, not a feature |
| D7 | Keep the spec directory name `0-0-23-update-py-dryrun-creates-target-directories` | Renaming adds churn. The header lists all four issues |
| D8 | The #24 warning goes in `docs/SCRIPT-GUIDE.md` (four script sections), `README.md` settings section, and the `update.py -h` epilog | `docs/` and `cli/` reach existing installs through `update.py`; `README.md` reaches new installs |
| D9 | Containment uses `Path.resolve()` and `is_relative_to()` in a private helper in `update.py` | Same approach as `create_repo.py` for #12; follows symlinks; no change to a second script |
| D10 | Anchor extraction on `Git.get_repo_root()` instead of changing the current directory | Explicit, matches the git commands, no process-wide side effect |
| D11 | (Q4, A) A dry run skips both confirmation prompts, `git pull`, and `push_changes()`, and prints a `(DRYRUN)` line per skipped git step. It still signs in to AWS, downloads to the system temporary directory, and writes the log under `cli/logs/` | Read-only for the repository per D6. The log is gitignored and needed for diagnosis |
| D12 | (Q6, B) Docs warning, plus `_redact()` on `cli/update.py:398` and `:449-450`. No new function | `_redact()` already exists with three patterns and tests. Maintenance is one pattern alternative and one test per new secret form |
| D13 | (Q7a) Escape member names in `update.py` output with a private helper that follows `create_repo.py` | Same lines as Phase 1; untrusted input reaches the console and CI logs |
| D14 | The #24 warning does not recommend pre-signed HTTPS URLs | Neither script accepts an HTTPS S3 URL (`cli/update.py:227`, `cli/create_repo.py:227-271`). S3 access uses the AWS CLI profile |
| D15 | (Q7b, 7c, 7d) Spin off: the `~/downloaded.zip` help example, the warning in the Atlantis documentation repository, and a shared redaction helper for the other scripts | Separable from this fix. Not created by this skill |
| D16 | (Q5, A) The script prints `git -C <quoted repo root> checkout -- <target_dirs>` and `git -C <quoted repo root> status`; the guide shows the plain form run at the repository root | Copy-paste works from any directory. The path is local to the user's machine |

## 10. Open questions and recommendations

No open questions.
