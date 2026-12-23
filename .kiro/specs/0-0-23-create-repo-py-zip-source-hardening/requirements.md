# Requirements: create_repo.py Validates the Source Zip Before Creating the Repository, and Limits Its Size

## Introduction

`RepositoryCreator` in `cli/create_repo.py` creates the repository before it downloads and extracts the source zip, and it extracts the zip without any size limit. The decisions behind these requirements are locked in [PLAN.md](PLAN.md).

- [Issue #17](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/17) ([ISSUE-17.md](ISSUE-17.md)): the repository and its `main`, `test`, and `dev` branches exist before the source is downloaded. A missing, unreadable, invalid, or rejected source has to be cleaned up afterwards. CodeCommit repositories are deleted, and GitHub repositories are kept unless the user answers the delete prompt or passes `--cleanup-on-failure`.
- [Issue #16](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/16) ([ISSUE-16.md](ISSUE-16.md)): extraction has no limit on member count, member size, or total uncompressed size, and each member is read whole into memory.

Review found more in the same code, folded in by PLAN.md Decisions 4 and 5:

- The compressed download has no size cap, and the two `requests.get` calls in `cli/lib/gh_utils.py` have no timeout.
- GitHub repositories are created with the description `asdf`, and a CodeCommit repository with no source gets `Repository seeded from None`.
- An `s3://` source with `?versionId=` is accepted, but the version is dropped and the current object is downloaded.

The fix downloads and extracts the source first, checks limits from the zip's central directory before anything is written, caps the download, and creates the repository only after the source is ready. The extraction failure path stops deleting CodeCommit repositories, because after the reorder no repository exists at that point.

## Terminology

- **Source** - the zip given by `--source` or chosen from the application starter list. Stored in `self.source` with its type in `self.source_type` (`s3` or `github`). Source zips and their member names and contents are untrusted input.
- **Download step** - fetching the source into `<temp dir>/source.zip`: the S3 branch or the GitHub branch at the top of `_download_and_extract_into()`.
- **Extraction step** - opening `source.zip` and writing its members into the temporary directory, the rest of `_download_and_extract_into()`.
- **Preparation** - the download step and the extraction step together, run by `_download_and_extract()`.
- **Repository steps** - `_create_repository()`, `_create_dev_test_branches()`, `_seed_repository()`, and the dev to test merge, in `create_and_seed_repository()`.
- **Entry** - one item of `zip_ref.filelist` (`zipfile.ZipInfo`), including directory entries. Its **declared size** is `ZipInfo.file_size`.
- **Effective limits** - the three limits in use for a run: the defaults in 3.1, replaced key by key by `repositories.source_limits` in `defaults/settings.json` (section 4).
- **Download cap** - the effective `max_total_bytes` plus `SOURCE_ZIP_DOWNLOAD_MARGIN_BYTES` (16 MiB).
- **No-repository ending** - the text ` No repository was created.` at the end of a console error line.

---

## Requirements

### 1. Prepare the source before creating the repository (#17)

1.1 WHEN a source is set THEN `create_and_seed_repository()` SHALL run preparation first, and SHALL then run `_create_repository()`, `_create_dev_test_branches()`, `_seed_repository(temp_dir)`, and the dev to test merge (or the `--skip-test-merge` notice), in that order
1.2 WHEN no source is set THEN `create_and_seed_repository()` SHALL CONTINUE TO run only `_create_repository()` and `_create_dev_test_branches()`
1.3 WHEN preparation fails for any reason, including a limit violation (section 3), a download failure (sections 5 and 6), an unsafe member, or an invalid zip THEN the script SHALL exit with status 1, and SHALL NOT call `_create_repository()`, `_create_dev_test_branches()`, `_seed_repository()`, `_handle_github_seeding_failure()`, or `_delete_codecommit_repository()`
1.4 Preparation SHALL run outside the `try` block in `create_and_seed_repository()` that calls `_handle_github_seeding_failure()`. That block SHALL CONTINUE TO cover `_create_dev_test_branches()` and `_seed_repository()`, with today's behavior on failure
1.5 After preparation succeeds, `create_and_seed_repository()` SHALL remove the extracted directory on every exit path, including a failure of `_create_repository()`, a failure of `_create_dev_test_branches()`, a `KeyboardInterrupt`, and normal completion. Removal SHALL use `_remove_temp_dir()`, and a second removal after `_seed_repository()` has already removed the directory SHALL NOT be an error
1.6 WHEN `_create_repository()` fails after preparation succeeded THEN its existing messages and exit status SHALL stay as they are, and no cleanup SHALL be offered (today's behavior)
1.7 `_download_and_extract()` SHALL CONTINUE TO remove its temporary directory when preparation fails, and to hand it to the caller when preparation succeeds
1.8 The comments in `create_and_seed_repository()` and `_download_and_extract_into()` that describe failure and temporary directory ownership SHALL be updated to the new order

### 2. No repository deletion on preparation failure (PLAN.md D2)

2.1 The extraction failure handler in `_download_and_extract_into()` SHALL NOT call `_delete_codecommit_repository()`
2.2 Deletion on failure SHALL CONTINUE TO happen in the steps that run after the repository exists: `_create_dev_test_branches_codecommit()`, `_seed_collect_files()`, `_seed_repository_codecommit()`, and the GitHub failure handler, with today's behavior

### 3. Zip limits (#16)

3.1 `cli/create_repo.py` SHALL define these module constants (PLAN.md Decision 2 and D7):

| Constant | Value | Settings key |
|---|---|---|
| `SOURCE_ZIP_MAX_MEMBERS` | `10_000` | `max_members` |
| `SOURCE_ZIP_MAX_MEMBER_BYTES` | `25 * 1024 * 1024` | `max_member_bytes` |
| `SOURCE_ZIP_MAX_TOTAL_BYTES` | `250 * 1024 * 1024` | `max_total_bytes` |
| `SOURCE_ZIP_DOWNLOAD_MARGIN_BYTES` | `16 * 1024 * 1024` | none |

3.2 `cli/create_repo.py` SHALL define `ZipLimitExceededError(ValueError)` next to `UnsafeZipMemberError`, with a Google-style docstring and Example. Its message SHALL be safe to print as is
3.3 A private method `_check_zip_limits()` SHALL check the entries of an open zip against the effective limits. The extraction step SHALL call it once, immediately after the zip is opened and before the GitHub common-prefix scan and before any directory or file is created
3.4 `_check_zip_limits()` SHALL use only the central directory (`zip_ref.filelist` and declared sizes). It SHALL NOT read member data (PLAN.md D3)
3.5 `_check_zip_limits()` SHALL count every entry, including directory entries, the GitHub root directory entry that extraction skips, and entries with duplicate names
3.6 `_check_zip_limits()` SHALL check in this order and SHALL raise `ZipLimitExceededError` at the first violation:
- the entry count is greater than `max_members`
- then, for each entry in `zip_ref.filelist` order: its declared size is greater than `max_member_bytes`, or the running total of declared sizes is greater than `max_total_bytes`
3.7 A value equal to a limit SHALL pass
3.8 The `ZipLimitExceededError` message SHALL name the measured value, the limit, and the settings key that raises it, for example `zip has 10001 entries; the limit is 10000 (repositories.source_limits.max_members)`. For the per-member limit it SHALL name the member through `RepositoryCreator._escape_member_name()`. It SHALL NOT contain the source location
3.9 WHEN `ZipLimitExceededError` is raised THEN the extraction failure handler SHALL print `Source zip exceeds a limit: <message>. No repository was created.` with `Colorize.error`, SHALL log `Source zip exceeds a limit: <message>` with `Log.error`, and SHALL exit with status 1
3.10 A limit violation SHALL fail the whole run. Members SHALL NOT be skipped (PLAN.md D3)
3.11 Extraction SHALL CONTINUE TO read each member whole and write it with `write_bytes` (PLAN.md D9)

### 4. Settings override (PLAN.md Decision 1, D6)

4.1 `defaults/settings.json` MAY contain `repositories.source_limits`, an object with any of the keys `max_members`, `max_member_bytes`, and `max_total_bytes`. A missing object or a missing key SHALL use the default in 3.1
4.2 `RepositoryCreator.__init__()` SHALL compute the effective limits and store them on the instance. It SHALL do so immediately after the provider check, before the GitHub CLI checks, and on every run, whether or not a source is used
4.3 `__init__()` SHALL treat these as invalid and SHALL exit with status 1, printing one `Colorize.error` line and logging one `Log.error` line that names the setting (for example `Invalid setting repositories.source_limits.max_members: must be a whole number greater than 0`):
- `repositories` present and not an object
- `repositories.source_limits` present and not an object
- a key in `repositories.source_limits` other than the three in 4.1. The key SHALL be shown through `repr()`
- a value that is not an `int`, a `bool` value, or a value of 0 or less
4.4 An invalid setting SHALL stop the run before any source is downloaded and before any repository call
4.5 Values above the defaults SHALL be accepted. There SHALL be no upper bound
4.6 The download cap SHALL be computed from the effective `max_total_bytes`

### 5. Download cap and timeouts in `cli/lib/gh_utils.py` (PLAN.md Decision 4, D8)

5.1 `cli/lib/gh_utils.py` SHALL define the module constant `REQUEST_TIMEOUT_SECONDS = (10, 60)` (connect, read)
5.2 `GitHubUtils.download_zip_from_url()` and `GitHubUtils.get_latest_release()` SHALL pass `timeout=REQUEST_TIMEOUT_SECONDS` to `requests.get`
5.3 `GitHubUtils.download_zip_from_url()` SHALL gain an optional keyword parameter `max_bytes: Optional[int] = None`. WHEN it is `None` THEN the function SHALL behave as today apart from 5.2
5.4 `cli/lib/gh_utils.py` SHALL define `DownloadSizeExceededError(Exception)` with a Google-style docstring and Example. Its message SHALL give the limit in bytes and SHALL NOT contain the URL
5.5 WHEN `max_bytes` is set and the response has a `Content-Length` header that parses as an integer greater than `max_bytes` THEN the function SHALL raise `DownloadSizeExceededError` before writing any data. A missing or unparseable `Content-Length` SHALL be ignored
5.6 WHEN `max_bytes` is set THEN the function SHALL count the bytes it writes and SHALL raise `DownloadSizeExceededError` as soon as the count is greater than `max_bytes`, without writing the rest. A download of exactly `max_bytes` bytes SHALL succeed
5.7 WHEN `DownloadSizeExceededError` is raised THEN the function SHALL remove the partial file at `zip_path`, whether or not the function created it, and SHALL close the response
5.8 `DownloadSizeExceededError` SHALL NOT be wrapped in the existing `Failed to download ZIP file:` exception. Other `requests` failures, including a timeout, SHALL CONTINUE TO raise that exception
5.9 `RepositoryCreator` SHALL pass `max_bytes=<download cap>` when it calls `download_zip_from_url()`

### 6. S3 download with a cap and `versionId` (PLAN.md Decisions 4 and 5, D10)

6.1 `RepositoryCreator.parse_s3_url()` SHALL return `(bucket, key, version_id)`, where `version_id` is the first `versionId` query value parsed with `urllib.parse.parse_qs`, or `None` when there is none. Other query parameters SHALL be ignored. The signature SHALL match `parse_s3_url()` in `cli/deploy.py` (`tuple[str, str, Optional[str]]`)
6.2 The S3 download step SHALL use `get_object` on the client it selects today (anonymous for buckets marked `anonymous` in `app_starters`, otherwise authenticated), with `Bucket` and `Key`, and with `VersionId` only when `version_id` is not `None`. It SHALL NOT use `download_file`
6.3 WHEN the `get_object` response has a `ContentLength` greater than the download cap THEN the step SHALL fail before reading the body
6.4 The step SHALL read the body with `iter_chunks()` into `source.zip`, count the bytes, and fail as soon as the count is greater than the download cap. A body of exactly the download cap SHALL succeed. The body SHALL be closed on every path
6.5 The `Downloading zip from S3:` line and log entry SHALL stay as they are

### 7. Download failure handling

7.1 WHEN the download step exceeds the download cap (5.6, 6.3, or 6.4) THEN the script SHALL print `Source zip download exceeds the size limit of <download cap> bytes (repositories.source_limits.max_total_bytes plus 16 MiB). No repository was created.` with `Colorize.error`, log the same text without the no-repository ending with `Log.error`, and exit with status 1
7.2 WHEN the S3 download step raises `botocore.exceptions.ClientError` THEN the script SHALL print one `Colorize.error` line, `Could not download the source zip from S3 bucket '<bucket>' (<error code>).<hint> No repository was created.`, log the error with `Log.error`, and exit with status 1. For the error codes `AccessDenied` and `403`, `<hint>` SHALL be the existing anonymous-access or authenticated-access sentence, chosen as today. For other codes `<hint>` SHALL be empty
7.3 WHEN the download step raises any other `Exception` (for example a `botocore` connection error, a `requests` failure, or a timeout) THEN the script SHALL print `Could not download the source zip. Check logs for more information. No repository was created.` with `Colorize.error`, log the exception text with `Log.error`, and exit with status 1
7.4 Download failures SHALL NOT fall through to opening `source.zip`
7.5 `KeyboardInterrupt` SHALL propagate unchanged
   - SEC-REQUIREMENTS-REQ-7-EC-532-1-1 [SECURITY: log-redaction] WHEN a download failure is logged, THEN THE script SHALL redact credentials and tokens embedded in source URLs or exception text.

### 8. Messages

8.1 The unsafe member message SHALL become `Unsafe source zip: <message>. No repository was created.`. Its log entry SHALL stay as it is
8.2 The generic extraction failure message SHALL become `Error in download and extract process. Check logs for more information. No repository was created.`. Its log entry SHALL stay as it is
8.3 Messages in this spec SHALL NOT repeat the source location, except where an existing line already prints it (6.5 and the GitHub `Downloading zip from GitHub:` line)

### 9. Repository descriptions (PLAN.md Decision 4, D11)

9.1 A private method `_repository_description()` SHALL return `Repository seeded from <source>` when a source is set and `Repository created by create_repo.py` otherwise
9.2 The returned text SHALL have every run of whitespace or control characters (Unicode category `Cc`) replaced by one space and SHALL be stripped. WHEN it is longer than 200 characters THEN it SHALL be cut to its first 197 characters followed by `...`
9.3 `_create_repository_codecommit()` SHALL pass `_repository_description()` as `repositoryDescription`, and `_create_repository_github()` SHALL pass it as the description to `GitHubUtils.create_repo()`. The literal `asdf` SHALL be removed

### 10. Unchanged behavior

10.1 Arguments, options, headless behavior, messages, and log entries SHALL stay as they are, except as stated in sections 1 to 9 and 12
10.2 The branch check (`Git.exit_if_not_on_required_branch`) SHALL CONTINUE TO run in `main()` immediately after argument parsing
10.3 The containment check (`_resolve_member_path()`), the GitHub common-prefix handling, byte-exact writes, the CodeCommit 100-file batching, the dev to test merge, `--skip-test-merge`, `--cleanup-on-failure`, and the GitHub cleanup prompt for failures after the repository exists SHALL stay as they are
10.4 Application starter discovery and selection SHALL stay as they are
10.5 `cli/update.py` SHALL NOT change (PLAN.md Decision 3)

---

## Testing Requirements

11.1 Tests SHALL run under the existing pytest setup (`cli/requirements-test.txt`) and SHALL NOT use AWS, the network, GitHub, or real git commands. They SHALL rely on the autouse `branch_check` fixture in `tests/conftest.py`. Tests SHALL use small limits set on the instance or through settings, not zips of the default sizes
11.2 Order and cleanup tests SHALL assert, for both providers:
- with a source, the call order in 1.1, and that `_seed_repository` receives the extracted directory
- without a source, only `_create_repository` and `_create_dev_test_branches` run
- a failure in preparation (limit, download, unsafe member, invalid zip) calls none of the methods in 1.3 and exits 1
- a failure of `_create_repository` or `_create_dev_test_branches` after preparation removes the extracted directory
- a `KeyboardInterrupt` after preparation removes the extracted directory
- a failure in `_create_dev_test_branches` or `_seed_repository` on GitHub still calls `_handle_github_seeding_failure` once
11.3 Limit tests SHALL assert, for each of the three limits: a value at the limit passes and one over fails with the message in 3.8 and 3.9 and exit 1. They SHALL also assert that directory entries and duplicate names count, that the first violation in 3.6 order is reported, that nothing is created in the extraction directory when a limit fails, and that member names with control characters are escaped in the message
11.4 A test SHALL pin the declared-size behavior PLAN.md claim 4 relies on: an entry whose central directory size is patched below its real size raises `zipfile.BadZipFile` on read, and one patched above its real size reads only the real data. Zips SHALL be built in memory
11.5 A property-based test (`hypothesis`) over generated lists of declared sizes SHALL assert that `_check_zip_limits()` passes exactly when the count, every size, and the sum are within the limits
11.6 Settings tests SHALL assert each case in 4.1 to 4.5, including a partial object, an unknown key, a non-integer, a `bool`, 0, a negative value, a non-object `repositories` and `source_limits`, and a value above the default, and that an invalid setting exits 1 before any download
11.7 `gh_utils` tests SHALL assert, with `requests.get` mocked: the timeout in 5.2 on both calls; `max_bytes=None` keeps today's behavior; `Content-Length` over the cap fails before writing; a missing or invalid `Content-Length` falls back to counting; counting stops just over the cap and a body of exactly the cap succeeds; the partial file is removed and the response closed; `DownloadSizeExceededError` is not wrapped; other `requests` errors are still wrapped
11.8 S3 download tests SHALL assert, with the S3 client mocked: `get_object` is called with `VersionId` only when the URL has one; `parse_s3_url` returns the version and `None` as in 6.1; `ContentLength` over the cap fails before reading; counting stops just over the cap and a body of exactly the cap succeeds; the body is closed; the messages in 7.1 to 7.3 for `AccessDenied`, `403`, `NoSuchKey`, and a non-`ClientError` exception; and that a download failure never opens `source.zip`
11.9 Description tests SHALL assert the cases in 9.1 to 9.3 for both providers, including a source with a newline and a source longer than 200 characters
11.10 Existing tests SHALL pass. Only assertions that encode the behavior changed by sections 1, 2, 6, 7, and 8 MAY change: the call order (`TestFlowUnchanged`), deletion or the GitHub failure handler after a preparation failure, `download_file` stubs and the S3 `AccessDenied` and `403` cases, and the old message endings. PLAN.md Section 5 lists the affected tests

---

## Version and Documentation Requirements

12.1 `cli/create_repo.py` `VERSION` is `v0.3.0/2026-12-21` and SHALL become `v0.4.0/<date of the change>` (MINOR, new settings and rejection behavior)
12.2 `cli/lib/gh_utils.py` `VERSION` is `v0.2.0/2026-11-14` and SHALL become `v0.3.0/<date of the change>` (MINOR, new optional parameter and exception)
12.3 New and changed functions, methods, and classes SHALL have Google-style docstrings with Args, Returns, Raises, and Example per `documentation-standards-python`. New code SHALL follow `naming-conventions-python` and `naming-conventions-common`
12.4 The `create_repo.py` section of `docs/SCRIPT-GUIDE.md` SHALL replace the paragraph that says the repository is created before the zip is checked, and SHALL state:
- the source is downloaded and checked before the repository is created, so a failed, oversized, or rejected source exits 1 and no repository is created
- the three limits with their defaults, the download cap, and that all entries count
- how to raise the limits with `repositories.source_limits` in `defaults/settings.json`, with a JSON example, and that invalid values stop the script
- that `?versionId=` on an `s3://` source downloads that version and needs `s3:GetObjectVersion`, and that for a public bucket the bucket policy must grant it
12.5 The `defaults/settings.json` section of `README.md` SHALL gain a short `repositories.source_limits` example with a link to the script guide
12.6 The `create_repo.py -h` epilog SHALL say that a source that cannot be downloaded or is rejected never creates a repository, and that the GitHub delete prompt and `--cleanup-on-failure` apply to failures after the repository is created
12.7 `CHANGELOG.md` SHALL gain entries under `## v0.0.23 (unreleased)` for `Script: create_repo.py v0.4.0` and `Library: gh_utils.py v0.3.0`. Each SHALL link this spec and say "addresses #16" or "addresses #17" where it applies:
- `### Security`: the zip limits and how to raise them (#16); the download cap and the request timeouts
- `### Changed`: the source is downloaded and checked before the repository is created, so no repository is left behind and no GitHub delete prompt appears for source failures (#17); the new repository descriptions
- `### Fixed`: `?versionId=` on `s3://` sources is honored, and pinning a version needs `s3:GetObjectVersion`
- an admin action for organizations whose sources exceed the defaults: add `repositories.source_limits` to `defaults/settings.json` before or right after updating
Existing changelog text SHALL NOT be edited
12.8 The changed files SHALL be `cli/create_repo.py`, `cli/lib/gh_utils.py`, `docs/SCRIPT-GUIDE.md`, `README.md`, `CHANGELOG.md`, and files under `tests/` and `cli/lib/test_gh_utils_*.py`. `defaults/settings.json`, `AGENTS.md`, and `AGENTS-FOR-END-USE.md` SHALL NOT change

---

## Verification Requirements

13.1 Before release, the maintainer SHALL run `./cli/create_repo.py <scratch-name>` with an application starter against a test AWS account and confirm that the repository is created, seeded, and merged as before, and that its description is `Repository seeded from <source>`
13.2 Before release, the maintainer SHALL set `repositories.source_limits.max_members` to a value below the starter's entry count, run the same command with a new name, and confirm the limit message, exit status 1, and that no repository with that name exists
13.3 Before release, the maintainer SHALL run `create_repo.py` with `--source s3://<bucket>/<key>.zip?versionId=<older version>` and confirm the older version was seeded
13.4 The implementing agent SHALL NOT create, seed, or delete real repositories, or call AWS or GitHub, for these checks without the maintainer's go-ahead

---

## Additions beyond PLAN.md

These were decided while writing the requirements. They can be vetoed before design starts.

| # | Addition | Why |
|---|----------|-----|
| A1 | `parse_s3_url()` returns a 3-tuple matching `cli/deploy.py` (6.1) | Its only caller is the S3 download step. Matching the existing signature in `deploy.py` keeps the two scripts consistent. |
| A2 | An S3 `ContentLength` over the cap fails before the body is read (6.3) | Fails a known-oversized object without transferring it. The byte count (6.4) still guards against a wrong header. |
| A3 | A size-exceeded GitHub download removes the partial file even at a caller-supplied path (5.7) | A partial zip is useless to every caller. `create_repo.py` removes its temp directory anyway. |
| A4 | A non-`ClientError` download exception gets its own message (7.3) | Today such exceptions escape preparation and are reported by `main()` as `Error creating and seeding repository`, which is wrong once no repository exists. |
| A5 | Settings validation also rejects a non-object `repositories` (4.3) | Today a non-object `repositories` crashes the provider lookup with a traceback. The new code reads the same object. |
| A6 | The generic extraction failure message also ends with the no-repository ending (8.2) | Every preparation failure then says the same thing about the repository. |
| A7 | The description replaces control characters and is cut to 197 characters plus `...` (9.2) | PLAN.md D11 says "whitespace collapsed, at most 200 characters". The source comes from the command line, so control characters are removed too, and the cut follows `_escape_member_name()`. |

---

## Out of Scope

- Limits, download caps, or timeouts in `cli/update.py` (PLAN.md Decision 3)
- Per-provider file size checks, such as the CodeCommit 6 MB per-file API limit (PLAN.md Section 7, note only)
- Reducing memory use in `_seed_collect_files()` (PLAN.md Section 7, note only)
- Chunked member writes (PLAN.md D9)
- A separate setting for the download cap (PLAN.md D7)
- Changing the `repository_exists()` check in `main()` (PLAN.md Section 5)

<!-- spec-it-safe:reviewed v1
Requirements already hardened by Specification Hardening Engine, as hashes of their text.
A re-run hardens only requirements whose hash is missing here.
fa1de3be65ff ceefbf14eb67 e3a63df0b771 8c4548700a86 3464facde25c 1830ffd4ade3 d0cbb0ebbe61 edaac00f4ce6
b228980595ad f1bab52c0120
-->
