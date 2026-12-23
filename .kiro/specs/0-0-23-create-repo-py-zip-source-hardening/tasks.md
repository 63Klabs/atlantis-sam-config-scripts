# Implementation Plan

## Overview

Make `cli/create_repo.py` download and check the source zip before it creates the repository, and limit the zip's size ([issue #16](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/16) and [issue #17](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/17)). Preparation moves ahead of `_create_repository()`, the extraction handler stops deleting CodeCommit repositories, the zip's central directory is checked against three limits that `repositories.source_limits` can raise, both download paths stop at a cap, `requests.get` gets a timeout, `?versionId=` is honored, download failure logs are redacted, and repositories get a real description. Requirements are in [requirements.md](requirements.md). The design, exact code shapes, and exact output text are in [design.md](design.md).

**Order of work:** `cli/lib/gh_utils.py` first, because `create_repo.py` imports its new exception. Then the `create_repo.py` module constants and helpers, the settings check in `__init__()`, the S3 download pieces, the zip limit check, the rewritten download and extraction step, the new order in `create_and_seed_repository()`, and the repository descriptions. Then help text, versions, documentation, changelog, and release checks. Each code task is followed by its tests, and existing tests that encode the changed behavior are updated in the same task, so the suite stays green after every task.

**Test conventions:**
- Run tests with `source .ve/bin/activate && python -m pytest tests cli/lib -q`.
- New test files: `tests/test_gh_utils_download_cap.py`, `tests/test_create_repo_source_limits_settings.py`, `tests/test_create_repo_s3_download.py`, `tests/test_create_repo_zip_limits.py`, `tests/test_create_repo_source_order.py`, and `tests/test_create_repo_description.py`.
- Changed test files: `tests/test_create_repo_zip_safety.py`, `tests/test_create_repo_download_failure_cleanup.py`, `tests/test_create_repo_tempdir_cleanup.py`, `tests/test_create_repo_byte_fidelity.py`, `tests/test_create_repo_codecommit_delete.py`, and `tests/test_create_repo_merge.py`. Change only the assertions listed in design.md "Existing tests (11.10)".
- Tests use no AWS, network, GitHub, or real git commands. Patch `requests.get` in `lib.gh_utils`, the S3 and CodeCommit clients, `GitHubUtils` methods, and `create_repo.Colorize` / `create_repo.Log` as needed. Rely on the autouse `branch_check` fixture in `tests/conftest.py`.
- Build zips in `tmp_path` or in memory. Set small limits on `creator.source_limits`. Never build zips of the default sizes.
- Running tests rewrites log files under `cli/logs/`. Ignore them when reviewing `git diff`.
- Do not create, seed, or delete real repositories, or call AWS or GitHub (requirement 13.4).

## Tasks

- [x] 1. Confirm the starting state
  - Run `git status --short -- cli tests docs README.md CHANGELOG.md`. Report unrelated uncommitted changes and do not overwrite them.
  - Record today's date, `git rev-parse --short HEAD`, and the current `VERSION` of `cli/create_repo.py` and `cli/lib/gh_utils.py`. The design expects `v0.3.0/2026-12-21` and `v0.2.0/2026-11-14` at `1c63117`. Apply the rule in task 12.1 to the actual versions.
  - Run the baseline: `source .ve/bin/activate && python -m pytest tests cli/lib -q`. Record the pass count.
  - Read the integration points named in design.md: in `cli/create_repo.py`, the imports, `UnsafeZipMemberError`, `RepositoryCreator.__init__()` (provider lookup), `parse_s3_url()`, `create_and_seed_repository()`, `_create_repository_codecommit()`, `_create_repository_github()`, `_escape_member_name()`, `_download_and_extract()`, `_download_and_extract_into()`, `_remove_temp_dir()`, and `EPILOG`; in `cli/lib/gh_utils.py`, `download_zip_from_url()` and `get_latest_release()`; `_redact()` and its patterns in `cli/update.py`. Confirm the line references in design.md still match. If sibling work has moved them, adapt the tasks without changing the required behavior.
  - Read the existing test files listed above and note the tests named in design.md "Existing tests (11.10)".
  - Confirm `hypothesis` is in `cli/requirements-test.txt` and installed in `.ve`.
  - No code is changed in this task.
  - _Requirements: 10.1, 11.1, 11.10_

- [x] 2. Add the download cap and timeouts to `cli/lib/gh_utils.py`
  - [x] 2.1 Add the constant, exception, and helper
    - Add `REQUEST_TIMEOUT_SECONDS = (10, 60)` with its `(connect, read)` comment.
    - Add `DownloadSizeExceededError(Exception)` with the `max_bytes` attribute, the message `download exceeds the size limit of <max_bytes> bytes`, and the Google-style docstring and Example in design.md. The message never contains a URL.
    - Add the private `_parse_content_length(value)` helper, returning `None` for a missing or non-integer value.
    - _Requirements: 5.1, 5.4, 12.3_
  - [x] 2.2 Change `download_zip_from_url()` and `get_latest_release()`
    - Add the keyword parameter `max_bytes: Optional[int] = None` to `download_zip_from_url()`.
    - Pass `timeout=REQUEST_TIMEOUT_SECONDS` to both `requests.get` calls.
    - When `max_bytes` is set: raise `DownloadSizeExceededError` before opening the file when `Content-Length` parses greater than `max_bytes`; count bytes in the `iter_content` loop and raise before writing the chunk that would push the count over `max_bytes`.
    - Add the `except DownloadSizeExceededError` branch that removes the partial file at `zip_path` whoever created it, then re-raises unwrapped. Keep the `RequestException` branch and its `Failed to download ZIP file:` wrapping as they are.
    - Close the response in a `finally` (design D8).
    - Rewrite both docstrings in Google style with Args, Returns, Raises, and Example. Leave the commented-out older `download_zip_from_url` as it is.
    - _Requirements: 5.2, 5.3, 5.5, 5.6, 5.7, 5.8, 12.3_
  - [x] 2.3 Tests (`tests/test_gh_utils_download_cap.py`)
    - Patch `requests.get` in `lib.gh_utils` with a fake response that has `headers`, `iter_content`, `raise_for_status`, and `close`.
    - Add each case in design.md: both calls pass `timeout=(10, 60)`; `max_bytes=None` writes the body as served and returns the path; `Content-Length` over the cap raises before `iter_content` is called and leaves no file; a missing and an `"abc"` `Content-Length` fall back to counting; a body of `max_bytes + 1` raises, removes the file for a caller-supplied path and for a temp file, and closes the response; a body of exactly `max_bytes` succeeds; the raised exception is `DownloadSizeExceededError` with no URL in its message; `requests.exceptions.Timeout` and `ConnectionError` still raise `Exception("Failed to download ZIP file: ...")`.
    - Run the file, the existing `tests/test_gh_utils*.py` and `cli/lib/test_gh_utils_*.py` files, and the full suite.
    - _Requirements: 5.1 to 5.8, 11.1, 11.7_

- [x] 3. Add the module constants and helpers in `cli/create_repo.py`
  - [x] 3.1 Imports and constants
    - Change the imports to `from urllib.parse import urlparse, parse_qs`, add `from types import MappingProxyType`, and import `DownloadSizeExceededError` from `lib.gh_utils` next to `GitHubUtils`.
    - Add `SOURCE_ZIP_MAX_MEMBERS`, `SOURCE_ZIP_MAX_MEMBER_BYTES`, `SOURCE_ZIP_MAX_TOTAL_BYTES`, `SOURCE_ZIP_DOWNLOAD_MARGIN_BYTES`, `SOURCE_LIMITS_SETTING`, `DEFAULT_SOURCE_LIMITS` (a `MappingProxyType` in check order), `REPOSITORY_DESCRIPTION_MAX_LENGTH`, and `_S3_DOWNLOAD_CHUNK_BYTES` with the values in design.md.
    - _Requirements: 3.1, 12.3_
  - [x] 3.2 Add `ZipLimitExceededError`
    - Define `ZipLimitExceededError(ValueError)` directly after `UnsafeZipMemberError`, with the docstring and Example in design.md.
    - _Requirements: 3.2, 12.3_
  - [x] 3.3 Add `_resolve_source_limits(settings)`
    - Add the module function with the body in design.md: a non-object `repositories` or `source_limits` raises `ValueError`; unknown keys are reported first, through `repr()`, with the allowed keys; values are checked in `DEFAULT_SOURCE_LIMITS` order, rejecting `bool`, non-`int`, and values of 0 or less; only the first problem is reported; the bad value is not echoed; there is no upper bound.
    - Return a new `dict` with defaults for missing keys. Do not change `DEFAULT_SOURCE_LIMITS`.
    - Add a Google-style docstring with Args, Returns, Raises, and an Example of a partial override and an invalid value.
    - _Requirements: 4.1, 4.3, 4.5, 12.3_
  - [x] 3.4 Add `_redact(text)`
    - Copy `_redact()`, `REDACTED_TEXT`, `_URL_USERINFO_PATTERN`, `_SENSITIVE_QUERY_PATTERN`, and `_TOKEN_PATTERN` from `cli/update.py` into `cli/create_repo.py` as private module members (design D5). Do not change `cli/update.py`. Keep the docstring and add a comment that the copy is deliberate.
    - _Requirements: 7.5 (SEC-REQUIREMENTS-REQ-7-EC-532-1-1), 10.5, 12.3_
  - [x] 3.5 Add the class-level default
    - Add `source_limits = DEFAULT_SOURCE_LIMITS` to `RepositoryCreator` with the comment in design.md (design D1).
    - _Requirements: 4.2, 11.10_
  - [x] 3.6 Settings unit tests (`tests/test_create_repo_source_limits_settings.py`)
    - Call `_resolve_source_limits()` directly with every row of the design's settings table: defaults for `{}`, `{"repositories": {}}`, and `{"repositories": {"provider": "github"}}`; a partial override; each key above its default; an unknown key (message contains `'max_files'`); `"10"`, `1.5`, `True`, `False`, `0`, and `-1` for each key (message names `repositories.source_limits.<key>`); `{"repositories": []}` and `{"repositories": "x"}`; `{"source_limits": []}` and `{"source_limits": 5}`.
    - Assert that a returned dict can be changed without changing `DEFAULT_SOURCE_LIMITS`.
    - Run the file and the full suite.
    - _Requirements: 4.1, 4.3, 4.5, 11.6_

- [x] 4. Check the settings in `RepositoryCreator.__init__()`
  - [x] 4.1 Change `__init__()`
    - Change the provider lookup so it reads `repositories.get('provider', ...)` only when `repositories` is a `dict`, and otherwise defaults to `codecommit` (design D6).
    - Immediately after the provider check and before the GitHub CLI checks, call `_resolve_source_limits(self.settings)` and store the result on `self.source_limits`. On `ValueError`, print the message with `Colorize.error`, log it with `Log.error`, and `sys.exit(1)`.
    - _Requirements: 4.2, 4.3, 4.4_
  - [x] 4.2 `__init__()` tests (`tests/test_create_repo_source_limits_settings.py`)
    - Patch `AWSSessionManager`, `boto3`, and `DefaultsLoader` in `create_repo`, with `load_settings` returning the settings under test.
    - Assert: an invalid setting raises `SystemExit(1)` with one `Colorize.error` and one `Log.error` line; with `provider='github'`, `GitHubUtils.is_installed` is not called; `{"repositories": []}` with no provider names `repositories` and raises no `AttributeError`; a valid override is stored on `creator.source_limits`; no `s3_client` or `codecommit_client` method is called.
    - Run the file and the full suite.
    - _Requirements: 4.2, 4.3, 4.4, 11.6_

- [x] 5. Add the S3 download pieces
  - [x] 5.1 Change `parse_s3_url()`
    - Return `(bucket, key, version_id)` using `parse_qs(parsed.query).get('versionId')`, with the annotation `tuple[str, str, Optional[str]]`. Keep the error print, log, and exit.
    - Update the docstring with Args, Returns, and an Example for both forms.
    - The only caller is the current S3 branch of `_download_and_extract_into()`. Update it to unpack three values so the suite keeps running. Task 7 replaces that branch.
    - _Requirements: 6.1, 12.3_
  - [x] 5.2 Add `_download_s3_object(...)` and `_s3_access_denied_sentence(bucket, is_public)`
    - Add the static method `_download_s3_object(s3_client, bucket, key, version_id, zip_path, max_bytes)` with the body in design.md: `get_object` with `VersionId` only when it is not `None`; `DownloadSizeExceededError` before the file is created when `ContentLength` is an `int` greater than `max_bytes`; `iter_chunks(chunk_size=_S3_DOWNLOAD_CHUNK_BYTES)` with a byte count that raises before writing the chunk that would cross the cap; `body.close()` in `finally`.
    - Add the static method `_s3_access_denied_sentence(bucket, is_public)` returning today's anonymous-access or authenticated-access sentence, with the text unchanged. Leave the copy in `discover_s3_file_list()` as it is.
    - Add Google-style docstrings with Args, Returns, Raises, and Example.
    - _Requirements: 6.2, 6.3, 6.4, 7.2, 10.4, 12.3_
  - [x] 5.3 Tests (`tests/test_create_repo_s3_download.py`)
    - `parse_s3_url`: the five cases in design.md (`None`, `'abc'`, `'abc'` with another parameter, empty value gives `None`, repeated value gives the first).
    - `_download_s3_object` with a mock client and a fake body (`iter_chunks`, `close`): `VersionId` sent only when given; `ContentLength` over the cap raises before `iter_chunks` is called and before the file exists; a body of `cap + 1` raises and the over-cap chunk is not written; a body of exactly `cap` succeeds; `close` is called on success, on a size error, and when `iter_chunks` raises.
    - `_s3_access_denied_sentence`: returns the anonymous sentence when `is_public` is true and the authenticated sentence otherwise.
    - Run the file and the full suite.
    - _Requirements: 6.1 to 6.4, 11.8_

- [x] 6. Add the zip limit check
  - [x] 6.1 Add `_check_zip_limits(zip_ref)` and `_source_download_cap()`
    - Add `_check_zip_limits()` with the body in design.md: count `zip_ref.filelist` against `max_members`, then for each entry in `filelist` order compare `file_size` with `max_member_bytes` and the running total with `max_total_bytes`. Use `>` everywhere. Name the member through `_escape_member_name()`. Read no member data. Use the message text in design.md, including "at least" for the total (design D9).
    - Add `_source_download_cap()` returning `self.source_limits['max_total_bytes'] + SOURCE_ZIP_DOWNLOAD_MARGIN_BYTES`.
    - Add Google-style docstrings with Args, Returns, Raises, and Example.
    - Do not call `_check_zip_limits()` yet. Task 7 adds the call.
    - _Requirements: 3.3 to 3.8, 4.6, 12.3_
  - [x] 6.2 Unit and property tests (`tests/test_create_repo_zip_limits.py`)
    - Call `_check_zip_limits()` directly on creators built with `__new__` and small `source_limits`.
    - For each limit (parametrized): at the limit passes, one over raises `ZipLimitExceededError` with the 3.8 message.
    - Directory entries count toward `max_members`. Two entries with the same name count twice (filter the `Duplicate name` warning). A GitHub-style root entry counts.
    - First violation in 3.6 order: count before member; member before total when the first entry is over the member limit.
    - A member named `big\x1b[31m.bin` over the member limit: the message contains `\\x1b` and not `\x1b`.
    - `_source_download_cap()` returns 278,921,216 with the defaults and follows an override of `max_total_bytes`.
    - **Declared size pin (11.4):** the in-memory `ZIP_DEFLATED` member of 256 KiB of zeros with the central directory uncompressed size patched at offset 24 of the `PK\x01\x02` header. Patched to 100, `read()` raises `zipfile.BadZipFile`. Patched to 1 MiB, `read()` returns the 256 KiB of real data.
    - **Property test (11.5):** `hypothesis` with `st.lists(st.integers(0, 64), max_size=30)` and three limits from `st.integers(1, 200)`, on a `SimpleNamespace(filelist=[ZipInfo(...)])` stand-in. `_check_zip_limits()` passes exactly when the count, the largest size, and the sum are within the limits, and raises `ZipLimitExceededError` otherwise.
    - Run the file and the full suite.
    - _Requirements: 3.3 to 3.8, 4.6, 11.3, 11.4, 11.5_

- [x] 7. Rewrite the download and extraction step
  - [x] 7.1 Add `_download_source(zip_path)`
    - Add the method with the body in design.md: compute the cap once; on the S3 path call `parse_s3_url()`, print and log the unchanged `Downloading zip from S3:` line, call `is_bucket_public()` once, choose the client, and call `_download_s3_object()`; on the GitHub path print and log the unchanged `Downloading zip from GitHub:` line and call `GitHubUtils.download_zip_from_url(self.source, zip_path, max_bytes=download_cap)`; move the `Invalid source type` branch here with its text unchanged.
    - Handle, in this order: `DownloadSizeExceededError` (7.1 message), `botocore.exceptions.ClientError` (7.2 message, hint only for `AccessDenied` and `403`, log with `_redact(str(e))`), and `Exception` (7.3 message, log with `_redact(str(e))`). Every branch exits 1. Do not catch `KeyboardInterrupt` or `SystemExit`.
    - Add a Google-style docstring.
    - _Requirements: 5.9, 6.2, 6.5, 7.1 to 7.5, 7.5 (SEC-REQUIREMENTS-REQ-7-EC-532-1-1), 8.3, 12.3_
  - [x] 7.2 Change `_download_and_extract_into(temp_dir)`
    - Replace the inline download code with `self._download_source(zip_path)`.
    - Call `self._check_zip_limits(zip_ref)` immediately after the zip is opened, before the GitHub common-prefix scan.
    - In the `except Exception` handler: add the `ZipLimitExceededError` branch with the 3.9 console and log lines; change the unsafe member and generic console lines to end with `No repository was created.`; keep both log lines as they are; remove the `if self.provider == 'codecommit': self._delete_codecommit_repository()` call; keep `sys.exit(1)`.
    - Keep the member loop (containment, read whole, `write_bytes`) unchanged.
    - Update the comments and add a Google-style docstring covering the two steps, which exceptions end the run, and that the method exits 1 rather than raising.
    - Update the `_download_and_extract()` docstring to say its caller is `create_and_seed_repository()`, before any repository exists. Do not change its code.
    - _Requirements: 1.7, 1.8, 2.1, 2.2, 3.3, 3.9, 3.10, 3.11, 7.4, 8.1, 8.2, 10.3, 12.3_
  - [x] 7.3 Update existing tests for the new download and failure handling
    - Apply the design.md "Existing tests (11.10)" changes that follow from tasks 5 and 7: `download_file` stubs become `get_object` stubs with a fake body (`iter_chunks`, `close`) in `test_create_repo_zip_safety.py` (`_stub_download`), `test_create_repo_tempdir_cleanup.py`, `test_create_repo_byte_fidelity.py`, and `test_create_repo_codecommit_delete.py` (`write_bad_zip`); GitHub `download_zip_from_url` stubs accept `max_bytes`.
    - Change the assertions that encode the removed CodeCommit delete after an extraction failure to "not called": `TestFailurePath` in `test_create_repo_zip_safety.py`, `test_extract_failure_deletes_via_codecommit_and_skips_github_cleanup` in `test_create_repo_download_failure_cleanup.py`, the two cases in `test_create_repo_tempdir_cleanup.py` (the temp directory is still removed), and the delete assertions after an extraction failure in `test_create_repo_codecommit_delete.py`. Keep the batch and seed delete tests.
    - Change the S3 `AccessDenied` and `403` cases in `TestOtherFailuresUnchanged` to the 7.2 messages and exit 1, and the old message endings to the new ones.
    - Leave `TestFlowUnchanged` and the GitHub prompt assertions in `TestGithubDownloadFailure` for task 8 if they depend on the order change.
    - Change no other assertion. Containment, escaping, seeding, merge, and batch-failure tests keep theirs.
    - _Requirements: 10.3, 11.10_
  - [x] 7.4 New step tests
    - In `tests/test_create_repo_zip_limits.py`, through `_download_and_extract_into(tmp)` with a stubbed download: each limit violation exits 1 with the exact 3.9 console line and the log line without the ending; after a failure the directory holds only `source.zip`; the message never contains the source location. Through `_download_and_extract()`, the directory is removed.
    - In `tests/test_create_repo_s3_download.py`, through `_download_and_extract_into()`: `AccessDenied` and `403` print the 7.2 line with the anonymous or authenticated hint (by `is_bucket_public`); `NoSuchKey` prints it with no hint; `botocore.exceptions.EndpointConnectionError` prints the 7.3 line; a `DownloadSizeExceededError` on either path prints the 7.1 line with the cap; `zipfile.ZipFile`, patched with a spy, is never called after a download failure; `KeyboardInterrupt` from the download propagates.
    - Redaction: a GitHub download failing with `Exception("Failed to download ZIP file: 404 ... for url: https://u:p@github.com/o/r.zip?token=SECRET")` logs a line without `u:p` or `SECRET`. An S3 `ClientError` whose text holds an access key ID logs it redacted.
    - Assert `_delete_codecommit_repository` is not called on any of these failures.
    - Run the new and changed files and the full suite.
    - _Requirements: 2.1, 3.9, 3.10, 7.1 to 7.5, 7.5 (SEC-REQUIREMENTS-REQ-7-EC-532-1-1), 8.1 to 8.3, 11.3, 11.8_

- [x] 8. Prepare the source before creating the repository
  - [x] 8.1 Change `create_and_seed_repository()`
    - Restructure the method as in design.md: when a source is set, call `_download_and_extract()` first and keep `temp_dir`; wrap the rest in an outer `try/finally` that calls `self._remove_temp_dir(temp_dir)`; inside, call `_create_repository()`, then the existing inner `try` that covers only `_create_dev_test_branches()` and `_seed_repository(temp_dir)` with its unchanged `except (Exception, SystemExit)` and `except BaseException` handlers, then the unchanged merge or `--skip-test-merge` notice.
    - Remove the download and extract call from inside the inner `try`.
    - Do not change `_remove_temp_dir()`. It already returns on `None` and never raises, so a second removal is not an error.
    - Replace the ownership comment with the comments in design.md and add a docstring covering the order, which failures offer cleanup, and temp directory ownership.
    - Do not change `main()`.
    - _Requirements: 1.1 to 1.8, 2.2, 10.1, 10.2, 10.3, 12.3_
  - [x] 8.2 Order and cleanup tests (`tests/test_create_repo_source_order.py`)
    - Build creators with `__new__`, attach the methods in 1.1 to one parent `Mock`, and parametrize over `codecommit` and `github`.
    - Add each row of the design's order table: full order with a source (and the `--skip-test-merge` notice variant), `_seed_repository` receives the extracted directory; no source runs only `_create_repository` and `_create_dev_test_branches`; a real `_download_and_extract` with a limit failure, a `ClientError`, a `DownloadSizeExceededError`, a `RuntimeError`, an unsafe member, and a non-zip exits 1 and calls none of the five methods in 1.3; `_create_repository` raising `SystemExit(1)` removes the directory and calls no handler; `_create_dev_test_branches` raising `SystemExit(1)` removes the directory and, on GitHub, calls the handler once; `_seed_repository` raising `SystemExit(1)` on GitHub calls the handler once; `KeyboardInterrupt` from `_create_dev_test_branches` removes the directory, propagates, and calls no handler; a directory already removed by `_seed_repository` causes no error.
    - _Requirements: 1.1 to 1.7, 2.2, 11.2_
  - [x] 8.3 Update the order-dependent existing tests
    - `TestFlowUnchanged` in `test_create_repo_zip_safety.py`: assert the new order.
    - `TestGithubDownloadFailure` in `test_create_repo_download_failure_cleanup.py`: no prompt, no delete, and the 7.2 or 7.3 message.
    - Flow tests in `test_create_repo_merge.py` that record the call order: assert the new order.
    - Run the changed files and the full suite.
    - _Requirements: 11.10_

- [x] 9. Repository descriptions
  - [x] 9.1 Add `_repository_description()` and use it
    - Add the private method with the body in design.md: `Repository seeded from <source>` or `Repository created by create_repo.py`, every run of `[\s\x00-\x1f\x7f-\x9f]` replaced by one space, stripped, and cut to 197 characters plus `...` when longer than `REPOSITORY_DESCRIPTION_MAX_LENGTH`.
    - Pass it as `repositoryDescription` in `_create_repository_codecommit()` and as the description argument to `GitHubUtils.create_repo()` in `_create_repository_github()`. Remove the literal `"asdf"`.
    - Add a Google-style docstring with Returns and Example.
    - _Requirements: 9.1, 9.2, 9.3, 12.3_
  - [x] 9.2 Tests (`tests/test_create_repo_description.py`)
    - For both providers, with `codecommit_client.create_repository` and `GitHubUtils.create_repo` mocked: a source gives `Repository seeded from <source>`; no source gives `Repository created by create_repo.py`; a source with `\n`, `\t`, and `\x1b` gives single spaces and no control characters; a 300-character source gives 200 characters ending with `...`; the GitHub call no longer receives `"asdf"`.
    - Run the file and the full suite.
    - _Requirements: 9.1 to 9.3, 11.9_

- [x] 10. Checkpoint behavior
  - Run `source .ve/bin/activate && python -m pytest tests cli/lib -q`. All tests pass. The count is the task 1 baseline plus the new tests.
  - Review `git diff --stat` and the code diff. Code changes are limited to `cli/create_repo.py`, `cli/lib/gh_utils.py`, and test files. `cli/update.py`, `defaults/settings.json`, other scripts, and other files under `cli/lib/` are unchanged.
  - Search `cli/create_repo.py` for `download_file` and `"asdf"`. Neither remains. Confirm `_delete_codecommit_repository()` is still called from `_create_dev_test_branches_codecommit()`, `_seed_collect_files()`, and `_seed_repository_codecommit()`, and not from `_download_and_extract_into()`.
  - Confirm every new console message ends with `No repository was created.` where design.md says so, and that no new message repeats the source location.
  - Confirm no argument, option, or flag was added or removed, and the branch check in `main()` is unchanged.
  - Ensure all tests pass, ask the user if questions arise.
  - _Requirements: 2.1, 2.2, 8.3, 10.1 to 10.5, 11.10, 12.8_

- [x] 11. Update the help text
  - Replace the second paragraph of the `EPILOG` notes with the two paragraphs in design.md. Leave the `--cleanup-on-failure` help string as it is.
  - Run `./cli/create_repo.py -h` and confirm the new text appears and help exits successfully. Help does not need AWS access. If it starts a login or needs `main`, report that instead of working around it.
  - _Requirements: 12.6_

- [x] 12. Versions
  - [x] 12.1 Set `VERSION`
    - Set `cli/create_repo.py` to `v0.4.0/<today>` and `cli/lib/gh_utils.py` to `v0.3.0/<today>`. If task 1 found different current versions, apply a MINOR bump to each.
    - Record the final versions for the changelog.
    - _Requirements: 12.1, 12.2_

- [x] 13. Update `docs/SCRIPT-GUIDE.md`
  - In the `create_repo.py` section, replace the paragraph that says the repository is created before the zip is checked with the paragraph in design.md. Keep the warning blockquote above it.
  - Add the `### Source zip limits` subsection (table, counting note, download cap, how to raise the limits, a fenced `json` example) and the `### Pinning an S3 object version` subsection from design.md.
  - If the guide reproduces the `create_repo.py -h` output, update it to match task 11.
  - Add no new page. Use ATX headings, sentence-case headings, and language-tagged code blocks. Keep implementation detail out of the guide.
  - _Requirements: 12.4_

- [x] 14. Update `README.md`
  - After the `updates` JSON and warning in `### Updates`, add the paragraph from design.md with the link to `docs/SCRIPT-GUIDE.md#source-zip-limits`, followed by a `json` block with `"repositories": {"source_limits": {"max_total_bytes": 524288000}}`.
  - Confirm the anchor matches the heading added in task 13.
  - _Requirements: 12.5_

- [x] 15. Update `CHANGELOG.md`
  - Add the entries from design.md under `## v0.0.23 (unreleased)`, using the final versions from task 12.1: two `### Changed` entries (order, addresses #17; descriptions), one `### Fixed` entry (`?versionId=`), and two `### Security` entries (limits, addresses #16, with the admin action and a `json` example; download cap, timeouts, and redaction, for `Script: create_repo.py` and `Library: gh_utils.py`).
  - Each entry links `[Spec: 0-0-23-create-repo-py-zip-source-hardening](.kiro/specs/0-0-23-create-repo-py-zip-source-hardening/)`. Do not edit existing changelog text.
  - Follow the neighboring entry format.
  - _Requirements: 12.7_

- [x] 16. Final checkpoint
  - Run `source .ve/bin/activate && python -m pytest tests cli/lib -q`. All tests pass.
  - Run `./cli/create_repo.py -h` and confirm the new epilog text.
  - Confirm the changed files are `cli/create_repo.py`, `cli/lib/gh_utils.py`, `docs/SCRIPT-GUIDE.md`, `README.md`, `CHANGELOG.md`, files under `tests/`, and the spec files. `cli/update.py`, `defaults/settings.json`, `AGENTS.md`, and `AGENTS-FOR-END-USE.md` are unchanged.
  - Confirm both `VERSION` markers and the changelog versions agree.
  - Confirm the docstrings of `DownloadSizeExceededError`, `download_zip_from_url()`, `get_latest_release()`, `ZipLimitExceededError`, `_resolve_source_limits()`, `parse_s3_url()`, `create_and_seed_repository()`, `_download_source()`, `_download_s3_object()`, `_s3_access_denied_sentence()`, `_check_zip_limits()`, `_source_download_cap()`, `_download_and_extract()`, `_download_and_extract_into()`, and `_repository_description()` match the implementation (parameter names, return values, raised exceptions).
  - Confirm no real repository was created, seeded, or deleted, and no AWS or GitHub call was made.
  - Ensure all tests pass, ask the user if questions arise.
  - _Requirements: 10.5, 11.1, 12.1 to 12.8, 13.4_

- [~] 17. Release verification (maintainer task)
  - **The agent does not create, seed, or delete real repositories, or call AWS or GitHub, without the maintainer's go-ahead. Use a test AWS account and a scratch SAM config clone on `main`.**
  - **Normal run (requirement 13.1):** run `./cli/create_repo.py <scratch-name>` with an application starter. Confirm the repository is created, seeded, and merged as before, and its description is `Repository seeded from <source>`.
  - **Limit rejection (requirement 13.2):** set `repositories.source_limits.max_members` below the starter's entry count, run the same command with a new name, and confirm the limit message, exit status 1, and that no repository with that name exists. Remove the setting afterward.
  - **Version pin (requirement 13.3):** run `create_repo.py` with `--source s3://<bucket>/<key>.zip?versionId=<older version>` and confirm the older version was seeded.
  - Record the commands and outcomes. Delete the scratch repositories. After the release ships, close issues #16 and #17 with a reference to this spec only with the maintainer's go-ahead.
  - _Requirements: 13.1 to 13.4_
