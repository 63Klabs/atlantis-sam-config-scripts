# Design: create_repo.py Validates the Source Zip Before Creating the Repository, and Limits Its Size

## Overview

The work changes `cli/create_repo.py` and `cli/lib/gh_utils.py`, plus tests, `docs/SCRIPT-GUIDE.md`, `README.md`, and `CHANGELOG.md` (12.8). `cli/update.py`, `defaults/settings.json`, `AGENTS.md`, and `AGENTS-FOR-END-USE.md` do not change (10.5, 12.8). The design follows the locked decisions in [PLAN.md](PLAN.md) and the requirements in [requirements.md](requirements.md). Line numbers refer to `dev` at `1c63117`.

### `cli/create_repo.py`

| Piece | Kind | Purpose |
|-------|------|---------|
| `from urllib.parse import urlparse, parse_qs` | changed import | `versionId` parsing (6.1) |
| `from types import MappingProxyType` | new import | Read-only default limits (D1) |
| `from lib.gh_utils import GitHubUtils, DownloadSizeExceededError` | changed import | One size-exceeded exception for both download paths (D3) |
| `SOURCE_ZIP_MAX_MEMBERS`, `SOURCE_ZIP_MAX_MEMBER_BYTES`, `SOURCE_ZIP_MAX_TOTAL_BYTES`, `SOURCE_ZIP_DOWNLOAD_MARGIN_BYTES` | new module constants | Defaults and margin (3.1) |
| `SOURCE_LIMITS_SETTING`, `DEFAULT_SOURCE_LIMITS` | new module constants | `"repositories.source_limits"` and the key-to-default mapping, in check order |
| `REPOSITORY_DESCRIPTION_MAX_LENGTH` | new module constant | `200` (9.2) |
| `_S3_DOWNLOAD_CHUNK_BYTES` | new private module constant | `64 * 1024`, chunk size for `iter_chunks()` (6.4) |
| `_redact(text)` and its patterns | new private module function | Redact download failure log text (7.5 SEC) |
| `_resolve_source_limits(settings)` | new private module function | Validate `repositories.source_limits` and return the effective limits (4.1 to 4.5) |
| `ZipLimitExceededError(ValueError)` | new exception | Limit violation (3.2) |
| `RepositoryCreator.source_limits` | new class attribute and instance attribute | Effective limits (4.2, D1) |
| `RepositoryCreator.__init__()` | changed | Provider lookup tolerates a non-object `repositories` (D6). Limits resolved after the provider check (4.2 to 4.4) |
| `parse_s3_url()` | changed | Returns `(bucket, key, version_id)` (6.1) |
| `create_and_seed_repository()` | changed | Preparation first, `try/finally` cleanup (1.1 to 1.8) |
| `_create_repository_codecommit()`, `_create_repository_github()` | changed | Use `_repository_description()` (9.3) |
| `_repository_description()` | new private method | Description text (9.1, 9.2) |
| `_source_download_cap()` | new private method | `max_total_bytes + SOURCE_ZIP_DOWNLOAD_MARGIN_BYTES` (4.6) |
| `_download_source(zip_path)` | new private method | Download step and its failure handling (5.9, 6, 7) |
| `_download_s3_object(...)` | new private static method | Capped, streamed `get_object` (6.2 to 6.4) |
| `_s3_access_denied_sentence(bucket, is_public)` | new private static method | Today's anonymous-access or authenticated-access sentence (7.2) |
| `_check_zip_limits(zip_ref)` | new private method | Central directory checks (3.3 to 3.7) |
| `_download_and_extract_into(temp_dir)` | changed | Calls `_download_source()` and `_check_zip_limits()`. New messages. No CodeCommit delete (2.1, 3.9, 8.1, 8.2) |
| `EPILOG` | changed text | 12.6 |
| `VERSION` | changed | `v0.4.0/<date of the change>` (12.1) |

### `cli/lib/gh_utils.py`

| Piece | Kind | Purpose |
|-------|------|---------|
| `REQUEST_TIMEOUT_SECONDS` | new module constant | `(10, 60)` (5.1) |
| `DownloadSizeExceededError(Exception)` | new exception | 5.4 |
| `_parse_content_length(value)` | new private module function | Parse `Content-Length`, `None` when missing or invalid (5.5) |
| `GitHubUtils.download_zip_from_url(url, zip_path=None, max_bytes=None)` | changed | Timeout, optional cap, partial file removal (5.2 to 5.8) |
| `GitHubUtils.get_latest_release()` | changed | Timeout (5.2) |
| `VERSION` | changed | `v0.3.0/<date of the change>` (12.2) |

No CLI argument, option, or flag is added or removed. If the change lands on 2026-12-23, the versions are `v0.4.0/2026-12-23` and `v0.3.0/2026-12-23`.

## Current vs. target flow of `create_and_seed_repository()`

```text
Today                                      Target, with a source                       Target, no source
-----------------------------------------  ------------------------------------------  ------------------------
_create_repository()                       _download_and_extract()  (preparation)      -
                                             fail -> message, exit 1, no repository
try (GitHub cleanup handler):              try (finally: _remove_temp_dir):            try (finally: no-op):
  _create_dev_test_branches()                _create_repository()                        _create_repository()
  if source:                                 try (GitHub cleanup handler):               try (handler):
    _download_and_extract()                    _create_dev_test_branches()                 _create_dev_test_branches()
      fail -> CodeCommit delete, exit 1        _seed_repository(temp_dir)
    _seed_repository(temp_dir)               merge or --skip-test-merge notice
merge or --skip-test-merge notice
```

`main()` does not change. Its `repository_exists()` check still runs before the starter prompt (Out of Scope).

## Module constants and helpers in `create_repo.py`

### Limits (3.1)

```python
SOURCE_ZIP_MAX_MEMBERS = 10_000
SOURCE_ZIP_MAX_MEMBER_BYTES = 25 * 1024 * 1024
SOURCE_ZIP_MAX_TOTAL_BYTES = 250 * 1024 * 1024
SOURCE_ZIP_DOWNLOAD_MARGIN_BYTES = 16 * 1024 * 1024

SOURCE_LIMITS_SETTING = "repositories.source_limits"

# Settings key -> default, in the order _check_zip_limits() and the
# settings validation use them
DEFAULT_SOURCE_LIMITS = MappingProxyType({
    "max_members": SOURCE_ZIP_MAX_MEMBERS,
    "max_member_bytes": SOURCE_ZIP_MAX_MEMBER_BYTES,
    "max_total_bytes": SOURCE_ZIP_MAX_TOTAL_BYTES,
})

REPOSITORY_DESCRIPTION_MAX_LENGTH = 200
_S3_DOWNLOAD_CHUNK_BYTES = 64 * 1024
```

With the defaults, the download cap is 262,144,000 + 16,777,216 = 278,921,216 bytes.

### `ZipLimitExceededError` (3.2)

Defined directly after `UnsafeZipMemberError` (`:120`), with the same docstring shape:

```python
class ZipLimitExceededError(ValueError):
    """Raised when a source zip's central directory exceeds an effective limit.

    The message names the measured value, the limit, and the settings key
    that raises it. A member name in the message is already escaped, so the
    message is safe to print or log as is. It never contains the source
    location.

    Example:
        >>> raise ZipLimitExceededError(
        ...     "zip has 10001 entries; the limit is 10000 "
        ...     "(repositories.source_limits.max_members)")
        Traceback (most recent call last):
        ...
        ZipLimitExceededError: zip has 10001 entries; the limit is 10000 (repositories.source_limits.max_members)
    """
```

### `_resolve_source_limits(settings)` (4.1 to 4.5)

A pure module function, so it can be tested without building a `RepositoryCreator` (D2). It raises `ValueError` with the one line to print. `__init__()` prints and exits.

```python
def _resolve_source_limits(settings: Dict) -> Dict[str, int]:
    repositories = settings.get("repositories", {})
    if not isinstance(repositories, dict):
        raise ValueError("Invalid setting repositories: must be an object")

    overrides = repositories.get("source_limits", {})
    if not isinstance(overrides, dict):
        raise ValueError(f"Invalid setting {SOURCE_LIMITS_SETTING}: must be an object")

    for key in overrides:
        if key not in DEFAULT_SOURCE_LIMITS:
            raise ValueError(
                f"Invalid setting {SOURCE_LIMITS_SETTING}: unknown key {key!r}. "
                f"Allowed keys: {', '.join(DEFAULT_SOURCE_LIMITS)}"
            )

    limits = dict(DEFAULT_SOURCE_LIMITS)
    for key in DEFAULT_SOURCE_LIMITS:
        if key not in overrides:
            continue
        value = overrides[key]
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(
                f"Invalid setting {SOURCE_LIMITS_SETTING}.{key}: "
                f"must be a whole number greater than 0"
            )
        limits[key] = value
    return limits
```

- A missing `repositories`, a missing `source_limits`, and a missing key use the defaults (4.1). A partial object keeps the other defaults.
- The `bool` check comes first because `bool` is a subclass of `int` (4.3). JSON `1e3` loads as a `float` and is rejected.
- There is no upper bound (4.5).
- Unknown keys are reported before bad values, in the object's key order. Bad values are reported in `DEFAULT_SOURCE_LIMITS` order. Only the first problem is reported (4.3, "one line").
- The key is shown through `repr()` (4.3). JSON object keys are always `str`, so `repr()` quotes the key and escapes control characters in it. The bad value itself is not echoed.

Google-style docstring with Args, Returns, Raises (`ValueError`), and an Example showing a partial override and an invalid value.

### `_redact(text)` (7.5 SEC)

A private copy of `_redact()` in `cli/update.py` (`:103`), with the same three patterns (`_URL_USERINFO_PATTERN`, `_SENSITIVE_QUERY_PATTERN`, `_TOKEN_PATTERN`) and `REDACTED_TEXT = "***"`. It replaces URL user info, sensitive query values (`token`, `signature`, `secret`, `password`, `credential`, `auth`, `key`), AWS access key IDs, GitHub tokens, and bearer tokens. `update.py` must not change (10.5) and `12.8` limits the changed files, so the helper is copied, not moved to `cli/lib/` (D5).

It is applied to the exception text in the download failure log lines (7.2, 7.3). The 7.1 log line has no exception text. The `Downloading zip from S3:` and `Downloading zip from GitHub:` lines stay unredacted, as 6.5 and 8.3 require. The existing docs warning not to put credentials in URLs covers them.

## `RepositoryCreator.__init__()` (4.2 to 4.4, A5)

The provider lookup at `:179` changes so a non-object `repositories` does not raise `AttributeError` before the limits check can name it (D6):

```python
repositories = self.settings.get('repositories', {})
default_provider = repositories.get('provider', 'codecommit') if isinstance(repositories, dict) else 'codecommit'
self.provider = provider if provider else default_provider
if self.provider not in VALID_PROVIDERS:
    ...  # unchanged

try:
    self.source_limits = _resolve_source_limits(self.settings)
except ValueError as e:
    click.echo(Colorize.error(str(e)))
    Log.error(str(e))
    sys.exit(1)

if self.provider == 'github':
    ...  # GitHub CLI checks, unchanged
```

The check runs on every run, with or without a source, immediately after the provider check and before the GitHub CLI checks (4.2). `__init__()` runs before `main()` calls `repository_exists()` or `create_and_seed_repository()`, so an invalid setting stops the run before any download and any repository call (4.4). The AWS session is still built first, as PLAN.md Section 5 accepts.

### Class-level default (D1)

```python
class RepositoryCreator:
    # Replaced per instance in __init__. The class value lets instances
    # built without __init__ use the defaults.
    source_limits = DEFAULT_SOURCE_LIMITS
```

Many existing tests build creators with `RepositoryCreator.__new__()` and then call `_download_and_extract_into()`. With the class attribute they get the default limits and keep passing (11.10). New tests set small limits with `creator.source_limits = {...}` (11.1).

## `parse_s3_url()` (6.1)

```python
def parse_s3_url(self, s3_uri: str) -> tuple[str, str, Optional[str]]:
    try:
        parsed = urlparse(s3_uri)
        if parsed.scheme != 's3':
            raise ValueError("URL must be an S3 URL starting with 's3://'")
        version_ids = parse_qs(parsed.query).get('versionId')
        version_id = version_ids[0] if version_ids else None
        return parsed.netloc, parsed.path.lstrip('/'), version_id
    except ValueError as e:
        ...  # unchanged: print, log, exit 1
```

- The return annotation matches `parse_s3_url()` in `cli/deploy.py` (`:623`). The implementation differs: `deploy.py` splits on `?`, this one uses `parse_qs` as 6.1 requires.
- Other query parameters are ignored (6.1). `parse_qs` drops blank values, so `?versionId=` returns `None` and the current version is downloaded. `_determine_source()` accepts that form today because its regex is anchored only at the start.
- `parse_qs` percent-decodes the value. S3 version IDs use URL-safe characters, so a copied version ID is unchanged.
- The only caller is `_download_source()`.

The docstring gains Args, Returns, and an Example for both forms.

## `create_and_seed_repository()` (1.1 to 1.8)

```python
def create_and_seed_repository(self):
    temp_dir = None
    if self.source:
        # Preparation. No repository exists yet, so a failure here prints its
        # own message and exits 1 without any repository cleanup.
        # _download_and_extract removes its directory on failure and hands it
        # over on success.
        temp_dir = self._download_and_extract()

    try:
        # If this fails, the repository was not created by this run, so no
        # cleanup is offered.
        self._create_repository()

        # From here until seeding completes, steps run against a repository
        # this run just created. ... (existing comment, with the download and
        # extract step removed from the list of covered steps)
        try:
            self._create_dev_test_branches()
            if self.source:
                self._seed_repository(temp_dir)
        except (Exception, SystemExit) as e:
            ...  # unchanged: GitHub handler on failure, then _cleanup_github_clone, re-raise
        except BaseException:
            ...  # unchanged

        if self.source:
            ...  # merge or --skip-test-merge notice, unchanged
    finally:
        # _seed_repository_* already removed the directory on the seeding path.
        # _remove_temp_dir ignores a missing directory and None.
        self._remove_temp_dir(temp_dir)
```

| Path | Effect |
|------|--------|
| Preparation fails (limit, download, unsafe member, invalid zip) | `sys.exit(1)` from inside preparation. None of `_create_repository`, `_create_dev_test_branches`, `_seed_repository`, `_handle_github_seeding_failure`, `_delete_codecommit_repository` runs (1.3). The directory is removed by `_download_and_extract` (1.7) |
| `KeyboardInterrupt` during preparation | Removed by `_download_and_extract`, propagates (7.5) |
| `_create_repository` fails | Its messages and exit status unchanged, no cleanup offered (1.6). The outer `finally` removes the directory (1.5) |
| `_create_dev_test_branches` fails | Today's handling: CodeCommit deletes inside the step, GitHub handler once (1.4, 2.2). The outer `finally` removes the directory |
| `_seed_repository` fails | Today's handling. The seed method removes the directory, the outer `finally` is a no-op |
| `KeyboardInterrupt` after preparation | Seed clone removed by the inner `except BaseException`, directory removed by the outer `finally` |
| Normal completion | Seed method removes the directory, outer `finally` is a no-op |
| No source | `temp_dir` stays `None`, only `_create_repository` and `_create_dev_test_branches` run (1.2) |

`_remove_temp_dir()` calls `shutil.rmtree(path, ignore_errors=True)` and returns early on `None`, so a second removal is not an error (1.5).

A docstring is added (12.3): the order, which failures offer cleanup, and temp directory ownership. This replaces the ownership comment at `:283-296` (1.8).

## Preparation: `_download_and_extract_into()` (2.1, 3, 7, 8)

`_download_and_extract()` is unchanged apart from its docstring: "removes it here before the failure propagates" stays true, and the docstring now says the caller is `create_and_seed_repository()`, before any repository exists (1.7, 1.8).

```python
def _download_and_extract_into(self, temp_dir):
    zip_path = os.path.join(temp_dir, 'source.zip')

    # Download step. Exits 1 on failure, so a failed download never reaches
    # the zip open below (7.4).
    self._download_source(zip_path)

    try:
        with zipfile.ZipFile(zip_path, 'r') as zip_ref:
            # Before the prefix scan and before any directory or file is created
            self._check_zip_limits(zip_ref)

            ...  # GitHub common-prefix scan, unchanged
            ...  # member loop, unchanged (containment, read whole, write_bytes)

        os.remove(zip_path)
        ...  # file count log and echo, unchanged
        return temp_dir

    except Exception as e:
        if isinstance(e, ZipLimitExceededError):
            click.echo(Colorize.error(f"Source zip exceeds a limit: {e}. No repository was created."))
            Log.error(f"Source zip exceeds a limit: {e}")
        elif isinstance(e, UnsafeZipMemberError):
            click.echo(Colorize.error(f"Unsafe source zip: {e}. No repository was created."))
            Log.error(f"Unsafe source zip rejected: {e}")
        else:
            click.echo(Colorize.error(
                "Error in download and extract process. Check logs for more information. "
                "No repository was created."))
            Log.error(f"Error in download and extract process: {str(e)}")
        # No repository exists yet, so there is nothing to delete.
        # The temp dir is removed by _download_and_extract.
        sys.exit(1)
```

- The `if self.provider == 'codecommit': self._delete_codecommit_repository()` branch at `:812-813` is removed (2.1). Deletion in `_create_dev_test_branches_codecommit()` (`:570`), `_seed_collect_files()` (`:866`), `_seed_repository_codecommit()` (`:926`, `:937`), and the GitHub handler is unchanged (2.2).
- The log entries for the unsafe member and generic failures stay as they are (8.1, 8.2).
- A limit violation fails the whole run. No member is skipped (3.10). The member loop still reads each member whole and writes it with `write_bytes` (3.11).
- The invalid source type branch moves into `_download_source()` with its text unchanged. It is unreachable from `main()` because `_determine_source()` only returns `s3` or `github`.
- A Google-style docstring is added (12.3): the two steps, which exceptions end the run, and that the method exits 1 rather than raising.

### `_check_zip_limits(zip_ref)` (3.3 to 3.8)

```python
def _check_zip_limits(self, zip_ref: zipfile.ZipFile) -> None:
    limits = self.source_limits
    entries = zip_ref.filelist

    max_members = limits['max_members']
    if len(entries) > max_members:
        raise ZipLimitExceededError(
            f"zip has {len(entries)} entries; the limit is {max_members} "
            f"({SOURCE_LIMITS_SETTING}.max_members)")

    max_member_bytes = limits['max_member_bytes']
    max_total_bytes = limits['max_total_bytes']
    total_bytes = 0
    for zip_info in entries:
        if zip_info.file_size > max_member_bytes:
            raise ZipLimitExceededError(
                f"zip member {self._escape_member_name(zip_info.filename)} is "
                f"{zip_info.file_size} bytes; the limit is {max_member_bytes} "
                f"({SOURCE_LIMITS_SETTING}.max_member_bytes)")
        total_bytes += zip_info.file_size
        if total_bytes > max_total_bytes:
            raise ZipLimitExceededError(
                f"zip entries total at least {total_bytes} bytes; the limit is "
                f"{max_total_bytes} ({SOURCE_LIMITS_SETTING}.max_total_bytes)")
```

- `zip_ref.filelist` holds every central directory entry: directory entries, the GitHub root directory entry that extraction skips, and every entry with a duplicate name (`ZipFile.NameToInfo` keeps only the last, `filelist` keeps all). That gives the count 3.5 requires.
- Only `ZipInfo.file_size` is read. No member data is opened (3.4). PLAN.md claim 4 shows why the declared size bounds what a read can return. Test 11.4 pins it.
- The check order is the one in 3.6. Values equal to a limit pass because every comparison is `>` (3.7).
- The total message says "at least" because the check stops at the first entry that pushes the running total over the limit. Sizes are never negative, so the running total passes the limit exactly when the full sum does. The property test in 11.5 relies on this.
- `_escape_member_name()` (`:611`) quotes the name, escapes control characters, and cuts it to 200 characters (3.8). The message never contains the source location.
- The `filelist` is already in memory when the zip opens. A zip with a huge central directory is bounded by the download cap.

Example messages, as printed by 3.9:

```text
Source zip exceeds a limit: zip has 10001 entries; the limit is 10000 (repositories.source_limits.max_members). No repository was created.
Source zip exceeds a limit: zip member 'assets/video.bin' is 26214401 bytes; the limit is 26214400 (repositories.source_limits.max_member_bytes). No repository was created.
Source zip exceeds a limit: zip entries total at least 262144001 bytes; the limit is 262144000 (repositories.source_limits.max_total_bytes). No repository was created.
```

## Download step (5.9, 6, 7)

### `_source_download_cap()` (4.6)

Returns `self.source_limits['max_total_bytes'] + SOURCE_ZIP_DOWNLOAD_MARGIN_BYTES`. Both download paths and the 7.1 message use it.

### `_download_source(zip_path)`

```python
def _download_source(self, zip_path: str) -> None:
    download_cap = self._source_download_cap()
    s3_bucket = None
    is_public = False

    if self.source_type == 's3':
        s3_bucket, s3_key, s3_version_id = self.parse_s3_url(self.source)
        click.echo(Colorize.output_with_value("Downloading zip from S3:", self.source))
        Log.info(f"Downloading zip from S3: {self.source}")
        is_public = self.is_bucket_public(s3_bucket)
        s3_client = self.s3_client_anonymous if is_public else self.s3_client
    elif self.source_type == 'github':
        click.echo(Colorize.output_with_value("Downloading zip from GitHub:", self.source))
        Log.info(f"Downloading zip from GitHub: {self.source}")
    else:
        ...  # "Invalid source type" print, log, exit 1 (moved, text unchanged)

    try:
        if self.source_type == 's3':
            self._download_s3_object(s3_client, s3_bucket, s3_key, s3_version_id, zip_path, download_cap)
        else:
            GitHubUtils.download_zip_from_url(self.source, zip_path, max_bytes=download_cap)
    except DownloadSizeExceededError:
        message = (f"Source zip download exceeds the size limit of {download_cap} bytes "
                   f"({SOURCE_LIMITS_SETTING}.max_total_bytes plus 16 MiB)")
        click.echo(Colorize.error(f"{message}. No repository was created."))
        Log.error(message)
        sys.exit(1)
    except botocore.exceptions.ClientError as e:
        code = e.response.get('Error', {}).get('Code', '')
        hint = ''
        if code in ('AccessDenied', '403'):
            hint = ' ' + self._s3_access_denied_sentence(s3_bucket, is_public)
        message = f"Could not download the source zip from S3 bucket '{s3_bucket}' ({code})."
        click.echo(Colorize.error(f"{message}{hint} No repository was created."))
        Log.error(f"{message}{hint} {_redact(str(e))}")
        sys.exit(1)
    except Exception as e:
        click.echo(Colorize.error(
            "Could not download the source zip. Check logs for more information. "
            "No repository was created."))
        Log.error(f"Could not download the source zip: {_redact(str(e))}")
        sys.exit(1)
```

- The `Downloading zip from S3:` and `Downloading zip from GitHub:` lines and log entries are unchanged (6.5, 8.3). No new message repeats the source location (8.3). The 7.2 message names the bucket, which 7.2 requires.
- `is_bucket_public()` is called once and its result reused for the client and the hint. Today it is called twice with the same result.
- The hint sentences are today's text (`:717-720`), kept in a small private helper so the wording lives in one place. `discover_s3_file_list()` (`:1213`) keeps its own copy, unchanged (10.4).
- `ClientError` only comes from the S3 path. `botocore.exceptions.ClientError` is caught by class, so it works when tests replace `GitHubUtils`.
- `except Exception` catches `botocore` connection and endpoint errors, the `Failed to download ZIP file:` exception from `gh_utils`, a timeout, and `OSError` while writing (7.3). `KeyboardInterrupt` and `SystemExit` are not `Exception` subclasses, so they propagate unchanged (7.5).
- `DownloadSizeExceededError` is caught first. On the GitHub path it is never wrapped (5.8).
- Every branch exits, so no failure reaches `zipfile.ZipFile(zip_path)` (7.4).
- A partial `source.zip` stays inside `temp_dir`, which `_download_and_extract()` removes.

### `_download_s3_object(...)` (6.2 to 6.4)

A static method, so tests can call it with a mocked client and no creator.

```python
@staticmethod
def _download_s3_object(s3_client, bucket: str, key: str, version_id: Optional[str],
                        zip_path: str, max_bytes: int) -> None:
    request = {'Bucket': bucket, 'Key': key}
    if version_id is not None:
        request['VersionId'] = version_id
    response = s3_client.get_object(**request)
    body = response['Body']
    try:
        content_length = response.get('ContentLength')
        if isinstance(content_length, int) and content_length > max_bytes:
            raise DownloadSizeExceededError(max_bytes)
        written_bytes = 0
        with open(zip_path, 'wb') as zip_file:
            for chunk in body.iter_chunks(chunk_size=_S3_DOWNLOAD_CHUNK_BYTES):
                written_bytes += len(chunk)
                if written_bytes > max_bytes:
                    raise DownloadSizeExceededError(max_bytes)
                zip_file.write(chunk)
    finally:
        body.close()
```

- `get_object` replaces `download_file` (6.2). The client choice is today's: anonymous for buckets marked `anonymous` in `app_starters`, authenticated otherwise.
- `VersionId` is sent only when the URL has one (6.2). Pinning a version needs `s3:GetObjectVersion` instead of `s3:GetObject`, and for anonymous access the bucket policy must grant it to everyone.
- An oversized `ContentLength` fails before the body is read and before `source.zip` is created (6.3, A2).
- The chunk that would push the count over the cap is not written. A body of exactly `max_bytes` succeeds (6.4).
- The body is closed in `finally` on every path (6.4). Closing an unread body drops the connection, which is what an oversized object needs.
- This is a single stream instead of `download_file`'s parallel ranged parts. The cap keeps downloads near 266 MiB at most (PLAN.md Section 8).

## `cli/lib/gh_utils.py` (5.1 to 5.8)

```python
REQUEST_TIMEOUT_SECONDS = (10, 60)  # (connect, read) for requests.get


class DownloadSizeExceededError(Exception):
    """Raised when a download is larger than the allowed number of bytes.

    The message gives the limit in bytes and never contains the URL.

    Attributes:
        max_bytes (int): The limit that was exceeded.

    Example:
        >>> raise DownloadSizeExceededError(1024)
        Traceback (most recent call last):
        ...
        DownloadSizeExceededError: download exceeds the size limit of 1024 bytes
    """

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max_bytes
        super().__init__(f"download exceeds the size limit of {max_bytes} bytes")


def _parse_content_length(value: Optional[str]) -> Optional[int]:
    """Return Content-Length as an int, or None when missing or not an integer."""
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
```

`download_zip_from_url()`:

```python
@staticmethod
def download_zip_from_url(url: str, zip_path: Optional[str] = None,
                          max_bytes: Optional[int] = None) -> str:
    temp_file_created = False
    response = None
    try:
        if zip_path is None:
            ...  # NamedTemporaryFile, unchanged
        response = requests.get(url, stream=True, timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()

        if max_bytes is not None:
            declared = _parse_content_length(response.headers.get('Content-Length'))
            if declared is not None and declared > max_bytes:
                raise DownloadSizeExceededError(max_bytes)

        written_bytes = 0
        with open(zip_path, 'wb') as f:
            for chunk in response.iter_content(chunk_size=8192):
                if max_bytes is not None:
                    written_bytes += len(chunk)
                    if written_bytes > max_bytes:
                        raise DownloadSizeExceededError(max_bytes)
                f.write(chunk)
        return zip_path
    except DownloadSizeExceededError:
        # A partial zip is useless to every caller, so remove it whoever created it
        if zip_path and os.path.exists(zip_path):
            os.unlink(zip_path)
        raise
    except requests.exceptions.RequestException as e:
        ...  # unchanged: remove only a file this call created, then
        raise Exception(f"Failed to download ZIP file: {str(e)}")
    finally:
        if response is not None:
            response.close()
```

- Both `requests.get` calls pass `timeout=REQUEST_TIMEOUT_SECONDS` (5.2). A timeout raises `requests.exceptions.Timeout`, a `RequestException`, so it is wrapped as today (5.8). `get_latest_release()` wraps it as `Failed to get latest release:`, as today.
- `max_bytes=None` skips both checks, so behavior matches today apart from the timeout (5.3). The `finally` close does not change what the caller sees: the body has been read in full by then.
- A `Content-Length` over the cap raises before the file is opened, so no data is written (5.5). A missing or unparseable header falls back to counting.
- `iter_content` yields decoded bytes. With a `Content-Encoding` the header is the encoded length, so the early check may pass and the count, which measures what is written, still applies. GitHub archive downloads are not sent with a content encoding.
- The partial file is removed on a size error even at a caller-supplied path (5.7, A3). Other failures keep today's rule (remove only a file this call created).
- `DownloadSizeExceededError` is re-raised as is (5.8). It is not a `RequestException`, so the `except` order only matters for readability.
- Docstrings are rewritten in Google style with Args, Returns, Raises, and Example (12.3). `get_latest_release()` gains a Raises entry.

The commented-out older `download_zip_from_url` (`:259-282`) is left as is.

## Repository descriptions (9.1 to 9.3)

```python
def _repository_description(self) -> str:
    if self.source:
        description = f"Repository seeded from {self.source}"
    else:
        description = "Repository created by create_repo.py"
    description = re.sub(r'[\s\x00-\x1f\x7f-\x9f]+', ' ', description).strip()
    if len(description) > REPOSITORY_DESCRIPTION_MAX_LENGTH:
        description = description[:REPOSITORY_DESCRIPTION_MAX_LENGTH - 3] + '...'
    return description
```

- Unicode category `Cc` is exactly U+0000 to U+001F and U+007F to U+009F, so the character class covers 9.2 without `unicodedata` (D7). `\s` on a `str` pattern matches Unicode whitespace.
- `_create_repository_codecommit()` passes it as `repositoryDescription` (`:435`). `_create_repository_github()` passes it as the third argument to `GitHubUtils.create_repo()` (`:455`). The literal `"asdf"` is removed (9.3).
- `gh repo create` receives the description as a list argument with no shell (`gh_utils.py:333-344`), so no quoting is needed.

## Help text (12.6)

The second paragraph of the `EPILOG` notes (`:1555-1557`) is replaced with:

```text
    The source (--source or a selected application starter) is downloaded and
    checked before the repository is created. If the source cannot be
    downloaded or is rejected (for example, it exceeds the size limits in
    repositories.source_limits), the script exits with status 1 and no
    repository is created.

    If a step fails after a GitHub repository is created (branch structure or
    seeding), you are asked whether to delete the repository (default N). Use
    --cleanup-on-failure to delete it without a prompt, for example in headless
    or CI/CD runs.
```

The `--cleanup-on-failure` help string stays as it is.

## Error handling summary

| Condition | Console (`Colorize.error`) | Log (`Log.error`) | Exit |
|-----------|---------------------------|-------------------|------|
| Invalid `repositories` or `source_limits` | `Invalid setting ...` | same | 1, in `__init__` |
| Download over the cap (either path) | `Source zip download exceeds the size limit of <cap> bytes (repositories.source_limits.max_total_bytes plus 16 MiB). No repository was created.` | same, without the no-repository ending | 1 |
| S3 `ClientError` | `Could not download the source zip from S3 bucket '<bucket>' (<code>).<hint> No repository was created.` | message, hint, and redacted error text | 1 |
| Other download exception | `Could not download the source zip. Check logs for more information. No repository was created.` | `Could not download the source zip: <redacted text>` | 1 |
| Limit violation | `Source zip exceeds a limit: <message>. No repository was created.` | `Source zip exceeds a limit: <message>` | 1 |
| Unsafe member | `Unsafe source zip: <message>. No repository was created.` | `Unsafe source zip rejected: <message>` (unchanged) | 1 |
| Not a zip, read error | `Error in download and extract process. Check logs for more information. No repository was created.` | unchanged | 1 |
| `KeyboardInterrupt` in preparation | none | none | propagates (7.5) |
| Failures after the repository exists | unchanged | unchanged | unchanged |

## Testing strategy

All tests run under `cli/requirements-test.txt` with no AWS, network, GitHub, or real git, and rely on the autouse `branch_check` fixture (11.1). Zips are built in `tmp_path` or in memory. Limit tests set small limits on `creator.source_limits`, never zips of the default sizes.

### `tests/test_create_repo_source_order.py` (11.2)

Creators are built with `__new__` and the methods in 1.1 replaced by mocks attached to one parent `Mock`, so `mock_calls` gives the order. Parametrized over `codecommit` and `github`.

| Case | Assertion |
|------|-----------|
| Source set, all succeed | Order is `_download_and_extract`, `_create_repository`, `_create_dev_test_branches`, `_seed_repository(<dir>)`, `_merge_dev_to_test`. With `skip_test_merge`, `_skip_test_merge_notice` instead of the merge |
| No source | Only `_create_repository`, `_create_dev_test_branches`; `_download_and_extract` not called |
| Real `_download_and_extract` with a limit failure, a download failure (`ClientError`, `DownloadSizeExceededError`, `RuntimeError`), an unsafe member, and a non-zip (parametrized) | `SystemExit(1)`; none of the five methods in 1.3 called |
| `_create_repository` raises `SystemExit(1)` after real preparation | Extracted directory no longer exists; `_handle_github_seeding_failure` not called |
| `_create_dev_test_branches` raises `SystemExit(1)` | Directory removed; GitHub: handler called once |
| `_seed_repository` raises `SystemExit(1)` (GitHub) | Handler called once |
| `_create_dev_test_branches` raises `KeyboardInterrupt` | Directory removed; `KeyboardInterrupt` propagates; handler not called |
| `_seed_repository` already removed the directory | No error from the second removal |

### `tests/test_create_repo_zip_limits.py` (11.3 to 11.5)

- For each limit (parametrized): at the limit passes; one over fails with `SystemExit(1)`, the exact console line from 3.9 and the log line without the ending.
- Directory entries count toward `max_members`. Two entries with the same name count twice (built with `ZipFile.writestr` twice, which warns `Duplicate name`; the warning is filtered in the test).
- A GitHub-style zip whose root entry would be skipped: the root entry counts.
- First violation in 3.6 order: a zip over the count and the member limit reports the count; a zip whose first entry is over the member limit and whose later entries push the total over reports the member.
- Nothing created: after a limit failure in `_download_and_extract_into(tmp)`, the directory holds only `source.zip`. Through `_download_and_extract()`, the directory is gone.
- A member named `big\x1b[31m.bin` over the member limit: the message contains `\\x1b` and not `\x1b`.
- The message never contains the source location.
- **Declared size pin (11.4).** In memory, a `ZIP_DEFLATED` member of 256 KiB of zeros. A helper finds the central directory header (`PK\x01\x02`) and rewrites the 4-byte uncompressed size at offset 24. Patched to 100: `zip_ref.read()` raises `zipfile.BadZipFile`. Patched to 1 MiB: `read()` returns the 256 KiB of real data.
- **Property test (11.5).** `hypothesis` generates `st.lists(st.integers(0, 64), max_size=30)` and three limits from `st.integers(1, 200)`. A stand-in `zip_ref` is a `SimpleNamespace(filelist=[ZipInfo(...)])` with `file_size` set. `_check_zip_limits()` passes exactly when `len <= max_members`, `max(sizes) <= max_member_bytes`, and `sum <= max_total_bytes`, and raises `ZipLimitExceededError` otherwise.

### `tests/test_create_repo_source_limits_settings.py` (11.6)

`_resolve_source_limits()` directly:

| Settings | Result |
|----------|--------|
| `{}`, `{"repositories": {}}`, `{"repositories": {"provider": "github"}}` | defaults |
| `{"source_limits": {"max_members": 50}}` | `max_members` 50, others default |
| each key above its default | accepted |
| `{"source_limits": {"max_files": 5}}` | `ValueError`, message contains `'max_files'` |
| `"10"`, `1.5`, `True`, `False`, `0`, `-1` for each key | `ValueError` naming `repositories.source_limits.<key>` |
| `{"repositories": []}`, `{"repositories": "x"}` | `Invalid setting repositories: must be an object` |
| `{"source_limits": []}`, `{"source_limits": 5}` | `Invalid setting repositories.source_limits: must be an object` |

Through `__init__()`, with `AWSSessionManager`, `boto3`, and `DefaultsLoader` patched in `create_repo` and `load_settings` returning the settings: an invalid setting gives `SystemExit(1)`, one `Colorize.error` line, one `Log.error` line; with `provider='github'`, `GitHubUtils.is_installed` is not called; with `{"repositories": []}` and no `--provider`, the message names `repositories` (no `AttributeError`). A valid override is stored on `creator.source_limits`. No `s3_client` or `codecommit_client` method is called.

### `tests/test_gh_utils_download_cap.py` (11.7)

`requests.get` patched in `lib.gh_utils`; the fake response has `headers`, `iter_content`, `raise_for_status`, and `close`.

- Both `download_zip_from_url` and `get_latest_release` pass `timeout=(10, 60)`.
- `max_bytes=None`: content written as served, return value is the path, no size error even for a large body.
- `Content-Length` over the cap: `DownloadSizeExceededError`, `iter_content` not called, the file does not exist.
- `Content-Length` missing and `"abc"`: counting applies.
- Body of `max_bytes + 1`: raises, the file is removed for both a caller-supplied path and a temp file; `close` called. Body of exactly `max_bytes`: succeeds.
- The exception is `DownloadSizeExceededError`, not the wrapped `Exception`, and its message has no URL.
- `requests.exceptions.Timeout` and `ConnectionError`: raise `Exception("Failed to download ZIP file: ...")` as today.

### `tests/test_create_repo_s3_download.py` (11.8)

- `parse_s3_url`: `s3://b/k.zip` gives `('b', 'k.zip', None)`; `?versionId=abc` gives `'abc'`; `?versionId=abc&x=1` gives `'abc'`; `?versionId=` gives `None`; `?versionId=a&versionId=b` gives `'a'`.
- `_download_s3_object` with a mock client: `get_object` called with `VersionId` only when one is given; `ContentLength` over the cap raises before `iter_chunks` is called and before the file exists; a body of `cap + 1` raises and the over-cap chunk is not written; a body of exactly `cap` succeeds; `Body.close` called on success, size error, and an exception from `iter_chunks`.
- `_download_source` through `_download_and_extract_into`: `AccessDenied` and `403` print the 7.2 line with the anonymous or authenticated hint (by `is_bucket_public`); `NoSuchKey` prints it with no hint; a `botocore.exceptions.EndpointConnectionError` prints the 7.3 line; `zipfile.ZipFile` (patched with a spy) is never called after a download failure.
- Redaction (7.5 SEC): a GitHub download failing with `Exception("Failed to download ZIP file: 404 ... for url: https://u:p@github.com/o/r.zip?token=SECRET")` logs a line without `u:p` or `SECRET`.

### `tests/test_create_repo_description.py` (11.9)

For both providers (`codecommit_client.create_repository` and `GitHubUtils.create_repo` mocked): a source gives `Repository seeded from <source>`; no source gives `Repository created by create_repo.py`; a source with `\n`, `\t`, and `\x1b` gives single spaces and no control characters; a 300-character source gives 200 characters ending with `...`. The GitHub call no longer receives `"asdf"`.

### Existing tests (11.10)

Changed, as listed in PLAN.md Section 5:

| File | Change |
|------|--------|
| `tests/test_create_repo_zip_safety.py` | `_stub_download` (`:326`) stubs `get_object` with a fake body (`iter_chunks`, `close`) and accepts `max_bytes` in the GitHub stub. `TestFlowUnchanged` (`:1756`) asserts the new order. `TestFailurePath` (`:777`): no CodeCommit delete and no GitHub handler after an extraction failure; message endings. `TestOtherFailuresUnchanged` S3 tests (`:1693`, `:1710`) assert the 7.2 messages and exit 1 |
| `tests/test_create_repo_download_failure_cleanup.py` | `TestGithubDownloadFailure` (`:93`): no prompt, no delete, 7.2 or 7.3 message. `test_extract_failure_deletes_via_codecommit_and_skips_github_cleanup` (`:292`): no delete |
| `tests/test_create_repo_tempdir_cleanup.py` | `download_file` stubs to `get_object`. `:191` and `:205`: no delete; the temp directory is still removed |
| `tests/test_create_repo_byte_fidelity.py` | S3 stub (`:211`) to `get_object`; GitHub stubs (`:258`, `:439`, `:563`) accept `max_bytes` |
| `tests/test_create_repo_codecommit_delete.py` | `write_bad_zip` stubs (`:230`, `:305`) to `get_object`. Delete assertions that follow an extraction failure change to "not called". Batch and seed delete tests stay |
| `tests/test_create_repo_merge.py` | Flow tests assert the new call order where they record it |

Containment, escaping, seeding, merge, and batch-failure tests keep their assertions. The full suite runs before the work is finished.

## Versioning, changelog, and docs

### `VERSION` (12.1, 12.2)

- `cli/create_repo.py`: `v0.3.0/2026-12-21` to `v0.4.0/<date of the change>`.
- `cli/lib/gh_utils.py`: `v0.2.0/2026-11-14` to `v0.3.0/<date of the change>`.

### `CHANGELOG.md` (12.7)

Added under `## v0.0.23 (unreleased)`. Existing text is not edited. Each entry links `[Spec: 0-0-23-create-repo-py-zip-source-hardening](.kiro/specs/0-0-23-create-repo-py-zip-source-hardening/)`.

- `### Changed`, `Script: create_repo.py v0.4.0`, addresses #17: the source is downloaded and checked before the repository is created, so a source that cannot be downloaded or is rejected exits 1 and leaves no repository. GitHub users no longer see the delete prompt for source failures, and no CodeCommit repository is created and deleted. Failures after the repository exists keep the delete prompt, `--cleanup-on-failure`, and CodeCommit deletion. New messages end with `No repository was created.`.
- `### Changed`, `Script: create_repo.py v0.4.0`: new repositories get the description `Repository seeded from <source>` or `Repository created by create_repo.py` (GitHub previously got `asdf`, CodeCommit without a source got `Repository seeded from None`).
- `### Fixed`, `Script: create_repo.py v0.4.0`: `?versionId=` on an `s3://` source now downloads that version. Pinning a version needs `s3:GetObjectVersion`; for a public bucket, the bucket policy must grant it.
- `### Security`, `Script: create_repo.py v0.4.0`, addresses #16: limits of 10,000 entries, 25 MiB per entry, and 250 MiB in total, checked from the zip's central directory before anything is written; all entries count; a violation exits 1. They can be raised with `repositories.source_limits` in `defaults/settings.json`, and invalid values stop the script. **Action for admins** of organizations whose sources exceed the defaults: add `repositories.source_limits` before or right after updating, with the JSON example.
- `### Security`, `Script: create_repo.py v0.4.0` and `Library: gh_utils.py v0.3.0`: the compressed download stops at `max_total_bytes` plus 16 MiB; `requests.get` calls use a 10-second connect and 60-second read timeout; download failure log lines redact credentials. `Library: gh_utils.py v0.3.0` adds `REQUEST_TIMEOUT_SECONDS`, `DownloadSizeExceededError`, and the `max_bytes` parameter of `download_zip_from_url()`.

### `docs/SCRIPT-GUIDE.md` (12.4)

The paragraph at `:84` is replaced. The warning blockquote above it stays.

```markdown
The script downloads and checks the source zip before it creates the repository. If the source cannot be downloaded, exceeds a limit, or contains a path that resolves outside the extraction directory, the script reports the problem and exits with status 1, and no repository is created. If a later step fails (creating the branches or seeding), a CodeCommit repository created for the run is deleted, and a GitHub repository is kept unless you answer `y` to the "Delete repository? (y/N)" prompt or run the script with `--cleanup-on-failure`.

### Source zip limits

| Limit | Default | Setting |
|-------|---------|---------|
| Entries in the zip | 10,000 | `max_members` |
| Uncompressed size of one entry | 25 MiB (26,214,400 bytes) | `max_member_bytes` |
| Uncompressed size of all entries | 250 MiB (262,144,000 bytes) | `max_total_bytes` |

Every entry counts, including directory entries and entries with the same name. Sizes are read from the zip's directory before any file is written. The download itself stops once it is larger than `max_total_bytes` plus 16 MiB.

To raise a limit, add `repositories.source_limits` to `defaults/settings.json`. Keys you leave out keep their defaults. Values must be whole numbers greater than 0. An unknown key or an invalid value stops the script with exit status 1.

    {
        "repositories": {
            "provider": "codecommit",
            "source_limits": {
                "max_members": 20000,
                "max_total_bytes": 524288000
            }
        }
    }

### Pinning an S3 object version

An `s3://` source may end with `?versionId=<version>`, for example `--source s3://my-bucket/starters/app.zip?versionId=3HL4kqtJlcpXroDTDmJ.rmSpXd3dIbrHY`. The script downloads that version. This needs `s3:GetObjectVersion` on the object. For a public bucket, the bucket policy must grant `s3:GetObjectVersion`.
```

The JSON example is written as a fenced `json` block in the guide; it is indented here only to nest it in this design.

### `README.md` (12.5)

After the `updates` JSON and warning in `### Updates` (`:242`), a short paragraph and example:

```markdown
`create_repo.py` limits the size of source zips. To raise the limits, add `repositories.source_limits` to `defaults/settings.json`. See [Source zip limits](docs/SCRIPT-GUIDE.md#source-zip-limits) in the script guide.
```

followed by a `json` block with `"repositories": {"source_limits": {"max_total_bytes": 524288000}}`.

## Verification (13.1 to 13.4)

The implementing agent runs the test suite only. The maintainer runs 13.1 to 13.3 against a test AWS account before release. The agent does not create, seed, or delete real repositories, or call AWS or GitHub, without the maintainer's go-ahead (13.4).

## Design decisions beyond the requirements

| # | Decision | Why |
|---|----------|-----|
| D1 | `RepositoryCreator.source_limits` has a class-level default (`DEFAULT_SOURCE_LIMITS`, read-only), replaced per instance in `__init__` | Existing tests build creators with `__new__` and call the extraction step. They keep passing without new setup (11.10). `MappingProxyType` stops a test or caller from changing the shared defaults |
| D2 | Settings validation is a module function that raises `ValueError`; `__init__` prints and exits | Testable without the AWS session, `DefaultsLoader`, or `sys.exit` handling |
| D3 | The S3 path raises `gh_utils.DownloadSizeExceededError` too | One exception, one handler, one message (7.1). No second exception class with the same meaning |
| D4 | The download step moves into `_download_source()`, and the S3 stream into a static `_download_s3_object()` | The download failure handling (7.1 to 7.4) stays out of the extraction handler, and the streaming logic can be tested with a mock client alone |
| D5 | `_redact()` is copied from `update.py` into `create_repo.py` | 7.5 SEC needs it, `update.py` must not change (10.5), and 12.8 limits the files. A shared helper in `cli/lib/` is already a spin-off from the `update.py` dry-run spec |
| D6 | The provider lookup in `__init__` reads `repositories` only when it is an object | Otherwise a non-object `repositories` raises `AttributeError` before the limits check can print the 4.3 message (A5). The provider then defaults to `codecommit` and the limits check exits 1 |
| D7 | Control characters are matched with `[\s\x00-\x1f\x7f-\x9f]` | Same set as Unicode category `Cc` plus whitespace, without a `unicodedata` loop |
| D8 | `download_zip_from_url()` closes the response on every path | 5.7 requires it on a size error. Closing in `finally` covers that and returns the connection on other paths too, with no change the caller can see |
| D9 | The total-size message says "at least N bytes" | The check stops at the first entry that crosses the limit (3.6), so N is the running total, not the zip's full size |
| D10 | `?versionId=` with an empty value means no version | `parse_qs` drops blank values. This matches today's download of the current object for that input |
| D11 | Only the first settings problem is reported | 4.3 asks for one line. Unknown keys first, then values in the fixed key order, so the output is deterministic |

## Observations for follow-up issues

These are outside this spec and are not changed by it.

- **Unredacted source lines.** `Downloading zip from S3:` and `Downloading zip from GitHub:` print and log the source as given (kept by 6.5), as do the `Invalid S3 URL` and `Invalid source URL` errors in `_determine_source()`. The docs warning covers them.
- **`_determine_source()` accepts trailing text.** `re.match` anchors only the start, so `s3://b/k.zip-anything` is accepted. PLAN.md Section 5 notes it.
- **CodeCommit 6 MB per-file limit.** Members between 6 MB and 25 MiB pass the limits and fail at commit, after the repository exists. The existing handler deletes it (PLAN.md Section 7).
- **Duplicated helpers.** `_redact()` and the S3 access-denied sentences exist in more than one place (`update.py`, `create_repo.py`, `discover_s3_file_list()`).
- **Gap between `repository_exists()` and creation** grows by the download time. Creation still fails cleanly on a taken name.

## Requirements traceability

| Requirement | Design element | Tests |
|-------------|----------------|-------|
| 1.1 to 1.8 | `create_and_seed_repository()`, `_download_and_extract()` docstring | `test_create_repo_source_order.py`, `TestFlowUnchanged` |
| 2.1, 2.2 | Extraction handler without delete | order tests, rewritten `TestFailurePath` and cleanup tests |
| 3.1 to 3.11 | Constants, `ZipLimitExceededError`, `_check_zip_limits()`, extraction handler | `test_create_repo_zip_limits.py` |
| 4.1 to 4.6 | `_resolve_source_limits()`, `__init__()`, D1, D6, `_source_download_cap()` | `test_create_repo_source_limits_settings.py` |
| 5.1 to 5.9 | `gh_utils.py` changes, `_download_source()` | `test_gh_utils_download_cap.py`, byte-fidelity stubs |
| 6.1 to 6.5 | `parse_s3_url()`, `_download_s3_object()`, `_download_source()` | `test_create_repo_s3_download.py` |
| 7.1 to 7.5 | `_download_source()` handlers | `test_create_repo_s3_download.py`, order tests |
| 7.5 SEC (SEC-REQUIREMENTS-REQ-7-EC-532-1-1) | `_redact()` in the 7.2 and 7.3 log lines | redaction case in `test_create_repo_s3_download.py` |
| 8.1 to 8.3 | Extraction and download messages | limit, S3, and rewritten message tests |
| 9.1 to 9.3 | `_repository_description()`, both create methods | `test_create_repo_description.py` |
| 10.1 to 10.5 | Unchanged code paths listed above | existing suite |
| 11.1 to 11.10 | Testing strategy | all |
| 12.1 to 12.8 | Versioning, changelog, docs, help text | review |
| 13.1 to 13.4 | Verification | manual |
