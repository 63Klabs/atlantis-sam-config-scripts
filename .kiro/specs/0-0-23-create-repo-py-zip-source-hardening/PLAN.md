# create_repo.py: validate the source zip before creating the repository, and limit zip size

> **Status**: Locked, 2026-12-23
> **Issues**: [#16](ISSUE-16.md), [#17](ISSUE-17.md) (indexed by [ISSUE.md](ISSUE.md))
> **Reviewed against**: `dev` at `1c63117` on 2026-12-23 (working tree clean apart from this spec directory)

## 1. Summary

Both issues change `RepositoryCreator` in `cli/create_repo.py` and come from the planning of the earlier containment fix (`0-0-21-create-repo-py-reject-zip-members-that-extract`, Decisions 4 and 5).

- **#17** moves the download and extraction of the source zip ahead of repository creation, so a bad or rejected source fails with exit status 1 before any repository exists.
- **#16** adds limits on member count, single-member size, and total uncompressed size, checked from the zip's central directory before anything is read or written. Defaults live in code and an admin can override them in `defaults/settings.json` (Decisions 1 and 2).

The two share one function (`_download_and_extract_into`), one call site (`create_and_seed_repository`), and one set of tests. #16 says a limit failure "follows the existing failure path (repository cleanup, exit status 1)". After #17 there is no repository at that point, so #16's failure path is #17's.

Items found during review are folded in: a size cap and a timeout on the compressed download, a real description in place of `"asdf"` for GitHub repositories (Decision 4), and honoring `?versionId=` on `s3://` sources (Decision 5).

The fix also removes a call the issues do not mention. The extraction failure branch calls `_delete_codecommit_repository()` (`cli/create_repo.py:813`). Once extraction runs before creation, that call would try to delete a repository this run did not create (Section 4.1).

## 2. Assessment of the issues

| # | Issue | Claim | Verdict | Evidence |
|---|-------|-------|---------|----------|
| 1 | 16 | No limit on member count, member size, or total uncompressed size | **Confirmed** | The loop at `cli/create_repo.py:762-791` iterates `zip_ref.filelist` with no checks. The only check is containment (`_resolve_member_path`, `:638`). |
| 2 | 16 | Each member is read fully into memory | **Confirmed** | `content = source.read()` at `:785`, then `write_bytes`. |
| 3 | 16 | Impact is low and limited to the user's workstation or runner, nothing is written outside the extraction directory | **Confirmed**, with one addition | Containment is enforced at `:638-672`. Memory use is larger than the issue implies: `_seed_collect_files` (`:818-870`) reads every extracted file into one list (`all_files`), so seeding holds the full uncompressed size in memory regardless of how extraction writes. |
| 4 | 16 | Checking `ZipInfo.file_size` for every member before reading anything is a sound basis for the limits | **Confirmed at runtime** | Scratch probe on Python 3.12.3, in memory only. A 20 MiB member (compressed to 20,499 bytes, ratio about 1,000:1) with the central directory size patched to 100 raised `BadZipFile: Bad CRC-32` on read, so a declared size smaller than the real size cannot make a read consume more than the declared size. A declared size larger than the real size reads the real size, which only makes the check stricter. A test pins this (Section 6.2). |
| 5 | 16 | Starter limits should leave headroom for `defaults/settings.json` starters | **Confirmed** | The four starters in `s3://63klabs/atlantis/app-starters/v2/` (public listing and download into a scratch directory, since removed) hold 54 to 104 members, 180 to 522 KiB uncompressed in total, and 39 to 170 KiB for the largest member. |
| 6 | 17 | `create_and_seed_repository` creates the repository and branches before downloading and extracting | **Confirmed** | `_create_repository()` `:281`, `_create_dev_test_branches()` `:299`, `_download_and_extract()` `:303`, `_seed_repository()` `:306`. |
| 7 | 17 | CodeCommit repositories are deleted automatically after a rejected source, GitHub repositories are kept unless prompted or `--cleanup-on-failure` | **Confirmed** | CodeCommit: `:813` (extraction) and `_seed_*` paths. GitHub: `_handle_github_seeding_failure` (`:1071`), called from the `except` at `:307`. |
| 8 | 17 | Expected behavior: a failed or rejected source exits 1 before any repository exists | **Feasible**, not a one-line move | Needs the changes in Section 6. Branch creation and the README (`_create_init_readme`, `:477`) use only `self.source` and the clone URLs, not the extracted files. |
| 9 | 17 | The reorder may change flows that rely on the repository existing first, for example the GitHub clone used for seeding | **Not confirmed (no such flow)** | The GitHub clone is created inside `_seed_repository_github` (`:942`) from the repository, after extraction, and the extracted directory is only read there. Branch creation uses the GitHub API and does not read extracted files. No `--source` form needs the repository (`_determine_source`, `:221`). |
| 10 | 17 | Tests that assert the call order must change | **Confirmed**, wider than named | `TestFlowUnchanged` (`tests/test_create_repo_zip_safety.py:1756`) asserts order. Tests that assert a CodeCommit delete or the GitHub failure handler after an extraction failure also encode the old order. See Section 5. |
| 11 | 16, 17 | #17's reorder removes the need for repository cleanup in #16's failure path | **Confirmed (cross-issue)** | #16 "Expected behavior" assumes the existing cleanup path. With #17 that path does not apply to extraction failures. |

**Needs runtime verification:** none outstanding. The Windows observation in #17 (rejected zip, repository created then deleted) matches the code path read here. It is not reproduced on Linux because it follows directly from the order at `:281-303`.

## 3. Current state

- **Flow** (`create_and_seed_repository`, `cli/create_repo.py:278-329`): `_create_repository()` runs outside the protected block, so its failure never offers cleanup. Then one `try` covers `_create_dev_test_branches()`, `_download_and_extract()`, and `_seed_repository()`. On GitHub any failure there calls `_handle_github_seeding_failure()`, then `_cleanup_github_clone()`, then re-raises. On success the dev to test merge runs.
- **Temp directory ownership** (`:677-699`): `_download_and_extract` creates the directory with `tempfile.mkdtemp()`, removes it on any failure, and hands it to the caller on success. `_seed_repository_codecommit` and `_seed_repository_github` remove it in their `finally` blocks. `_remove_temp_dir` ignores errors, so it is safe to call twice.
- **Extraction** (`:701-816`): downloads (S3 `download_file` `:714`, or `GitHubUtils.download_zip_from_url` `:733`), opens the zip, optionally strips a common prefix for GitHub sources, then for each member resolves the output path (containment check), reads the member whole, and writes it. Any exception goes to one handler that prints a message, deletes the CodeCommit repository, and exits 1.
- **Downloads**: `GitHubUtils.download_zip_from_url` (`cli/lib/gh_utils.py:284-311`) streams with `requests.get(url, stream=True)` and no `timeout` or size cap. `create_repo.py` is its only caller. `GitHubUtils.get_latest_release` (`:245`) also calls `requests.get` with no `timeout`; it runs from `_determine_source` when `--source` is a releases URL. The S3 path uses `download_file` with no size check. `parse_s3_url` (`:209`) keeps only `netloc` and `path`, so a `?versionId=` that `_determine_source` accepts (`:229`) is dropped and the current version is downloaded (checked with `urlparse`).
- **Repository descriptions**: CodeCommit uses `f'Repository seeded from {self.source}'` (`:435`), which reads `Repository seeded from None` when there is no source. GitHub passes the literal `"asdf"` (`:455`) to `gh repo create --description` (list arguments, no shell, `cli/lib/gh_utils.py:333-344`).
- **Why the order is what it is**: the earlier plan (`0-0-21-create-repo-py-reject-zip-members-that-extract`, Decisions 2 and 5) kept the order to avoid rewiring failure ownership while the two sibling 0.0.21 specs were fresh, and filed the reorder as #17. The sibling specs are implemented and committed, so that reason no longer holds.
- **Existing exists-check**: `main()` calls `repository_exists()` (`:1657`) before the starter prompt. Creation itself fails cleanly if the name is taken (CodeCommit `RepositoryNameExistsException` `:440`, `GitHubUtils.create_repo` failure `:455`).
- **Settings**: `RepositoryCreator.__init__` builds the AWS session first, then loads `defaults/settings.json` through `DefaultsLoader` (`:166-176`) and validates `provider` (`:181`), exiting 1 on bad values. `update.py` replaces only `cli/` and `docs/`, so `defaults/settings.json` is admin-owned and existing installs will not receive new keys.
- **Baseline**: `pytest tests/test_create_repo_*.py` passes, 228 tests (`.ve`, Python 3.12.3).

## 4. Review

### 4.1 Security

- **Trust boundary.** The source zip is attacker-influenced only when `--source` points at a zip the user does not control (an arbitrary `s3://.../*.zip`, a release asset, or an arbitrary GitHub `.zip` URL). Starters from the organization bucket are trusted as far as write access to that bucket is. Severity is low: availability of the user's own machine.
- **Declared sizes are a sound bound.** See claim 4. The check uses the declared sizes of all entries, and the count comes from `len(zip_ref.filelist)` (directory entries and duplicate names count).
- **Compressed download cap (Decision 4).** A limit on uncompressed size does not help if the compressed file already filled the disk. The download stops once it passes the effective `max_total_bytes` plus a fixed 16 MiB margin (D7). Deflate never grows data by more than a fraction of a percent, and zip writers fall back to stored entries, so a zip larger than that cannot pass the total check. The margin covers headers and the central directory for 10,000 members.
- **Timeouts (Decision 4).** `requests.get` without `timeout` can wait forever on a stalled connection. Both calls in `gh_utils.py` get a connect and read timeout (D8). A read timeout bounds each wait, not the total time; the byte cap bounds the total.
- **Repository deletion hazard introduced by the reorder.** `_download_and_extract_into` ends in `self._delete_codecommit_repository()` (`:813`). After the reorder, an extraction failure happens before `_create_repository`. That call would delete `self.repo_name`, which this run did not create. `main()` checked at `:1657` that the name was free, but the download now sits between the check and the creation, so a repository someone else created in that window would be deleted. **Fix:** remove the call from the extraction path (D2) and keep deletion only in steps that run after creation (`_seed_collect_files` `:866`, the `_seed_repository_*` handlers, branch creation `:570`). A test asserts that no delete call happens on an extraction failure.
- **Fail closed.** A limit violation stops the run and never skips members (D3). Invalid override values stop the run (D6).
- **Error text.** A violation names the limit and its value and, for a single member, the escaped member name through `_escape_member_name` (`:611`). The message does not repeat the source URL.
- **Description text (Decision 4).** The new GitHub description includes the source location, as CodeCommit's already does and as the `main` README already does (`:477-498`). The existing docs warning not to put credentials in URLs (`docs/SCRIPT-GUIDE.md:82`) covers it. The repository is created private (`create_repo(..., True, ...)`).
- **Settings override (Decision 1).** An override can only change limits by editing `defaults/settings.json`, which the admin owns. It can raise limits, which is the intent.
- **Disclosure.** Both issues describe low-impact hardening found by reading the code, with no exploit detail. The spec directory is in a public repository. No special handling is needed.

### 4.2 Software engineering

- **One function owns the limits.** Add `ZipLimitExceededError(ValueError)` beside `UnsafeZipMemberError` (`:120`) and a private `_check_zip_limits(...)` called once, before the first member is written. Naming follows `naming-conventions-python`. Google-style docstrings with Example (`documentation-standards-python`).
- **Placement.** Keep the helper in `create_repo.py`, next to `_resolve_member_path`. `update.py` is out of scope (Decision 3).
- **No chunked writes.** With a total cap, whole-member reads are bounded, and `_seed_collect_files` reads every file whole again anyway (D9).
- **Reorder mechanics.** Extraction moves to the top of `create_and_seed_repository`, outside the GitHub cleanup `try`. One `try/finally` that calls `_remove_temp_dir(temp_dir)` covers `_create_repository` failing, branch creation failing, `KeyboardInterrupt`, and normal completion. The second removal after seeding is a no-op.
- **Download changes.** `GitHubUtils.download_zip_from_url(url, zip_path=None, max_bytes=None)` gains an optional cap: reject early when `Content-Length` exceeds it, count bytes in `iter_content`, stop and raise when the count passes it. Both `requests.get` calls get `timeout=(10, 60)` (D8). The S3 path changes from `download_file` to `get_object` and streams `Body` with the same counter (D10). The parameter is optional, so other callers keep working.
- **S3 error handling changes with it.** `download_file` sends a HEAD first, so a denied request surfaces as a `ClientError` with code `403` and the current `AccessDenied` branch (`:716-722`) does not match; `tests/test_create_repo_zip_safety.py:1710` (`test_s3_403_propagates_without_generic_message_or_deletion`) pins that. `get_object` reports `AccessDenied`, and today's `AccessDenied` branch prints and then falls through to opening a missing zip. Replace both with one download-failure message and exit 1 (D10). After the reorder no repository exists at that point, so this only changes messages.
- **Description helper (Decision 4).** Add `_repository_description()` used by both providers: `Repository seeded from <source>` when a source is set, `Repository created by create_repo.py` otherwise, whitespace collapsed, capped at 200 characters (D11). This also fixes CodeCommit's `Repository seeded from None`.
- **Behavior that stays.** Every failure after the repository exists keeps its current handling: CodeCommit deletes, GitHub prompts or uses `--cleanup-on-failure`, the merge step stays non-fatal, `_cleanup_github_clone` behavior is unchanged.
- **Messages.** The containment message ends with "Nothing was seeded." (`:807`). After the reorder the true statement is that no repository was created. The new limit and download messages use the same ending.
- **Versions.** `cli/create_repo.py` `v0.3.0/2026-12-21` becomes `v0.4.0/<implementation date>` (MINOR: new settings keys and rejection behavior). `cli/lib/gh_utils.py` `v0.2.0/2026-11-14` becomes `v0.3.0/<implementation date>` (MINOR: new optional parameter). Per `ascs-cli-script-versioning`, compare each file's date on the day of the change.
- **Changelog.** Under `v0.0.23 (unreleased)`: **Security** (limits, download cap, timeouts), **Changed** (order, descriptions), **Added** (the `repositories.source_limits` setting), **Fixed** (`versionId` honored, with the `s3:GetObjectVersion` note), referencing this spec and `#16`, `#17`.
- **Docs.** Rewrite `docs/SCRIPT-GUIDE.md:84` (the order statement). Document the limits, their defaults, the download cap, and the override. Add `repositories.source_limits` to the README settings section (`README.md:242`). Update the `-h` epilog to say a rejected or failed source never creates a repository.

### 4.3 Cloud engineering

- **Topology.** No templates, IAM policies, or stacks change. Local script, S3 download, CodeCommit or GitHub calls.
- **IAM.** `get_object` needs `s3:GetObject`, the same permission `download_file` needs. A `--source` with `?versionId=` needs `s3:GetObjectVersion` instead (Decision 5, [GetObject](https://docs.aws.amazon.com/AmazonS3/latest/API/API_GetObject.html), "versionId"). For anonymous access to a public bucket, the bucket policy must grant `s3:GetObjectVersion` to anyone who pins a version. Starters from the organization list carry no `versionId`, so they are unaffected. Fewer `codecommit:DeleteRepository` calls happen in failure cases.
- **Fewer orphan resources.** A failed download (for example the S3 403 the earlier cleanup spec handled) no longer leaves a repository, and GitHub users no longer see the delete prompt for source failures.
- **Quotas.** CodeCommit allows 100 files per `create_commit` (the script batches 100) and 6 MB per file through the API ([CodeCommit quotas](https://docs.aws.amazon.com/codecommit/latest/userguide/limits.html)). Members between 6 MB and the 25 MiB default pass the limits and fail at commit, after the repository exists, and the existing handler deletes it. Noted in Section 7.
- **Rollout and rollback.** Users receive the change through `update.py`. An organization with a source above the defaults adds `repositories.source_limits` to `defaults/settings.json`. Rollback is `git revert` of the update commit.

## 5. Gaps and observations

- **Temp directory on creation failure:** neither issue says what happens to the extracted directory if `_create_repository` fails after extraction. Covered by the `try/finally` (Section 4.2).
- **Race, minor:** the time between `repository_exists()` (`:1657`) and creation grows by the download time. Creation already fails cleanly on an existing name.
- **Settings validation runs after the AWS session is built** (`__init__` order, Section 3). Validation sits beside the provider check, so an invalid override exits 1 after sign-in but before any S3 download or repository call (D6). Moving the settings load earlier is not needed.
- **`versionId` is dropped** for `s3://` sources (Section 3). Fixed in this spec (Decision 5). `_determine_source` uses `re.match`, so text after `.zip` other than `?versionId=` is also accepted; only the `versionId` query value is used, and other query parameters are ignored as today.
- **Tests that encode the old order, old deletion, or old download** (rewrite, not delete):
  - `tests/test_create_repo_zip_safety.py`: `TestFlowUnchanged` (`:1756`); `TestFailurePath` (`:777`; `test_codecommit_deletes_repository_once`, `test_github_run_calls_handler_once_and_reraises_exit_1`, `test_github_extraction_step_does_not_call_failure_handler`); `TestOtherFailuresUnchanged` S3 tests at `:1693` and `:1710`; the `_create_repository` mock at `:129`; the S3 stub that patches `download_file`.
  - `tests/test_create_repo_download_failure_cleanup.py`: `TestGithubDownloadFailure` (`:93`) expects the GitHub prompt and delete after a download failure; `TestCodeCommitUnchanged.test_extract_failure_deletes_via_codecommit_and_skips_github_cleanup` (`:292`).
  - `tests/test_create_repo_tempdir_cleanup.py`: `test_codecommit_bad_zip_deletes_repository_and_removes_temp_dir` (`:191`) and `test_codecommit_delete_failure_still_removes_temp_dir` (`:205`).
  - `tests/test_create_repo_byte_fidelity.py` patches `download_zip_from_url` (`:258`, `:439`, `:563`); the patched signature must accept `max_bytes`.
  - `tests/test_create_repo_codecommit_delete.py` and `tests/test_create_repo_merge.py` mock `_download_and_extract`, so they probably need only the call order adjusted. Verify while writing tasks.
  - `gh_utils` tests (`tests/test_gh_utils*.py`, `cli/lib/test_gh_utils_*.py`) need new cases for the cap and timeout.
  - Tests that stay valid: containment and message tests that call `_download_and_extract_into` directly, seeding paths, and the batch-failure delete tests.
- **Docs that go stale:** `docs/SCRIPT-GUIDE.md:84`, the "Nothing was seeded." text at `:807`, and the `-h` epilog notes on GitHub cleanup.

## 6. Proposed approach

### 6.1 Changes

All in `cli/create_repo.py` unless noted.

1. **Limits.** Module constants `SOURCE_ZIP_MAX_MEMBERS = 10_000`, `SOURCE_ZIP_MAX_MEMBER_BYTES = 25 * 1024 * 1024`, `SOURCE_ZIP_MAX_TOTAL_BYTES = 250 * 1024 * 1024`, and `SOURCE_ZIP_DOWNLOAD_MARGIN_BYTES = 16 * 1024 * 1024` (Decision 2, D7). Add `ZipLimitExceededError` and `_check_zip_limits(zip_ref, limits)`, called right after the zip opens, before the GitHub prefix scan. It checks entry count, then each entry's `file_size`, then the running total, and raises on the first violation with the limit name and value (and the escaped member name for the per-member limit).
2. **Settings override (Decision 1).** Optional `repositories.source_limits` in `defaults/settings.json` with any of `max_members`, `max_member_bytes`, `max_total_bytes`. Missing keys use the defaults. Validate in `__init__` beside the provider check: the value must be an object, keys must be known, values must be integers greater than 0 (booleans rejected). An invalid value prints which key is wrong and exits 1 (D6). The effective limits are stored on the instance.
3. **Download cap and timeouts (Decision 4).** In `cli/lib/gh_utils.py`, add `max_bytes=None` to `download_zip_from_url` and `timeout=(10, 60)` to both `requests.get` calls (D8). In `create_repo.py`, replace `download_file` with a streamed `get_object` that counts bytes (D10). Both use the cap `max_total_bytes + SOURCE_ZIP_DOWNLOAD_MARGIN_BYTES`. A failed or oversized download prints one message and exits 1.
4. **`versionId` (Decision 5).** `parse_s3_url` also returns the `versionId` query value (or `None`), parsed with `urllib.parse.parse_qs`. `get_object` receives `VersionId` only when one is present. The download message names the version when one is used. Docs state that pinning a version needs `s3:GetObjectVersion`.
5. **Reorder (#17).** In `create_and_seed_repository`: `_download_and_extract()` first, outside the GitHub cleanup `try`. Then `_create_repository()`, then the existing `try` with `_create_dev_test_branches()` and `_seed_repository(temp_dir)`. Wrap the body in `try/finally: self._remove_temp_dir(temp_dir)`. Keep the merge step as is. With no source, only the repository and branches are created, as today.
6. **No deletion on extraction failure (D2).** Remove the `if self.provider == 'codecommit': self._delete_codecommit_repository()` branch at `:812-813`. Update the ownership comments at `:283-296` and `:814-815`.
7. **Messages.** Catch `ZipLimitExceededError` beside `UnsafeZipMemberError`. Limit, containment, and download failures end with "No repository was created."
8. **Descriptions (Decision 4).** Add `_repository_description()` (D11) and use it in `_create_repository_codecommit` (`:435`) and `_create_repository_github` (`:455`).
9. **Versions, changelog, docs.** As in Section 4.2.

### 6.2 Tests

- Limits: at the limit passes, one over fails, for each of count, member size, and total size. Directory entries and duplicate names count. Nothing is written when a limit fails.
- The declared-size probe from claim 4 as a pinned test: declared smaller than real raises `BadZipFile`; declared larger reads the real size.
- Settings: each key overrides its default; a partial object keeps the other defaults; unknown key, non-integer, boolean, zero, and negative values exit 1 before any download or repository call.
- Download cap: GitHub with `Content-Length` over the cap fails before reading; GitHub without `Content-Length` stops once the count passes the cap; S3 stream stops at the cap; a download at the cap passes. Partial files are removed with the temp directory.
- Timeouts: both `requests.get` calls receive `timeout=(10, 60)` (mocked).
- `versionId`: `parse_s3_url` returns the version for `?versionId=abc` and `None` without it; `get_object` receives `VersionId` only when present; a denied versioned request (code `AccessDenied`) prints the download failure message and exits 1 with no repository created.
- Order: with an extraction or download failure, neither `_create_repository` nor `_create_dev_test_branches` is called, for both providers. With `_create_repository` failing after a successful extraction, the extracted directory is removed.
- No `_delete_codecommit_repository` call and no GitHub failure handler call on an extraction or download failure; both still fire for seeding failures (existing tests).
- Descriptions: with a source, both providers receive `Repository seeded from <source>`; without, `Repository created by create_repo.py`; long or multi-line sources are collapsed and capped at 200 characters.
- Property-based test over generated member lists: the limit check accepts exactly the lists whose count, max, and sum are within limits (the suite already uses `hypothesis`).
- Run `pytest tests/test_create_repo_*.py`, the `gh_utils` tests, and the full suite before finishing.

### 6.3 Alternatives considered

| Alternative | Why not |
|-------------|---------|
| Keep the order and add limits only | Leaves #17 open and keeps the failure path the limits would have to use. The same tests would change twice. |
| Validate the zip in `main()` before creating the creator | Needs the AWS session and S3 client that `RepositoryCreator.__init__` builds, and spreads the flow across two places. |
| Chunked member writes | Does not reduce peak memory while `_seed_collect_files` loads every file. |
| Compression ratio limit | Declared-size limits already bound consumption (claim 4). |
| Separate `max_download_bytes` setting | A zip larger than the total plus margin cannot pass the total check, so a fourth number adds tuning without protection (D7). |
| `head_object` before `download_file` for the S3 cap | Two requests, and the object can change between them unless versioned. Streaming `get_object` checks the bytes actually received. |
| Per-provider per-member caps (CodeCommit 6 MB, GitHub 100 MB) | Provider rules belong to the provider. Noted in Section 7. |

### 6.4 Design decisions

| # | Decision | Rationale |
|---|----------|-----------|
| D1 | #16, #17, and the Decision 4 items are implemented in one spec, with the reorder first in the task list. | They share the function, the failure path, and the tests. |
| D2 | The extraction failure branch no longer deletes a CodeCommit repository. | Without this the reorder can delete a repository the run did not create (Section 4.1). |
| D3 | Limits use declared sizes from the central directory and fail the whole run on the first violation. | Verified bound (claim 4). Skipping members would seed a partial starter. |
| D5 | The limit helper stays in `create_repo.py`. | `update.py` is out of scope (Decision 3). |
| D6 | An invalid `repositories.source_limits` value exits 1, checked beside the provider check, before any download or repository call. | Matches existing settings validation. Falling back silently would hide a typo that lowers or raises a limit. |
| D7 | The download cap is the effective `max_total_bytes` plus 16 MiB, not a separate setting. | Compressed size cannot meaningfully exceed uncompressed size, so the margin only covers zip headers. One fewer number to document. |
| D8 | Both `requests.get` calls in `gh_utils.py` use `timeout=(10, 60)` seconds (connect, read). | Bounds a stalled connection. `get_latest_release` is the same class of call in the same library as the download. |
| D9 | No chunked member writes. | Section 4.2. |
| D10 | The S3 download uses a streamed `get_object` with a byte counter, and every download failure prints one message and exits 1. | Lets the cap stop the transfer. Replaces an `AccessDenied` branch that does not match the HEAD-based `403` and falls through. |
| D11 | Both providers use `_repository_description()`: `Repository seeded from <source>` or `Repository created by create_repo.py`, whitespace collapsed, at most 200 characters. | Replaces `"asdf"` and CodeCommit's `seeded from None`. GitHub's description length limit was not confirmed; 200 characters is a conservative cap. |


## 7. Related improvements

| Item | Class (Include / Spin off / Note) | Rationale | Effort | Risk |
|------|-----------------------------------|-----------|--------|------|
| Remove `_delete_codecommit_repository()` from the extraction failure path | Include (D2) | Required for the reorder to be safe. | S | Low |
| Update stale messages and docs (`:807`, `docs/SCRIPT-GUIDE.md:84`, `-h` epilog, README settings) | Include | Keeps documentation accurate (`documentation-standards-common`). | S | Low |
| Cap and timeout on the compressed download | Include (Decision 4, D7, D8, D10) | Folded in by your answer. | M | Low |
| Replace the `"asdf"` GitHub description, and fix CodeCommit's `seeded from None` | Include (Decision 4, D11) | Folded in by your answer. The CodeCommit text uses the same helper. | S | Low |
| `?versionId=` dropped from `s3://` sources | Include (Decision 5) | Same call as the S3 download rewrite. | S | Low |
| Limits in `update.py` | Dropped (Decision 3) | The zip is the software being installed. | - | - |
| CodeCommit rejects files over 6 MB at commit time, after the repository exists | Note only | Existing handlers delete the repository. A per-provider check could be added later. | S | Low |
| `_seed_collect_files` holds all file contents in memory | Note only | Bounded by the total limit. | - | - |
| Starter-less runs skip extraction | Note only | Unchanged. The reorder applies only when a source exists. | - | - |

## 8. Risks and mitigations

| Risk | Mitigation |
|------|------------|
| Defaults block an organization's larger source after `update.py` | `repositories.source_limits` override (Decision 1), generous defaults (Decision 2), and a changelog note naming the keys. |
| Reorder breaks a failure path that tests did not cover | Tests for each provider and each failure point (Section 6.2). Full suite run. |
| Temp directory leaks when creation fails after extraction | One `try/finally` in `create_and_seed_repository`, with a test. |
| Deleting a repository the run did not create | D2, with a test that fails if the delete call returns on the extraction path. |
| Switching S3 from `download_file` to `get_object` changes error text and loses parallel ranged downloads | Downloads are capped near 266 MiB, so a single stream is adequate. Error text is covered by rewritten tests. |
| `timeout=(10, 60)` too short on a slow link | The read timeout applies per wait for data, not to the whole transfer. |
| `zipfile` behavior differs on another Python version | The pinned test (claim 4) runs on the contributor's and CI's Python. |
| Users who pin `versionId` without `s3:GetObjectVersion` start getting a 403 | Changelog **Fixed** entry and `docs/SCRIPT-GUIDE.md` name the permission. Starters are unaffected. |

## 9. Locked decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Q1, option B. Limits are code constants used as defaults, with an optional override in `defaults/settings.json` under `repositories.source_limits` (`max_members`, `max_member_bytes`, `max_total_bytes`). | Existing installs have no key, so defaults must live in code. `update.py` overwrites `cli/`, so the settings file is the only place an admin can raise a limit. |
| 2 | Q2, option A. Defaults are 10,000 members, 25 MiB per member, and 250 MiB total. | About 50 times the largest starter in total size and 150 times in member size. Peak memory during seeding stays near a quarter of a GiB. Decision 1 covers exceptions. |
| 3 | Q3, option A. The limits do not apply to `update.py`, and no issue is filed. | `update.py` installs code the user then runs, from a source the admin configured, so a size limit protects little. It also replaces itself, which makes changes costly. |
| 4 | Q4, option C. Both review findings are folded into this spec: the download size cap and timeouts (`cli/lib/gh_utils.py` and the S3 download), and the GitHub repository description. | User's choice. The download cap shares the limits and failure path. The description fix is small and in the same creation code. Details in D7, D8, D10, D11. |
| 5 | Q5, option A. `s3://` sources honor `?versionId=`: the value is parsed and passed to `get_object` as `VersionId`. | The rewrite touches the same call, and today a different object than the one requested is downloaded silently. Residual risk: users who pin a version need `s3:GetObjectVersion` (Section 8). |
| 6 | Design decisions D1 to D11 (Section 6.4) were accepted without veto on 2026-12-23. | Proposed with the answers to Q1 to Q4. |

## 10. Open questions and recommendations

No open questions.
