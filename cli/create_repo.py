#!/usr/bin/env python3

VERSION = "v0.4.0/2026-12-23"
# Created by Chad Kluck with AI assistance from Amazon Q Developer
# GitHub Copilot assisted with GitHub operations and color formats of output and prompts

# Usage Information:
# create_repo.py -h

# Full Documentation:
# https://github.com/63klabs/atlantis-sam-config-scripts/

import re
import tempfile
import zipfile
import os
import argparse
import sys
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Optional, List, Dict, Union
from types import MappingProxyType
from urllib.parse import urlparse, parse_qs

import boto3
import botocore
import botocore.exceptions
import click

from lib.aws_session import AWSSessionManager, TokenRetrievalError
from lib.logger import ScriptLogger, Log, ConsoleAndLog
from lib.tools import Colorize
from lib.atlantis import FileNameListUtils, DefaultsLoader, TagUtils
from lib.gh_utils import GitHubUtils, DownloadSizeExceededError
from lib.gitops import Git

if sys.version_info[0] < 3:
    sys.stderr.write("Error: Python 3 is required\n")
    sys.exit(1)

# Initialize logger for this script
ScriptLogger.setup('create_repo')

SETTINGS_DIR = "defaults"
VALID_PROVIDERS = ['codecommit', 'github']

# Default limits for a source zip, checked against its central directory
# before anything is extracted.
SOURCE_ZIP_MAX_MEMBERS = 10_000
SOURCE_ZIP_MAX_MEMBER_BYTES = 25 * 1024 * 1024
SOURCE_ZIP_MAX_TOTAL_BYTES = 250 * 1024 * 1024
# Extra bytes allowed on the download beyond the total uncompressed limit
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

# The redaction helpers below are a deliberate copy of the ones in
# cli/update.py. Moving them to cli/lib/ would change update.py and every
# file that imports them, which is out of scope for this change. Keep the
# patterns in step with update.py if either copy changes.
REDACTED_TEXT = "***"

# scheme://user:password@host -> scheme://***@host
_URL_USERINFO_PATTERN = re.compile(r"(?P<scheme>\b[a-zA-Z][a-zA-Z0-9+.\-]*://)[^/\s@]+@")

# ?X-Amz-Signature=..., &access_token=..., &api_key=... -> value replaced
_SENSITIVE_QUERY_PATTERN = re.compile(
    r"(?P<key>[?&][^=&\s]*(?:token|signature|secret|password|credential|auth|key)[^=&\s]*=)"
    r"[^&\s'\"]+",
    re.IGNORECASE,
)

# AWS access key IDs, GitHub tokens, and bearer tokens
_TOKEN_PATTERN = re.compile(
    r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"
    r"|\bgh[pousr]_[A-Za-z0-9]{20,}\b"
    r"|\bgithub_pat_[A-Za-z0-9_]{20,}\b"
    r"|(?<=\bBearer )[A-Za-z0-9._~+/=\-]+",
    re.IGNORECASE,
)


def _redact(text: str) -> str:
    """Remove credentials, tokens, and credential-bearing URL parts from text.

    Args:
        text: A message, traceback, or argument list that may contain secrets.

    Returns:
        The text with URL user info, sensitive query parameter values, AWS
        access key IDs, GitHub tokens, and bearer tokens replaced by
        ``REDACTED_TEXT``. Text without such values is returned unchanged.

    Example:
        >>> _redact("Not Found for url: https://u:p@github.com/o/r.zip?token=abc")
        'Not Found for url: https://***@github.com/o/r.zip?token=***'
    """
    text = _URL_USERINFO_PATTERN.sub(rf"\g<scheme>{REDACTED_TEXT}@", text)
    text = _SENSITIVE_QUERY_PATTERN.sub(rf"\g<key>{REDACTED_TEXT}", text)
    return _TOKEN_PATTERN.sub(REDACTED_TEXT, text)


def should_merge_test(source: Optional[str], skip_test_merge: bool) -> bool:
    """Decide whether the dev->test merge should be attempted.

    Pure, side-effect-free predicate encoding the gating rule used by
    ``RepositoryCreator.create_and_seed_repository``: the merge is attempted
    only when a Source was resolved (truthy) AND the opt-out flag is not set.
    When no Source is resolved, no merge is attempted regardless of the flag.

    Args:
        source (Optional[str]): The resolved seed source (e.g. an S3 or
            GitHub URI). Falsy values (``None`` or empty string) mean no
            Source was resolved.
        skip_test_merge (bool): The ``--skip-test-merge`` opt-out flag. When
            ``True`` the merge is suppressed.

    Returns:
        bool: ``True`` if and only if ``source`` is truthy and
            ``skip_test_merge`` is ``False``; otherwise ``False``.

    Example:
        >>> should_merge_test("s3://bucket/app.zip", False)
        True
        >>> should_merge_test("s3://bucket/app.zip", True)
        False
        >>> should_merge_test(None, False)
        False
        >>> should_merge_test("", False)
        False
    """
    return bool(source) and not skip_test_merge


def _to_codecommit_path(relative_path: str, sep: Optional[str] = None,
                        altsep: Optional[str] = None) -> str:
    """Normalize a relative file path to the ``/`` separator CodeCommit expects.

    CodeCommit ``CreateCommit`` treats only ``/`` as a path separator. On
    Windows ``os.path.relpath`` returns ``\\``-separated paths, which would be
    stored as literal backslashes in a file name at the repository root. This
    function replaces the platform separator (and the alternate separator,
    when it is not already ``/``) with ``/``. When the platform separator is
    already ``/`` the input is returned unchanged, so a POSIX file name that
    happens to contain a backslash is not rewritten.

    Args:
        relative_path (str): Path relative to the seed root, in the host's
            native form.
        sep (Optional[str]): Platform separator to replace. Defaults to
            ``os.sep`` when ``None``. Tests pass ``'\\\\'`` to exercise the
            Windows case on any host.
        altsep (Optional[str]): Alternate separator to replace. Defaults to
            ``os.altsep`` when ``None``.

    Returns:
        str: ``relative_path`` with ``sep`` and ``altsep`` replaced by ``/``.

    Example:
        >>> _to_codecommit_path('.github\\\\workflows\\\\deploy.yml', sep='\\\\')
        '.github/workflows/deploy.yml'
        >>> _to_codecommit_path('README.md', sep='\\\\')
        'README.md'
    """
    sep = os.sep if sep is None else sep
    altsep = os.altsep if altsep is None else altsep
    normalized = relative_path
    for separator in (sep, altsep):
        if separator and separator != '/':
            normalized = normalized.replace(separator, '/')
    return normalized


class UnsafeZipMemberError(ValueError):
    """Raised when a zip member would be extracted outside the extraction directory.

    The message already holds the member name in escaped form, so it is safe to
    print or log as is.

    Example:
        >>> raise UnsafeZipMemberError("zip member '../x' resolves outside the extraction directory")
        Traceback (most recent call last):
        ...
        UnsafeZipMemberError: zip member '../x' resolves outside the extraction directory
    """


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


def _resolve_source_limits(settings: Dict) -> Dict[str, int]:
    """Validate ``repositories.source_limits`` and return the effective limits.

    Missing settings use the defaults in ``DEFAULT_SOURCE_LIMITS``. A partial
    override keeps the defaults for the keys it leaves out. There is no upper
    bound. Only the first problem is reported: unknown keys first (in the
    object's key order), then bad values in ``DEFAULT_SOURCE_LIMITS`` order.
    The message never echoes the bad value.

    Args:
        settings (Dict): The loaded settings (``defaults/settings.json``).

    Returns:
        Dict[str, int]: A new dict with the keys ``max_members``,
            ``max_member_bytes``, and ``max_total_bytes``.
            ``DEFAULT_SOURCE_LIMITS`` is not changed.

    Raises:
        ValueError: When ``repositories`` or ``repositories.source_limits`` is
            not an object, when ``source_limits`` has an unknown key, or when
            a value is a ``bool``, not an ``int``, or 0 or less. The message
            is one line, ready to print.

    Example:
        >>> _resolve_source_limits({})["max_members"]
        10000
        >>> limits = _resolve_source_limits(
        ...     {"repositories": {"source_limits": {"max_members": 20000}}})
        >>> limits["max_members"], limits["max_member_bytes"]
        (20000, 26214400)
        >>> _resolve_source_limits(
        ...     {"repositories": {"source_limits": {"max_members": 0}}})
        Traceback (most recent call last):
        ...
        ValueError: Invalid setting repositories.source_limits.max_members: must be a whole number greater than 0
    """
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
        # bool is a subclass of int, so it must be rejected first
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(
                f"Invalid setting {SOURCE_LIMITS_SETTING}.{key}: "
                f"must be a whole number greater than 0"
            )
        limits[key] = value
    return limits


class RepositoryCreator:

    # Replaced per instance in __init__. The class value lets instances
    # built without __init__ use the defaults.
    source_limits = DEFAULT_SOURCE_LIMITS

    def __init__(self, repo_name: str, source: Optional[str] = None, region:  Optional[str] = None, profile: Optional[str] = None, prefix: Optional[str] = None, provider: Optional[str] = None, no_browser: Optional[bool] = False, skip_test_merge: Optional[bool] = False, cleanup_on_failure: Optional[bool] = False) -> None:
        self.repo_name = repo_name
        self.region = region
        self.profile = profile
        self.prefix = prefix
        self.provider = provider
        self.tags = {}

        # Opt-out flag from --skip-test-merge; when True the dev->test merge is skipped
        self.skip_test_merge = skip_test_merge
        # Flag from --cleanup-on-failure; when True a failed GitHub seed auto-deletes the repository (no prompt)
        self.cleanup_on_failure = cleanup_on_failure
        # Reused local clone from GitHub seeding (None for CodeCommit)
        self._github_clone_dir = None
        # Set True only after a successful dev->test merge; gates the follow-up hint
        self.test_branch_updated = False
        # Set True once a CodeCommit delete was attempted, so a failure is reported once and never retried
        self._codecommit_delete_attempted = False

        self.source_type = None
        self.source = None
        self.set_source(source)
        
        self.aws_session = AWSSessionManager(self.profile, self.region, no_browser)
        self.s3_client = self.aws_session.get_client('s3', self.region)
        self.codecommit_client = self.aws_session.get_client('codecommit', self.region)
        # self.s3_client_anonymous = self.aws_session.get_client('s3', config=botocore.client.Config(signature_version=botocore.UNSIGNED))
        self.s3_client_anonymous = boto3.client('s3', config=botocore.client.Config(signature_version=botocore.UNSIGNED))


        config_loader = DefaultsLoader(
            settings_dir=self.get_settings_dir(),
            prefix=self.prefix,
            project_id=None,
            infra_type=None
        )

        self.clone_url_ssh = None
        self.clone_url_https = None

        self.settings = config_loader.load_settings()
        self.defaults = config_loader.load_defaults()

        # A non-object "repositories" setting must not raise AttributeError here;
        # _resolve_source_limits() below reports it by name.
        repositories = self.settings.get('repositories', {})
        default_provider = repositories.get('provider', 'codecommit') if isinstance(repositories, dict) else 'codecommit'
        self.provider = provider if provider else default_provider
        if self.provider not in VALID_PROVIDERS:
            click.echo(Colorize.error(f"Invalid provider: {self.provider}. Valid providers are: {', '.join(VALID_PROVIDERS)}"))
            Log.error(f"Error: Invalid provider: {self.provider}. Valid providers are: {', '.join(VALID_PROVIDERS)}")
            sys.exit(1)

        # Validate repositories.source_limits on every run, before any download or repository call
        try:
            self.source_limits = _resolve_source_limits(self.settings)
        except ValueError as e:
            click.echo(Colorize.error(str(e)))
            Log.error(str(e))
            sys.exit(1)

        if self.provider == 'github':
            # Make sure GitHub CLI is installed
            if not GitHubUtils.is_installed():
                msg = "GitHub CLI is not installed. Please install it and try again."
                click.echo(Colorize.error(msg))
                Log.error(msg)
                sys.exit(1)
            # Make sure GitHub CLI is authenticated
            if not GitHubUtils.is_authenticated():
                msg = "GitHub CLI is not authenticated. Please authenticate using 'gh auth login' and try again."
                click.echo(Colorize.error(msg))
                Log.error(msg)
                sys.exit(1)
            # Make sure repository name is valid for GitHub owner/repo format
            if not re.match(r'^[a-zA-Z0-9](?:-?[a-zA-Z0-9]){0,38}/[a-zA-Z0-9._-]{1,100}$', self.repo_name):
                msg = "Invalid repository name for GitHub. Must be in owner/repo format: owner (1-39 chars), repo (1-100 chars), allowed: a-z, A-Z, 0-9, -, _, ."
                click.echo(Colorize.error(msg))
                Log.error(msg)
                sys.exit(1)

    # -------------------------------------------------------------------------
    # - Utility
    # -------------------------------------------------------------------------

    def parse_s3_url(self, s3_uri: str) -> tuple[str, str, Optional[str]]:
        """Parse an S3 URL into bucket, key, and optional version ID.

        The version ID is the first ``versionId`` query value, parsed with
        ``urllib.parse.parse_qs``. Other query parameters are ignored. A blank
        ``versionId`` is dropped by ``parse_qs`` and gives ``None``.

        Args:
            s3_uri: S3 URL, either ``s3://bucket/key.zip`` or
                ``s3://bucket/key.zip?versionId=<id>``.

        Returns:
            Tuple of ``(bucket, key, version_id)``. ``version_id`` is ``None``
            when the URL has no ``versionId``.

        Raises:
            SystemExit: With status 1 when the URL does not start with
                ``s3://``. The error is printed and logged first.

        Example:
            >>> creator.parse_s3_url('s3://my-bucket/starters/app.zip')
            ('my-bucket', 'starters/app.zip', None)
            >>> creator.parse_s3_url('s3://my-bucket/starters/app.zip?versionId=abc123')
            ('my-bucket', 'starters/app.zip', 'abc123')
        """
        try:
            parsed = urlparse(s3_uri)
            if parsed.scheme != 's3':
                raise ValueError("URL must be an S3 URL starting with 's3://'")
            version_ids = parse_qs(parsed.query).get('versionId')
            version_id = version_ids[0] if version_ids else None
            return parsed.netloc, parsed.path.lstrip('/'), version_id
        except ValueError as e:
            click.echo(Colorize.error(f"Error parsing S3 URL: {str(e)}"))
            Log.error(f"Error: {str(e)}")
            sys.exit(1)

    def _determine_source(self, source: Optional[str]) -> tuple[str, str]:
        """Determine the source type and return the source URL and type"""
        if source is None:
            return None, None

        # Check if the source is a valid S3 URL, ends with .zip or ?versionId=
        if source.startswith('s3://'):

            if re.match(r's3:\/\/.+\/.+\.zip(\?versionId=.+)?', source):
                return source, 's3'
            else:
                click.echo(Colorize.error(f"Invalid S3 URL: {source}"))
                Log.error(f"Error: Invalid S3 URL: {source}")
                sys.exit(1)
        
        # If it is from GitHub and it ends with .zip, we assume it's a zip file
        elif re.match(r'https?:\/\/(www\.)?github\.com\/.+\/.+\.zip', source):
            # We need to determine the zip URL
            return source, 'github'

        # Check if the source is a valid GitHub release URL
        elif re.match(r'https?:\/\/(www\.)?github\.com\/.+\/.+\/(releases(\/tag)?|tags)(\/.*)?', source):
            # We need to determine the zip URL
            # To clean the URL we will break down to the base repository URL and then add the release path (either latest or specific tag)
            result = GitHubUtils.parse_repo_info_from_url(source)
            owner = result['owner']
            repo = result['repo']
            tag = result['tag']
            
            if tag == None:
                tag = GitHubUtils.get_latest_release(owner, repo)

            source = f"https://github.com/{owner}/{repo}/archive/refs/tags/{tag}.zip"

            return source, 'github'
        
        # Check if the source is a valid GitHub Repository URL
        elif re.match(r'https?:\/\/(www\.)?github\.com\/.+\/.+(\/\.*)*?', source):
            # Convert URL from https://github.com/owner/repo to https://github.com/owner/repo/archive/refs/heads/main.zip

            result = GitHubUtils.parse_repo_info_from_url(source)
            owner = result['owner']
            repo = result['repo']

            source = f"https://github.com/{owner}/{repo}/archive/refs/heads/main.zip"

            return source, 'github'

        else:
            click.echo(Colorize.error(f"Invalid source URL: {source}"))
            Log.error(f"Error: Invalid source URL: {source}")
            sys.exit(1)

    # -------------------------------------------------------------------------
    # - Create and Seed Repository
    # -------------------------------------------------------------------------

    def create_and_seed_repository(self):
        """Prepare the source, create the repository, and seed it.

        Order of steps:

        1. With a source, download and extract it first, before any
           repository exists (``_download_and_extract()``).
        2. Create the repository (``_create_repository()``).
        3. Create the ``dev`` and ``test`` branches
           (``_create_dev_test_branches()``).
        4. With a source, seed the repository from the extracted directory
           (``_seed_repository()``), then merge ``dev`` into ``test`` or print
           the ``--skip-test-merge`` notice.

        Without a source, only steps 2 and 3 run.

        Which failures offer cleanup:

        - A failure in step 1 prints its own error and exits 1. No repository
          exists, so no cleanup is offered and no repository is deleted.
        - A failure in step 2 means this run did not create the repository,
          so no cleanup is offered.
        - A failure in step 3 or 4 on GitHub goes through
          ``_handle_github_seeding_failure()`` once (a prompt, or automatic
          deletion with ``--cleanup-on-failure``). On CodeCommit each of those
          steps keeps its own delete-on-failure logic.
        - ``KeyboardInterrupt`` and other ``BaseException`` types offer no
          cleanup, but the GitHub seed clone is still removed.

        Temp directory ownership:

        - ``_download_and_extract()`` removes its directory if it fails and
          hands it to this method on success.
        - ``_seed_repository_*`` remove the extracted directory in their
          ``finally``.
        - The ``finally`` in this method removes it on every other path, for
          example when step 2 or 3 fails. A second removal is harmless.
        - The GitHub seed clone (``self._github_clone_dir``) must survive
          seeding so the merge can reuse it. It is removed after the merge
          step on success, and on failure after the cleanup handler has run.

        Raises:
            SystemExit: With status 1 when any step fails. Inner steps print
                their own errors, and the exit is re-raised unchanged.

        Example:
            >>> creator = RepositoryCreator(args)  # doctest: +SKIP
            >>> creator.create_and_seed_repository()  # doctest: +SKIP
        """
        temp_dir = None
        if self.source:
            # Preparation. No repository exists yet, so a failure here prints its
            # own message and exits 1 without any repository cleanup.
            # _download_and_extract removes its directory on failure and hands it
            # over on success.
            temp_dir = self._download_and_extract()

        try:
            # Create repository
            # If this fails, the repository was not created by this run, so no cleanup is offered.
            self._create_repository()

            # From here until seeding completes, steps run against a repository this
            # run just created. On GitHub, any failure here (branch structure,
            # seeding) goes through one cleanup handler. Inner steps report their own
            # error and call sys.exit(1), so SystemExit is caught here too and then
            # re-raised unchanged to keep the exit code and messages. CodeCommit is
            # not affected: each of its steps keeps its own delete-on-failure logic.
            #
            # Temp directory ownership:
            # - _download_and_extract removes its own directory if it fails and hands
            #   it to this method on success.
            # - _seed_repository_* removes the extracted directory in their ``finally``.
            # - The outer ``finally`` below removes it on every other path.
            # - The GitHub seed clone (self._github_clone_dir) must survive seeding so
            #   the merge can reuse it. It is removed after the merge step on success,
            #   and here on failure, after the cleanup prompt/handler has run.
            try:
                # Create branch structure
                self._create_dev_test_branches()

                if (self.source):
                    # Seed repository with initial commit
                    self._seed_repository(temp_dir)
            except (Exception, SystemExit) as e:
                try:
                    is_failure = not (isinstance(e, SystemExit) and e.code in (None, 0))
                    if self.provider == 'github' and is_failure:
                        self._handle_github_seeding_failure()
                finally:
                    self._cleanup_github_clone()
                raise
            except BaseException:
                # e.g. KeyboardInterrupt: no cleanup prompt, but do not leak the seed clone
                self._cleanup_github_clone()
                raise

            if (self.source):
                # After seeding, merge dev -> test so a test pipeline can be created immediately
                try:
                    if self.skip_test_merge:
                        self._skip_test_merge_notice()
                    else:
                        self._merge_dev_to_test()
                finally:
                    self._cleanup_github_clone()
        finally:
            # _seed_repository_* already removed the directory on the seeding path.
            # _remove_temp_dir ignores a missing directory and None.
            self._remove_temp_dir(temp_dir)


    def _create_repository(self):
        # Create the repository based on the provider
        if self.provider == 'codecommit':
            self._create_repository_codecommit()
        elif self.provider == 'github':
            self._create_repository_github()

    def _create_dev_test_branches(self):
        if self.provider == 'codecommit':
            self._create_dev_test_branches_codecommit()
        elif self.provider == 'github':
            self._create_dev_test_branches_github()

    def _seed_repository(self, temp_dir: str):
        if self.provider == 'codecommit':
            self._seed_repository_codecommit(temp_dir)
        elif self.provider == 'github':
            self._seed_repository_github(temp_dir)

    def _merge_dev_to_test(self):
        """Merge the seeded 'dev' branch into 'test' (best-effort, non-fatal)."""
        if self.provider == 'codecommit':
            self._merge_dev_to_test_codecommit()
        elif self.provider == 'github':
            self._merge_dev_to_test_github()

    def _merge_dev_to_test_codecommit(self):
        """Fast-forward merge the 'dev' branch into 'test' on CodeCommit.

        Performs a server-side fast-forward merge so no local clone is
        required. On success, sets ``self.test_branch_updated`` to ``True``
        so the follow-up hint can be displayed. Any error is treated as a
        non-fatal merge failure and routed to ``_handle_merge_failure`` (the
        repository and its seeded 'dev' branch are left intact).

        Raises:
            None: Exceptions from the CodeCommit merge operation are caught
                and handled non-fatally via ``_handle_merge_failure``.

        Example:
            >>> creator._merge_dev_to_test_codecommit()
        """
        try:
            click.echo(Colorize.output("Merging dev into test (fast-forward)"))
            Log.info("Merging dev into test on CodeCommit via fast-forward")

            self.codecommit_client.merge_branches_by_fast_forward(
                repositoryName=self.repo_name,
                sourceCommitSpecifier='dev',
                destinationCommitSpecifier='test',
                targetBranch='test'
            )

            self.test_branch_updated = True
            click.echo(Colorize.success("Successfully merged dev into test"))
            Log.info("Successfully merged dev into test")
        except Exception as e:
            self._handle_merge_failure(e)

    def _merge_dev_to_test_github(self):
        """Fast-forward merge the 'dev' branch into 'test' on GitHub.

        Reuses the local clone created during GitHub seeding
        (``self._github_clone_dir``) rather than creating an additional
        clone, so the merge inherits the branches and commit author identity
        already configured on that clone. On success, sets
        ``self.test_branch_updated`` to ``True`` so the follow-up hint can be
        displayed. Any error (including a missing or invalid seed clone
        directory) is treated as a non-fatal merge failure and routed to
        ``_handle_merge_failure`` (the repository and its seeded 'dev' branch
        are left intact).

        Raises:
            None: Exceptions from the GitHub merge operation are caught and
                handled non-fatally via ``_handle_merge_failure``.

        Example:
            >>> creator._merge_dev_to_test_github()
        """
        try:
            click.echo(Colorize.output("Merging dev into test (fast-forward)"))
            Log.info("Merging dev into test on GitHub via fast-forward")

            if not self._github_clone_dir or not os.path.isdir(self._github_clone_dir):
                raise RuntimeError("Seed clone directory is unavailable for merge")

            GitHubUtils.merge_branches_fast_forward(
                self._github_clone_dir,
                source_branch='dev',
                dest_branch='test'
            )

            self.test_branch_updated = True
            click.echo(Colorize.success("Successfully merged dev into test"))
            Log.info("Successfully merged dev into test")
        except Exception as e:
            self._handle_merge_failure(e)

    def _repository_description(self) -> str:
        """Build the description text for a newly created repository.

        The text is `Repository seeded from <source>` when a source is set
        and `Repository created by create_repo.py` otherwise. The source
        comes from the command line, so every run of whitespace or control
        characters (Unicode category Cc) is replaced by one space and the
        result is stripped. A result longer than
        `REPOSITORY_DESCRIPTION_MAX_LENGTH` is cut to its first 197
        characters followed by `...`.

        Returns:
            The description, at most `REPOSITORY_DESCRIPTION_MAX_LENGTH`
            characters long.

        Example:
            >>> creator = RepositoryCreator.__new__(RepositoryCreator)
            >>> creator.source = "s3://bucket/starter.zip"
            >>> creator._repository_description()
            'Repository seeded from s3://bucket/starter.zip'
            >>> creator.source = None
            >>> creator._repository_description()
            'Repository created by create_repo.py'
        """
        if self.source:
            description = f"Repository seeded from {self.source}"
        else:
            description = "Repository created by create_repo.py"
        # [\x00-\x1f\x7f-\x9f] is exactly Unicode category Cc
        description = re.sub(r'[\s\x00-\x1f\x7f-\x9f]+', ' ', description).strip()
        if len(description) > REPOSITORY_DESCRIPTION_MAX_LENGTH:
            description = description[:REPOSITORY_DESCRIPTION_MAX_LENGTH - 3] + '...'
        return description

    def _create_repository_codecommit(self):
        try:
            click.echo(Colorize.output_with_value("Creating CodeCommit repository:", self.repo_name))
            Log.info(f"Creating CodeCommit repository: {self.repo_name}")
            response = self.codecommit_client.create_repository(
                repositoryName=self.repo_name,
                repositoryDescription=self._repository_description(),
                tags=self.tags
            )
            click.echo(Colorize.output_with_value("CodeCommit Repository created:", response['repositoryMetadata']['cloneUrlHttp']))
            Log.info(f"CodeCommit Repository created: {response['repositoryMetadata']['cloneUrlHttp']}")
        except self.codecommit_client.exceptions.RepositoryNameExistsException:
            click.echo(Colorize.error(f"CodeCommit Repository {self.repo_name} already exists"))
            Log.error(f"Error: CodeCommit Repository {self.repo_name} already exists")
            sys.exit(1)
        except Exception as e:
            click.echo(Colorize.error(f"Error creating CodeCommit repository: {str(e)}"))
            Log.error(f"Error creating CodeCommit repository: {str(e)}")
            sys.exit(1)

    def _create_repository_github(self):
        try:
            click.echo(Colorize.output_with_value("Creating GitHub repository:", self.repo_name))
            Log.info(f"Creating GitHub repository: {self.repo_name}")

            # Create repository
            success = GitHubUtils.create_repo(self.repo_name, True, self._repository_description())

            response = {}

            if success:
                response = self.get_repository()
                click.echo(Colorize.output_with_value("GitHub Repository created:", response['repositoryMetadata']['url']))
                Log.info(f"GitHub Repository created: {response['repositoryMetadata']['url']}")
            else:
                # No exception was raised here, so there is no ``e`` to report
                failure_reason = "GitHub CLI did not report success when creating the repository"
                click.echo(Colorize.error(f"Error creating GitHub repository: {failure_reason}"))
                Log.error(f"Error creating GitHub repository: {failure_reason}")
                sys.exit(1)
            
            return response
        
        except Exception as e:
            click.echo(Colorize.error(f"Error creating GitHub repository: {str(e)}"))
            Log.error(f"Error creating GitHub repository: {str(e)}")
            sys.exit(1)
    
    def _create_init_readme(self):
                    # Create README.md content for main branch
        readme_content = "# Hello, World\n"
        readme_content += "\nThe main and test branches are intentionally left blank except for this file.\n\nCheck out the dev branch to get started.\n"

        if self.source:
            readme_content += "\nThe dev branch of this repository was seeded from the following S3 location:\n"
            readme_content += f"{self.source}\n"
        
        # Add clone info
        try:
            clone_urls = self.get_clone_urls()
            readme_content += f"\nClone URL (HTTPS): {clone_urls.get('https', '')}\n"
            readme_content += f"\nClone URL (SSH): {clone_urls.get('ssh', '')}\n"
        except Exception as e:
            Log.error(f"Error getting repository clone urls: {str(e)}")

        # Create initial commit on main branch with README
        click.echo(Colorize.output("Creating initial README.md on main branch"))
        Log.info("Creating initial README.md on main branch")

        return readme_content


    def _create_dev_test_branches_codecommit(self):
        try:

            readme_content = self._create_init_readme()

            try:
                # Try to get main branch info
                branch_info = self.codecommit_client.get_branch(
                    repositoryName=self.repo_name,
                    branchName='main'
                )
                parent_commit_id = branch_info['branch']['commitId']

                # Create commit with README on existing main branch
                main_commit = self.codecommit_client.create_commit(
                    repositoryName=self.repo_name,
                    branchName='main',
                    parentCommitId=parent_commit_id,
                    putFiles=[{
                        'filePath': 'README.md',
                        'fileContent': readme_content,
                        'fileMode': 'NORMAL'
                    }],
                    authorName=self.get_init_commit_author(),
                    email=self.get_init_commit_email(),
                    commitMessage='Initial README.md commit'
                )
            except self.codecommit_client.exceptions.BranchDoesNotExistException:
                Log.warning("Using secondary option to crate initial commit")
                # Create initial commit with README if main branch doesn't exist
                main_commit = self.codecommit_client.create_commit(
                    repositoryName=self.repo_name,
                    branchName='main',
                    putFiles=[{
                        'filePath': 'README.md',
                        'fileContent': readme_content,
                        'fileMode': 'NORMAL'
                    }],
                    authorName=self.get_init_commit_author(),
                    email=self.get_init_commit_email(),
                    commitMessage='Initial README.md commit'
                )
            
            main_commit_id = main_commit['commitId']
            
            # Create test branch from main
            click.echo(Colorize.output("Creating test branch from main"))
            Log.info("Creating test branch from main")
            self.codecommit_client.create_branch(
                repositoryName=self.repo_name,
                branchName='test',
                commitId=main_commit_id
            )
            
            # Create dev branch from test
            click.echo(Colorize.output("Creating dev branch from test"))
            Log.info("Creating dev branch from test")
            self.codecommit_client.create_branch(
                repositoryName=self.repo_name,
                branchName='dev',
                commitId=main_commit_id
            )
            
            click.echo(Colorize.output("Successfully created branch structure"))
            Log.info("Successfully created branch structure")
            
        except Exception as e:
            click.echo(Colorize.error(f"Error creating branch structure. Check logs for more information."))
            Log.error(f"Error creating branch structure: {str(e)}")
            self._delete_codecommit_repository()
            sys.exit(1)

    def _create_dev_test_branches_github(self):
        try:
            readme_content = self._create_init_readme()
            author = self.get_init_commit_author()
            email = self.get_init_commit_email()
            click.echo(Colorize.output("Creating main, test, and dev branches on GitHub"))
            Log.info("Creating main, test, and dev branches on GitHub")
            GitHubUtils.create_branch_structure(self.repo_name, readme_content, author, email)
            click.echo(Colorize.output("Successfully created branch structure"))
            Log.info("Successfully created branch structure")
        except Exception as e:
            click.echo(Colorize.error("Error creating branch structure. Check logs for more information."))
            Log.error(f"Error creating branch structure: {str(e)}")
            # Optionally: delete the repo using gh CLI if you want to clean up
            sys.exit(1)


    @staticmethod
    def _remove_temp_dir(path: Optional[str]) -> None:
        """Remove a temporary directory without ever raising.

        Cleanup is best-effort and must not mask the error being handled or
        change an exit code, so any failure is logged and swallowed.

        Args:
            path (Optional[str]): Directory to remove. ``None`` or empty is a no-op.

        Example:
            >>> RepositoryCreator._remove_temp_dir("/tmp/seed-abc123")
        """
        if not path:
            return
        try:
            shutil.rmtree(path, ignore_errors=True)
        except Exception as cleanup_error:
            Log.warning(f"Could not remove temporary directory {path}: {cleanup_error}")

    @staticmethod
    def _escape_member_name(name: str, max_length: int = 200) -> str:
        """Return a zip member name that is safe to print or log.

        ``repr()`` quotes the name and escapes control characters, newlines,
        ANSI escape sequences, and non-printable Unicode such as bidirectional
        overrides. Names longer than ``max_length`` are cut and end with ``...``.

        Args:
            name (str): The member name as stored in the zip file.
            max_length (int, optional): Maximum length of the returned string,
                including quotes and the trailing ``...``. Defaults to 200.

        Returns:
            str: The escaped, quoted name, at most ``max_length`` characters.

        Example:
            >>> RepositoryCreator._escape_member_name("../x\\x1b[31m")
            "'../x\\\\x1b[31m'"
            >>> RepositoryCreator._escape_member_name("a" * 500).endswith("...")
            True
        """
        escaped = repr(name)
        if len(escaped) > max_length:
            escaped = escaped[:max_length - 3] + '...'
        return escaped

    @staticmethod
    def _resolve_member_path(base_dir, relative_name: str, member_name: Optional[str] = None) -> Path:
        """Resolve a member's output path and require it to stay inside ``base_dir``.

        Both paths are resolved before comparing, so ``..`` segments, absolute
        names, and sibling directories that share a name prefix with
        ``base_dir`` are detected. A name that resolves to ``base_dir`` itself is
        not treated as an escape. The returned path is the one to write to, so
        the path that was checked is the path that is used.

        Args:
            base_dir (Union[str, os.PathLike]): The extraction directory.
            relative_name (str): The member's name relative to ``base_dir``.
            member_name (Optional[str]): The original zip member name to show in
                the error. Defaults to ``relative_name``.

        Returns:
            Path: The resolved output path, ``base_dir`` or inside it.

        Raises:
            UnsafeZipMemberError: If the resolved path is outside ``base_dir``.

        Example:
            >>> RepositoryCreator._resolve_member_path("/tmp/seed", "src/app.py")
            PosixPath('/tmp/seed/src/app.py')
            >>> RepositoryCreator._resolve_member_path("/tmp/seed", "../x")
            Traceback (most recent call last):
            ...
            UnsafeZipMemberError: zip member '../x' resolves outside the extraction directory
        """
        base = Path(base_dir).resolve()
        target = (base / relative_name).resolve()
        if not target.is_relative_to(base):
            shown = member_name if member_name is not None else relative_name
            raise UnsafeZipMemberError(
                f"zip member {RepositoryCreator._escape_member_name(shown)} "
                f"resolves outside the extraction directory"
            )
        return target

    @staticmethod
    def _download_s3_object(s3_client, bucket: str, key: str, version_id: Optional[str],
                            zip_path: str, max_bytes: int) -> None:
        """Stream an S3 object to a file and stop when it exceeds a size cap.

        ``get_object`` is used instead of the managed transfer helper so the
        size can be checked while the body streams. ``VersionId`` is sent only when
        ``version_id`` is not ``None``. An oversized ``ContentLength`` fails
        before the body is read and before ``zip_path`` is created. The chunk
        that would push the byte count over ``max_bytes`` is not written, and a
        body of exactly ``max_bytes`` succeeds. The body is always closed.

        Args:
            s3_client: A boto3 S3 client (authenticated or anonymous).
            bucket (str): The S3 bucket name.
            key (str): The S3 object key.
            version_id (Optional[str]): The object version to download, or
                ``None`` for the current version.
            zip_path (str): Path of the file to write.
            max_bytes (int): Maximum number of bytes to accept.

        Returns:
            None

        Raises:
            DownloadSizeExceededError: If the object is larger than ``max_bytes``.
            botocore.exceptions.ClientError: If S3 rejects the request.
            OSError: If ``zip_path`` cannot be written.

        Example:
            >>> RepositoryCreator._download_s3_object(
            ...     s3_client, 'starters', 'apps/web.zip', None,
            ...     '/tmp/seed/source.zip', 278921216)
        """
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

    @staticmethod
    def _s3_access_denied_sentence(bucket: str, is_public: bool) -> str:
        """Return the sentence that explains an S3 access denied error.

        The wording depends on whether the anonymous or the authenticated
        client made the request.

        Args:
            bucket (str): The S3 bucket name.
            is_public (bool): True if the bucket is accessed anonymously.

        Returns:
            str: The anonymous-access or authenticated-access sentence.

        Example:
            >>> RepositoryCreator._s3_access_denied_sentence('starters', True)
            "Access denied when using anonymous access for bucket 'starters'. The bucket may not be public or may require authentication."
        """
        if is_public:
            return (f"Access denied when using anonymous access for bucket '{bucket}'. "
                    f"The bucket may not be public or may require authentication.")
        return (f"Access denied when using authenticated access for bucket '{bucket}'. "
                f"Check your permissions or try using anonymous access.")

    def _source_download_cap(self) -> int:
        """Return the maximum number of bytes to download for the source zip.

        The cap is the effective ``max_total_bytes`` limit plus
        ``SOURCE_ZIP_DOWNLOAD_MARGIN_BYTES``, which leaves room for the
        compression overhead of a zip whose entries total ``max_total_bytes``.
        Both download paths and the size error message use it.

        Returns:
            int: The download cap in bytes.

        Example:
            >>> creator.source_limits = {'max_members': 10000,
            ...     'max_member_bytes': 26214400, 'max_total_bytes': 262144000}
            >>> creator._source_download_cap()
            278921216
        """
        return self.source_limits['max_total_bytes'] + SOURCE_ZIP_DOWNLOAD_MARGIN_BYTES

    def _check_zip_limits(self, zip_ref: zipfile.ZipFile) -> None:
        """Check an open zip's central directory against the effective limits.

        Only the central directory is used (``zip_ref.filelist`` and the
        declared ``file_size`` values). No member data is read. Every entry is
        counted, including directory entries, the GitHub root directory entry,
        and entries with duplicate names. The checks run in this order and stop
        at the first violation: entry count, then for each entry in order the
        member size and the running total. A value equal to a limit passes.

        Args:
            zip_ref (zipfile.ZipFile): The open zip file to check.

        Returns:
            None

        Raises:
            ZipLimitExceededError: If the entry count, a member's declared size,
                or the running total of declared sizes is greater than its limit.
                The message names the measured value, the limit, and the settings
                key that raises it. A member name in the message is escaped.

        Example:
            >>> with zipfile.ZipFile('/tmp/seed/source.zip') as zip_ref:
            ...     creator._check_zip_limits(zip_ref)
        """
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
                # The check stops at the first entry that crosses the limit, so
                # the full total can be larger than the value shown.
                raise ZipLimitExceededError(
                    f"zip entries total at least {total_bytes} bytes; the limit is "
                    f"{max_total_bytes} ({SOURCE_LIMITS_SETTING}.max_total_bytes)")

    def _download_source(self, zip_path: str) -> None:
        """Download the source zip to ``zip_path`` within the download cap.

        The S3 path downloads with ``get_object`` on the anonymous client for
        public buckets and the authenticated client otherwise, honoring a
        ``?versionId=`` in the source URL. The GitHub path uses
        ``GitHubUtils.download_zip_from_url``. Both stop at the download cap
        from ``_source_download_cap()``.

        Every failure prints one error line, logs the failure (with credentials
        redacted for client and other errors), and exits with status 1, so no
        failure falls through to opening ``zip_path``. ``KeyboardInterrupt`` and
        ``SystemExit`` raised by the download are not caught.

        Args:
            zip_path (str): Path of the file to write the zip to.

        Returns:
            None

        Raises:
            SystemExit: With status 1 if the source type is invalid, the download
                is larger than the cap, S3 returns a client error, or any other
                exception occurs while downloading.

        Example:
            >>> creator._download_source('/tmp/seed/source.zip')
            Downloading zip from S3: s3://starters/app.zip
        """
        download_cap = self._source_download_cap()
        s3_bucket = None
        s3_key = None
        s3_version_id = None
        s3_client = None
        is_public = False

        if self.source_type == 's3':
            s3_bucket, s3_key, s3_version_id = self.parse_s3_url(self.source)

            click.echo(Colorize.output_with_value("Downloading zip from S3:", self.source))
            Log.info(f"Downloading zip from S3: {self.source}")

            # Switch to anonymous client if the bucket is public
            is_public = self.is_bucket_public(s3_bucket)
            s3_client = self.s3_client_anonymous if is_public else self.s3_client

        elif self.source_type == 'github':
            click.echo(Colorize.output_with_value("Downloading zip from GitHub:", self.source))
            Log.info(f"Downloading zip from GitHub: {self.source}")

        else:
            click.echo(Colorize.error(f"Invalid source type: {self.source_type}"))
            Log.error(f"Error: Invalid source type: {self.source_type}")
            sys.exit(1)

        try:
            if self.source_type == 's3':
                self._download_s3_object(
                    s3_client, s3_bucket, s3_key, s3_version_id, zip_path, download_cap)
            else:
                GitHubUtils.download_zip_from_url(
                    self.source, zip_path, max_bytes=download_cap)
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

    def _download_and_extract(self):
        """Download the seed source and extract it into a new temporary directory.

        The caller is ``create_and_seed_repository()``, which runs this step
        before any repository exists. A failure here therefore never leaves a
        repository behind and never offers repository cleanup.

        This method owns the temporary directory until it returns. On success the
        directory is handed to the caller (which passes it to ``_seed_repository``,
        which removes it, and removes it again on every exit path). On any failure
        (exception or ``sys.exit``) the directory is removed here before the
        failure propagates.

        Returns:
            str: Path to the directory containing the extracted files.

        Example:
            >>> temp_dir = creator._download_and_extract()
        """
        temp_dir = tempfile.mkdtemp()
        is_handed_off = False
        try:
            result = self._download_and_extract_into(temp_dir)
            is_handed_off = True
            return result
        finally:
            if not is_handed_off:
                self._remove_temp_dir(temp_dir)

    def _download_and_extract_into(self, temp_dir):
        """Download the source zip into ``temp_dir`` and extract its members there.

        Runs two steps. The download step (``_download_source()``) fetches the
        zip to ``<temp_dir>/source.zip`` and exits 1 on any failure, so a failed
        download never reaches the zip open. The extraction step opens the zip,
        checks the central directory against the effective limits
        (``_check_zip_limits()``) before anything is written, then writes each
        member after the containment check.

        These exceptions in the extraction step end the run:
        ``ZipLimitExceededError`` (a limit was exceeded), ``UnsafeZipMemberError``
        (a member resolves outside ``temp_dir``), and any other ``Exception``
        (for example ``zipfile.BadZipFile``). Each prints one error line that
        ends with ``No repository was created.``, logs the failure, and exits 1.
        This method exits 1 rather than raising. No repository exists when it
        runs, so nothing is deleted. ``_download_and_extract()`` removes
        ``temp_dir`` on failure.

        Args:
            temp_dir (str): Existing empty directory to download and extract into.

        Returns:
            str: ``temp_dir``, which now holds the extracted files.

        Raises:
            SystemExit: With status 1 on any download or extraction failure.

        Example:
            >>> temp_dir = tempfile.mkdtemp()
            >>> creator._download_and_extract_into(temp_dir)  # doctest: +SKIP
            Extracted files: 12
        """
        zip_path = os.path.join(temp_dir, 'source.zip')

        # Download step. Exits 1 on failure, so a failed download never falls
        # through to opening source.zip.
        self._download_source(zip_path)

        try:
            with zipfile.ZipFile(zip_path, 'r') as zip_ref:
                # Check limits from the central directory before the GitHub
                # prefix scan and before any directory or file is created
                self._check_zip_limits(zip_ref)

                # For GitHub sources, identify the common prefix (outer directory)
                common_prefix = None
                if self.source_type == 'github':
                    for zip_info in zip_ref.filelist:
                        if zip_info.filename.endswith('/'):
                            # Skip directories for prefix detection
                            continue
                        
                        # Get the top-level directory
                        parts = zip_info.filename.split('/', 1)
                        if len(parts) > 1:
                            prefix = parts[0] + '/'
                            if common_prefix is None:
                                common_prefix = prefix
                            elif common_prefix != prefix:
                                common_prefix = None
                                break
                
                # Extract all files
                for zip_info in zip_ref.filelist:
                    relative_name = zip_info.filename

                    # For GitHub sources, handle the outer directory
                    if self.source_type == 'github':
                        # Skip the root directory entry itself
                        if common_prefix and zip_info.filename == common_prefix:
                            continue
                            
                        # Remove the common prefix if it exists
                        if common_prefix and zip_info.filename.startswith(common_prefix):
                            relative_name = zip_info.filename[len(common_prefix):]

                    # Reject names that resolve outside temp_dir before anything is created
                    output_path = self._resolve_member_path(temp_dir, relative_name, zip_info.filename)
                    
                    if zip_info.filename.endswith('/'):
                        output_path.mkdir(parents=True, exist_ok=True)
                        continue
                        
                    output_path.parent.mkdir(parents=True, exist_ok=True)
                    
                    with zip_ref.open(zip_info) as source:
                        content = source.read()
                        
                        if output_path.exists():
                            output_path.unlink()

                        # Write the member's bytes unchanged (no text decoding or
                        # newline translation, which corrupts files on Windows)
                        output_path.write_bytes(content)
                            
            os.remove(zip_path)
            
            # Log the number of extracted files
            file_count = 0
            for _, _, files in os.walk(temp_dir):
                file_count += len(files)
            Log.info(f"Extracted {file_count} files to {temp_dir}")
            click.echo(Colorize.output_with_value("Extracted files:", str(file_count)))
            
            return temp_dir
            
        except Exception as e:
            if isinstance(e, ZipLimitExceededError):
                click.echo(Colorize.error(f"Source zip exceeds a limit: {e}. No repository was created."))
                Log.error(f"Source zip exceeds a limit: {e}")
            elif isinstance(e, UnsafeZipMemberError):
                click.echo(Colorize.error(f"Unsafe source zip: {e}. No repository was created."))
                Log.error(f"Unsafe source zip rejected: {e}")
            else:
                click.echo(Colorize.error("Error in download and extract process. Check logs for more information. No repository was created."))
                Log.error(f"Error in download and extract process: {str(e)}")
            # No repository exists yet, so there is nothing to delete.
            # The temp dir is removed by _download_and_extract
            sys.exit(1)

    def _seed_collect_files(self, temp_dir: str) -> List[Dict]:
        """Collect all files in a directory as CodeCommit file dictionaries.

        Walks the directory tree and reads every file as raw bytes, so text,
        binary, and non-UTF-8 files are all passed through unchanged. Paths
        are normalized to ``/`` separators. If a file cannot be read, the
        error is logged, the CodeCommit repository is deleted (CodeCommit
        provider only), and the script exits with status 1.

        Args:
            temp_dir (str): Directory containing the files to seed.

        Returns:
            List[Dict]: One dictionary per file with the keys:
                - filePath (str): Path relative to ``temp_dir`` using ``/``.
                - fileContent (bytes): Raw file content, not decoded or
                  encoded.
                - fileMode (str): Always ``'NORMAL'``.

        Example:
            Illustrative only. The example needs a live RepositoryCreator
            instance, so it is skipped when run as a doctest.

            >>> files = self._seed_collect_files('/tmp/seed')  # doctest: +SKIP
            >>> files[0]['filePath']  # doctest: +SKIP
            'src/app.py'
            >>> isinstance(files[0]['fileContent'], bytes)  # doctest: +SKIP
            True
        """
        all_files = []
        for root, _, files in os.walk(temp_dir):
            for file in files:
                full_path = os.path.join(root, file)
                relative_path = _to_codecommit_path(os.path.relpath(full_path, temp_dir))
                
                try:
                    with open(full_path, 'rb') as f:
                        file_content = f.read()

                    all_files.append({
                        'filePath': relative_path,
                        'fileContent': file_content,
                        'fileMode': 'NORMAL'
                    })
                except Exception as e:
                    click.echo(Colorize.error(f"Error processing file {relative_path}"))
                    Log.error(f"Error processing file {relative_path}: {str(e)}")
                    if self.provider == 'codecommit':
                        self._delete_codecommit_repository()
                    # GitHub: cleanup is offered once by create_and_seed_repository
                    sys.exit(1)

        return all_files

    def _seed_repository_codecommit(self, temp_dir):
        try:
            # Collect all files to be processed
            all_files = self._seed_collect_files(temp_dir)

            # Process files in batches of 100
            batch_size = 100
            total_files = len(all_files)
            processed_files = 0
            seed_branch = "dev"

            click.echo(Colorize.output(f"Seeding repository with {total_files} files"))
            Log.info(f"Creating initial commit with {total_files} files")

            # Get the initial parent commit ID
            try:
                branch_info = self.codecommit_client.get_branch(
                    repositoryName=self.repo_name,
                    branchName=seed_branch
                )
                parent_commit_id = branch_info['branch']['commitId']
            except self.codecommit_client.exceptions.BranchDoesNotExistException:
                parent_commit_id = None

            # Process files in batches
            while processed_files < total_files:
                start_idx = processed_files
                end_idx = min(processed_files + batch_size, total_files)
                current_batch = all_files[start_idx:end_idx]
                
                click.echo(Colorize.output(f"Processing files {start_idx + 1} to {end_idx} of {total_files}"))
                Log.info(f"Processing batch of {len(current_batch)} files")

                try:
                    commit_response = self.codecommit_client.create_commit(
                        repositoryName=self.repo_name,
                        branchName=seed_branch,
                        parentCommitId=parent_commit_id if parent_commit_id else None,
                        putFiles=current_batch,
                        authorName=self.get_init_commit_author(),
                        email=self.get_init_commit_email(),
                        commitMessage=f'Seeding repository (batch {start_idx + 1}-{end_idx} of {total_files} files)'
                    )
                    
                    # Update parent commit ID for the next batch
                    parent_commit_id = commit_response['commitId']
                    processed_files = end_idx
                    
                    click.echo(Colorize.success(f"Successfully committed batch {start_idx + 1}-{end_idx}"))
                    Log.info(f"Successfully committed batch {start_idx + 1}-{end_idx}")
                    
                except Exception as e:
                    click.echo(Colorize.error(f"Error creating commit for batch {start_idx + 1}-{end_idx}"))
                    Log.error(f"Error creating commit: {str(e)}")
                    self._delete_codecommit_repository()
                    sys.exit(1)

            Log.info(f"Repository {self.repo_name} seeded successfully!")
            Log.info(f"Total files processed: {processed_files}")
            click.echo(Colorize.success(f"Repository {self.repo_name} seeded successfully!"))
            click.echo(Colorize.output_with_value("Total files processed:", str(processed_files)))
            
        except Exception as e:
            click.echo(Colorize.error(f"Error in seeding process. Check logs for more information."))
            Log.error(f"Error in seeding process: {str(e)}")
            self._delete_codecommit_repository()
            sys.exit(1)
        finally:
            self._remove_temp_dir(temp_dir)

    def _seed_repository_github(self, temp_dir):
        try:
            # Collect all files to be processed
            all_files = self._seed_collect_files(temp_dir)

            total_files = len(all_files)
            seed_branch = "dev"

            click.echo(Colorize.output(f"Seeding repository with {total_files} files"))
            Log.info(f"Creating initial commit with {total_files} files")

            # Create a temporary directory for git operations and retain it for the merge step
            git_dir = tempfile.mkdtemp()
            self._github_clone_dir = git_dir

            GitHubUtils.create_init_commit(all_files, self.repo_name, seed_branch, self.get_init_commit_author(), self.get_init_commit_email(), git_dir)

            Log.info(f"Repository {self.repo_name} seeded successfully!")
            Log.info(f"Total files processed: {total_files}")
            click.echo(Colorize.success(f"Repository {self.repo_name} seeded successfully!"))
            click.echo(Colorize.output_with_value("Total files processed:", str(total_files)))
            
        except Exception as e:
            click.echo(Colorize.error(f"Error in seeding process. Check logs for more information."))
            Log.error(f"Error in seeding process: {str(e)}")
            # The cleanup prompt or auto-deletion runs once, in create_and_seed_repository
            sys.exit(1)
        finally:
            self._remove_temp_dir(temp_dir)

    def _is_codecommit_repo_missing_error(self, error: Exception) -> bool:
        """Check whether an exception means the CodeCommit repository does not exist.

        Recognizes the client's modeled ``RepositoryDoesNotExistException`` and
        a botocore ``ClientError`` whose error code is
        ``RepositoryDoesNotExistException``.

        Args:
            error (Exception): The exception raised by ``delete_repository``.

        Returns:
            bool: True if the repository is already gone, otherwise False.

        Example:
            >>> creator._is_codecommit_repo_missing_error(RuntimeError("boom"))
            False
        """
        modeled = getattr(getattr(self.codecommit_client, 'exceptions', None), 'RepositoryDoesNotExistException', None)
        if isinstance(modeled, type) and issubclass(modeled, BaseException) and isinstance(error, modeled):
            return True
        if isinstance(error, botocore.exceptions.ClientError):
            return error.response.get('Error', {}).get('Code') == 'RepositoryDoesNotExistException'
        return False

    def _delete_codecommit_repository(self) -> None:
        """Delete the CodeCommit repository (best-effort, attempted once).

        Used after a failure to remove the partially created repository.
        This method never raises, because the original failure is the primary
        error and must stay visible. If the delete fails, the error is logged
        and the user is shown the manual delete command. A repository that is
        already gone counts as success. Only the first call per run does
        anything; later calls are logged and skipped, so a failing delete is
        not repeated by an outer error handler.

        Returns:
            None

        Example:
            >>> creator._delete_codecommit_repository()
        """
        if getattr(self, '_codecommit_delete_attempted', False):
            Log.info(f"CodeCommit repository delete already attempted for {self.repo_name}; skipping")
            return
        self._codecommit_delete_attempted = True

        try:
            self.codecommit_client.delete_repository(repositoryName=self.repo_name)
            click.echo(Colorize.success(f"Repository {self.repo_name} deleted."))
            Log.info(f"Deleted failed repository: {self.repo_name}")
        except Exception as e:
            try:
                if self._is_codecommit_repo_missing_error(e):
                    Log.info(f"Repository {self.repo_name} does not exist; nothing to delete")
                    return
                Log.error(f"Failed to delete repository {self.repo_name}: {e}")
                click.echo(Colorize.error(f"Failed to delete repository {self.repo_name}. You may need to delete it manually."))
                command = f"aws codecommit delete-repository --repository-name {shlex.quote(str(self.repo_name))}"
                if self.profile:
                    command += f" --profile {shlex.quote(str(self.profile))}"
                region_name = getattr(getattr(self.codecommit_client, 'meta', None), 'region_name', None)
                if isinstance(region_name, str) and region_name:
                    command += f" --region {shlex.quote(region_name)}"
                click.echo(Colorize.output(f"Manual deletion command: {command}"))
            except Exception as report_error:
                # Reporting must never mask the original failure
                Log.error(f"Error while reporting CodeCommit delete failure: {report_error}")

    def _delete_github_repository(self) -> None:
        """Delete the GitHub repository using the gh CLI (best-effort).

        Used after a seeding failure to remove the partially created
        repository. Success or failure is logged and shown to the user.
        This method never raises, because the seeding failure is the primary
        error.

        Example:
            >>> creator._delete_github_repository()
        """
        try:
            subprocess.run(
                ["gh", "repo", "delete", self.repo_name, "--yes"],
                check=True,
                capture_output=True,
                text=True
            )
            click.echo(Colorize.success(f"Repository {self.repo_name} deleted."))
            Log.info(f"Deleted failed repository: {self.repo_name}")
        except subprocess.CalledProcessError as e:
            stderr_text = e.stderr if e.stderr else "(no stderr)"
            Log.error(f"Failed to delete repository {self.repo_name}: {e}")
            Log.error(f"gh repo delete stderr: {stderr_text}")
            click.echo(Colorize.error("Failed to delete repository. You may need to delete it manually."))
            click.echo(Colorize.output(f"Manual deletion command: gh repo delete {self.repo_name}"))
        except Exception as e:
            Log.error(f"Unexpected error deleting repository {self.repo_name}: {e}")
            click.echo(Colorize.error("Failed to delete repository. You may need to delete it manually."))
            click.echo(Colorize.output(f"Manual deletion command: gh repo delete {self.repo_name}"))

    def _handle_github_seeding_failure(self) -> None:
        """Handle cleanup after GitHub repository seeding fails.

        If ``--cleanup-on-failure`` is set, the repository is deleted without
        prompting. Otherwise the user is asked whether to delete it (default
        ``N``). When input is unavailable (EOF or aborted prompt, e.g. in
        CI/CD), the answer defaults to ``N`` and the repository is kept.
        Does not raise if deletion fails.

        Example:
            >>> creator._handle_github_seeding_failure()
        """
        if self.cleanup_on_failure:
            click.echo(Colorize.output(f"Auto-deleting failed repository (--cleanup-on-failure): {self.repo_name}"))
            Log.info(f"Auto-deleting failed repository (--cleanup-on-failure): {self.repo_name}")
            self._delete_github_repository()
            return

        manual_command = f"gh repo delete {self.repo_name}"
        try:
            # Colorize.prompt displays the prompt and returns the user's input
            response = Colorize.prompt(f"Seeding failed. Delete repository {self.repo_name}? (y/N)", "N")
        except (EOFError, click.exceptions.Abort):
            # Non-interactive environment (piped input, CI/CD) or aborted prompt
            Log.warning("Failed to read user input for cleanup prompt, defaulting to 'N' (do not delete)")
            click.echo(Colorize.output(f"Repository {self.repo_name} was not deleted (non-interactive environment)."))
            click.echo(Colorize.output(f"You can delete it manually with: {manual_command}"))
            return

        if str(response).strip().lower() == 'y':
            click.echo(Colorize.output(f"Deleting repository: {self.repo_name}"))
            Log.info(f"User confirmed deletion of failed repository: {self.repo_name}")
            self._delete_github_repository()
        else:
            click.echo(Colorize.output(f"Repository {self.repo_name} was not deleted."))
            click.echo(Colorize.output(f"You can delete it manually with: {manual_command}"))
            Log.info(f"Repository {self.repo_name} was not deleted (user declined).")


    def _build_manual_merge_instructions(self) -> List[str]:
        """Build the manual dev-to-test merge command lines.

        Produces the list of git commands a developer can run to merge the
        seeded ``dev`` branch into ``test`` by hand. This is shown when the
        automatic merge is skipped or fails. The HTTPS clone URL is used when
        it can be resolved; otherwise the repository name is used as a fallback.

        Returns:
            List[str]: Ordered git command strings that clone the repository,
                check out ``test``, merge ``dev``, and push ``test`` to origin.

        Example:
            >>> creator._build_manual_merge_instructions()
            ['git clone https://example.com/my-repo', 'git checkout test',
             'git merge dev', 'git push origin test']
        """
        try:
            clone_url = self.get_clone_urls().get('https', '') or self.repo_name
        except Exception:
            clone_url = self.repo_name

        return [
            f"git clone {clone_url}",
            "git checkout test",
            "git merge dev",
            "git push origin test",
        ]


    def _handle_merge_failure(self, error: Exception) -> None:
        """Handle a failed dev-to-test merge as a non-fatal, best-effort event.

        The repository and its seeded ``dev`` branch already exist and are
        valuable, so a merge failure must never undo them. This handler records
        the failure via ``Log``, surfaces a warning via ``Colorize``, and prints
        the manual merge instructions so the developer can complete the merge by
        hand. It never deletes the repository and never exits the process.

        Because the merge did not succeed, ``self.test_branch_updated`` is set to
        ``False`` so the follow-up test-pipeline hint is suppressed.

        Args:
            error (Exception): The exception raised by the provider merge
                operation. Its message is logged for troubleshooting.

        Example:
            >>> try:
            ...     creator._merge_dev_to_test()
            ... except Exception as e:
            ...     creator._handle_merge_failure(e)
        """
        self.test_branch_updated = False
        Log.warning(f"Could not merge dev into test: {str(error)}")
        click.echo(Colorize.warning(
            "Could not automatically merge dev into test. "
            "The repository and its dev branch are intact."))
        click.echo(Colorize.output("To merge dev into test manually:"))
        for line in self._build_manual_merge_instructions():
            click.echo(Colorize.output(f"    {line}"))


    def _skip_test_merge_notice(self) -> None:
        """Inform the user the dev-to-test merge was skipped and how to do it later.

        Called when the ``--skip-test-merge`` flag is set. The repository and its
        seeded ``dev`` branch exist, but ``test`` was intentionally left unchanged.
        This records the skip via ``Log`` and surfaces an informational message via
        ``Colorize`` explaining that the merge was skipped, followed by the manual
        merge instructions so the developer can perform the merge later. It does
        not prompt for input and does not affect ``self.test_branch_updated``.

        Example:
            >>> creator.skip_test_merge = True
            >>> creator._skip_test_merge_notice()
        """
        Log.info("Skipping dev->test merge due to --skip-test-merge flag")
        click.echo(Colorize.output("Skipping merge of dev into test (--skip-test-merge)."))
        click.echo(Colorize.output("To merge dev into test later:"))
        for line in self._build_manual_merge_instructions():
            click.echo(Colorize.output(f"    {line}"))


    def _cleanup_github_clone(self) -> None:
        """Remove the reused GitHub seed clone directory, if any.

        GitHub seeding creates a temporary local clone that is retained on
        ``self._github_clone_dir`` so the dev-to-test merge can reuse it. This
        method removes that directory once the merge/skip decision is complete
        and resets the attribute so it is not reused or cleaned up twice. It is
        called from a ``finally`` block so it runs on every path (merge success,
        skip, or unexpected error). It is also called when seeding fails, after
        the GitHub cleanup handler has run. It never raises.

        For the CodeCommit provider, no local clone is created, so
        ``self._github_clone_dir`` remains ``None`` and this method is a no-op.

        Example:
            >>> creator._github_clone_dir = "/tmp/seed-clone"
            >>> creator._cleanup_github_clone()
            >>> creator._github_clone_dir is None
            True
        """
        clone_dir = self._github_clone_dir
        self._github_clone_dir = None
        self._remove_temp_dir(clone_dir)


    def build_test_pipeline_hint(self) -> List[str]:
        """Build the follow-up hint lines guiding test pipeline creation.

        Produces the informational (non-interactive) hint shown after a
        successful dev-to-test merge. The suggested command keeps ``<prefix>``
        and ``<project_id>`` as literal placeholders (the prefix is not known
        at creation time and a descriptive ``repo_name`` may exceed the
        ``project_id`` character limit) while ``test`` is the literal, known
        stage id. When a ``--profile`` value was provided to ``create_repo.py``,
        ``--profile <profile>`` is appended to the command using the actual
        profile value; otherwise the option is omitted. A separate line
        instructs the developer to use the actual ``repo_name`` for the
        Repository parameter.

        Returns:
            List[str]: Ordered, styled hint lines ready to be echoed. The list
                contains the heading, a "Run:" label, the suggested command,
                and the Repository-parameter instruction.

        Example:
            >>> creator.profile = 'acme'
            >>> creator.repo_name = 'acme-web-app'
            >>> lines = creator.build_test_pipeline_hint()
            >>> len(lines)
            4
        """
        command = "./cli/config.py pipeline <prefix> <project_id> test"
        if self.profile:
            command += f" --profile {self.profile}"

        return [
            Colorize.output_bold("Next step: create the test pipeline"),
            Colorize.output("Run:"),
            Colorize.output_with_value("   ", command),
            Colorize.output(f"Use {self.repo_name} when prompted for the Repository parameter."),
        ]


    # -------------------------------------------------------------------------
    # - Prompts: Application Starter
    # -------------------------------------------------------------------------

    def discover_s3_file_list(self) -> List[str]:
        """Discover available app starters in the app starter directory"""
        file_list = []
        # loop through self.settings.get('app_starters', []), access the bucket, and append to file_list
        for s3_file_list_location in self.settings.get('app_starters', []):
            try:
                bucket = s3_file_list_location['bucket']
                prefix = s3_file_list_location['prefix'].strip('/')
                anonymous = s3_file_list_location.get('anonymous', False)
                response = None

                Log.info(f"Discovering app starters from s3://{bucket}/{prefix}")

                # Switch to anonymous client if the bucket is public
                s3_client = self.s3_client_anonymous if anonymous else self.s3_client
                try:
                    response = s3_client.list_objects_v2(Bucket=bucket, Prefix=f"{prefix}")
                except botocore.exceptions.ClientError as e:
                    if e.response['Error']['Code'] == 'AccessDenied':
                        if anonymous:
                            error_msg = f"Access denied when using anonymous access for bucket '{bucket}'. The bucket may not be public or may require authentication."
                        else:
                            error_msg = f"Access denied when using authenticated access for bucket '{bucket}'. Check your permissions or try using anonymous access."
                        
                        Log.error(error_msg)
                        click.echo(Colorize.error(error_msg))
                        continue
                    else:
                        # Re-raise other client errors
                        raise

                for obj in response.get('Contents', []):
                    if obj['Key'].endswith('.zip'):
                        #Log.info(f"Found app starter: {obj}")
                        s3_uri = f"s3://{bucket}/{obj['Key']}"
                        file_list.append(s3_uri)

            except Exception as e:
                Log.error(f"Error discovering application starters from S3: {e}")
                click.echo(Colorize.error("Error discovering application starters from S3. Check logs for more info."))
                raise

        return file_list
    
    # -------------------------------------------------------------------------
    # - Prompts: Tags
    # -------------------------------------------------------------------------
    
    def get_default_tags(self) -> Dict:
        """Get the default tags for the repository

        Returns:
            Dict: Default tags for the repository
        """
        try:
            default_tags = TagUtils.get_default_tags(self.settings, self.defaults)
            return default_tags
        except Exception as e:
            Log.error(f"Error getting default tags: {e}")
            raise

    # -------------------------------------------------------------------------
    # - Getters, Naming, and File Locations
    # -------------------------------------------------------------------------

    def get_settings_dir(self) -> Path:
        """Get the settings directory path"""
        # Get the cli directory in a cross-platform way
        script_dir = Path(__file__).resolve().parent
        return script_dir.parent / SETTINGS_DIR
    
    def is_bucket_public(self, bucket: str) -> bool:
        """Buckets are presumed to be private unless otherwise specified
        with a "anonymous" tag in the settings.json file.
        Given a bucket name, check the settings to see if it is public.
        
        Args:
            bucket (str): The S3 bucket name
        Returns:
            bool: True if the bucket is public, False otherwise
        """
        # Check if the bucket is public
        for s3_file_list_location in self.settings.get('app_starters', []):
            if s3_file_list_location['bucket'] == bucket:
                return s3_file_list_location.get('anonymous', False)
        return False
    
    def get_repository(self) -> Dict:
        # get repository information
        try:
            if self.provider == "codecommit":
                return self.codecommit_client.get_repository(repositoryName=self.repo_name)
            elif self.provider == "github":
                return GitHubUtils.get_repository(self.repo_name)
            else:
                raise ValueError(f"Invalid provider: {self.provider}")
        except Exception as e:
            Log.error(f"Error getting repository information: {e}")
            raise

    def get_clone_urls(self) -> Dict:
        """Get the clone URLs for the repository

        Returns:
            Dict: Clone URLs for the repository
        """
        try:
            if (self.clone_url_https == None and self.clone_url_ssh == None):
                repo_info = self.get_repository()
                repo_meta = repo_info.get('repositoryMetadata', {})
                self.clone_url_https = repo_meta.get('cloneUrlHttp', None)
                self.clone_url_ssh = repo_meta.get('cloneUrlSsh', None)

            return {
                'https': self.clone_url_https,
                'ssh': self.clone_url_ssh
            }

        except Exception as e:
            Log.error(f"Error getting clone URLs: {e}")
            raise
    
    def repository_exists(self) -> bool:
        """Check if the repository already exists in CodeCommit.

        Returns:
            bool: True if repository exists, False otherwise
        """
        if self.provider == "codecommit":
            try:
                self.codecommit_client.get_repository(repositoryName=self.repo_name)
                return True
            except self.codecommit_client.exceptions.RepositoryDoesNotExistException:
                return False
            except Exception as e:
                Log.error(f"Error checking CodeCommit repository existence: {str(e)}")
                raise
        elif self.provider == "github":
            try:
                return GitHubUtils.repository_exists(self.repo_name)
            except Exception as e:
                Log.error(f"Error checking GitHub repository existence: {e}")
                raise

    def get_creator_tag(self) -> str:
        """Access the Creator tag if there is one. Can be used for the initial commit
        
        Returns:
            str: The value of the Creator or Owner tag if present
        """
        
        creator = ''

        try:
            if self.tags.get('Creator'):
                creator = self.tags.get('Creator')
            elif self.tags.get('Owner'):
                creator = self.tags.get('Owner')

            return creator
        except Exception as e:
            Log.error(f"Error getting creator tag: {e}")
            raise

    def get_init_commit_author(self) -> str:
        """Get the author for the initial commit

        Returns:
            str: The author for the initial commit
        """

        author_name = "Repository Creator (via CLI)"
        creator = self.get_creator_tag()
        if creator:
            author_name += f" ({creator})"

        return author_name
        
    def get_init_commit_email(self) -> str:
        """Get the author email for the initial commit"""

        author_email = "repo.creator@example.com"
        creator = self.get_creator_tag()
        contact = self.tags.get('Contact', None)

        regex = r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b'

        if(contact and re.fullmatch(regex, contact)):
            author_email = contact
        elif (creator and re.fullmatch(regex, creator)):
            author_email = creator
        elif (contact):
            # remove all spaces and special characters from contact
            contact = re.sub(r'[^A-Za-z0-9._-]', '', contact)
            author_email = f"{contact}@example.com"
        elif (creator):
            # remove all spaces and special characters from creator
            creator = re.sub(r'[^A-Za-z0-9._-]', '', creator)
            author_email = f"{creator}@example.com"

        return author_email


    # -------------------------------------------------------------------------
    # - Setters
    # -------------------------------------------------------------------------

    def set_source(self, source: str) -> None:
        """Set the zip source for the repository"""
        self.source, self.source_type = self._determine_source(source)

    def set_tags(self, tags: Union[Dict, List]) -> Dict:
        """Set the tags for the repository
        
        Args:
            Union[Dict, List] tags: Either a dictionary of tags {"key": "value"} or 
                a list of tag dictionaries [{"Key": "key", "Value": "value"}]
        
        Returns:
            Dict: Normalized dictionary of tags
        
        Raises:
            TypeError: If tags is neither a dict nor a list
            ValueError: If list items don't contain required Key/Value pairs
        """
        if isinstance(tags, list):
            # Convert AWS-style tag list to dictionary
            normalized_tags = {}
            for tag in tags:
                if not isinstance(tag, dict) or 'Key' not in tag or 'Value' not in tag:
                    raise ValueError("List items must be dictionaries with 'Key' and 'Value' fields")
                normalized_tags[tag['Key']] = tag['Value']
            self.tags = normalized_tags
        elif isinstance(tags, dict):
            self.tags = tags.copy()  # Make a copy to avoid modifying the original
        else:
            Log.error(f"Tags must be either a dictionary or a list of key-value pairs. Got {type(tags)} instead.")
            raise TypeError("Tags must be either a dictionary or a list of key-value pairs")
        
        return self.tags
    


    
# =============================================================================
# ----- Main function ---------------------------------------------------------
# =============================================================================

EPILOG = """
Supports both AWS SSO and IAM credentials.
For SSO users, credentials will be refreshed automatically.
For IAM users, please ensure your credentials are valid using 'aws configure'.

For default parameter and tag values, add default.json files to the defaults directory.
For settings, update settings.json in the defaults directory.

Examples:

    # Create repository and choose from provided application starters
    create_repo.py your-webapp

    # Create repository using GitHub as the provider (override default specified in settings.json)
    # Note use of <owner>/<repo-name> format for GitHub
    create_repo.py <owner>/your-webapp --provider github

    # Create repository using GitHub as the provider (override default specified in settings.json)
    create_repo.py your-webapp --provider codecommit

    # Create repository and load code from zip on S3
    create_repo.py <repo-name> --source <s3://bucket/path/to/file.zip>

    # Create repository and load code from GitHub repo
    create_repo.py <repo-name> --source https://github.com/<user>/<repo>

    # Create repository and load code from GitHub latest release
    create_repo.py <repo-name> --source https://github.com/<user>/<repo>/releases/

    # Create repository and load code from GitHub specific release
    create_repo.py <repo-name> --source https://github.com/<user>/<repo>/releases/tag/<tag>

    # Create repository, seed it, and (by default) merge dev into test
    create_repo.py your-webapp

    # Create and seed a repository but DO NOT merge dev into test
    create_repo.py your-webapp --skip-test-merge

    # Create a GitHub repository and automatically delete it if seeding fails (no prompt)
    create_repo.py <owner>/your-webapp --provider github --cleanup-on-failure

Notes:
    When a repository is seeded (via --source or a selected application starter),
    the seeded dev branch is merged into test by default so you can create a test
    pipeline immediately. Use --skip-test-merge to leave test unchanged. If no
    source/starter is selected, nothing is seeded and no merge is performed.

    The source (--source or a selected application starter) is downloaded and
    checked before the repository is created. If the source cannot be
    downloaded or is rejected (for example, it exceeds the size limits in
    repositories.source_limits), the script exits with status 1 and no
    repository is created.

    If a step fails after a GitHub repository is created (branch structure or
    seeding), you are asked whether to delete the repository (default N). Use
    --cleanup-on-failure to delete it without a prompt, for example in headless
    or CI/CD runs.

    Run this script from the 'main' branch of your SAM config repository (the repository that contains cli/). It stops on any other branch.
"""

def parse_args() -> argparse.Namespace:

    parser = argparse.ArgumentParser(
        description='Create and seed a CodeCommit repository from an S3 zip file',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(EPILOG)
    )

    # Positional arguments
    parser.add_argument('repository_name',
                        type=str,
                        help='Name of the CodeCommit repository to create')
    
    # Optional Named Arguments
    parser.add_argument('--source',
                        type=str,
                        required=False,
                        help='S3 URL of the zip file, GitHub repository URL, or GitHub release URL')

    parser.add_argument('--profile',
                        type=str,
                        required=False,
                        default=None,
                        help='AWS profile name (default: default profile)')
    parser.add_argument('--region',
                        type=str,
                        required=False,
                        default=None,
                        help='AWS region (default: default region from profile)')
    parser.add_argument('--prefix',
                        type=str,
                        required=False,
                        default=None,
                        help='Prefix to use for default tags. The repository name DOES NOT need the prefix.')
    parser.add_argument('--provider',
                        type=str,
                        required=False,
                        choices=VALID_PROVIDERS,
                        default=None,
                        help=f'Type of repository to create. {VALID_PROVIDERS}.')
    
    # Optional Flags
    parser.add_argument('--no-browser',
                        action='store_true',  # This makes it a flag
                        default=False,        # Default value when flag is not used
                        help='For an AWS SSO login session, whether or not to set the --no-browser flag.')

    parser.add_argument('--skip-test-merge',
                        action='store_true',  # boolean flag
                        default=False,         # merge happens by default
                        help='Do not merge the seeded dev branch into test. '
                             'By default, when a repository is seeded, dev is '
                             'merged into test so a test pipeline can be created '
                             'immediately. The merge only occurs when the repo is seeded.')

    parser.add_argument('--cleanup-on-failure',
                        action='store_true',  # boolean flag
                        default=False,        # prompt the user by default
                        help='Automatically delete GitHub repository if seeding fails (no prompt)')

    args = parser.parse_args()
        
    return args

def main():
    
    args = parse_args()
    Git.exit_if_not_on_required_branch()
    Log.info(f"{sys.argv}")
    Log.info(f"Version: {VERSION}")

    print()
    click.echo(Colorize.divider("="))
    click.echo(Colorize.output_bold(f"Repository Creator ({VERSION})"))
    click.echo(Colorize.divider("="))
    print()

    try:
        repo_creator = RepositoryCreator(
            args.repository_name, args.source, 
            args.region, args.profile, 
            args.prefix, args.provider,
            args.no_browser,
            skip_test_merge=args.skip_test_merge,
            cleanup_on_failure=args.cleanup_on_failure
        )
        
    except TokenRetrievalError as e:
        ConsoleAndLog.error(f"AWS authentication error: {str(e)}")
        sys.exit(1)
    except Exception as e:
        ConsoleAndLog.error(f"Error initializing repository creator: {str(e)}")
        sys.exit(1)

    # check if repo already exists
    if repo_creator.repository_exists():
        Log.error(f"Repository {args.repository_name} already exists")
        click.echo(Colorize.error(f"Repository {args.repository_name} already exists"))
        sys.exit(1)
    
    # prompt for starter app if no args.source
    try:
        if args.source is None:
            file_list = repo_creator.discover_s3_file_list()
            app_starter_file = FileNameListUtils.select_from_file_list(file_list, True, heading_text="Available application starters", prompt_text="Enter an app starter number")
            repo_creator.set_source(app_starter_file)
    except KeyboardInterrupt:
        ConsoleAndLog.info("Repository creation cancelled")
        sys.exit(1)
    except Exception as e:
        ConsoleAndLog.error(f"Error selecting application starter: {str(e)}")
        sys.exit(1)

    # prompt for tags
    try:
        repo_creator.set_tags(TagUtils.prompt_for_tags(repo_creator.get_default_tags()))
    except KeyboardInterrupt:
        ConsoleAndLog.info("Repository creation cancelled")
        sys.exit(1)
    except Exception as e:
        ConsoleAndLog.error(f"Error setting tags: {str(e)}")
        sys.exit(1)

    # create repo and seed with code
    try:
        print()
        repo_creator.create_and_seed_repository()
        print()
        click.echo(Colorize.divider())
        print()
    except Exception as e:
        ConsoleAndLog.error(f"Error creating and seeding repository: {str(e)}")
        sys.exit(1)

    clone_urls = repo_creator.get_clone_urls()

    click.echo(Colorize.output_with_value("Clone URL (HTTPS):", clone_urls.get('https', '')))
    click.echo(Colorize.output_with_value("Clone URL (SSH):", clone_urls.get('ssh', '')))

    if repo_creator.test_branch_updated:
        print()
        for line in repo_creator.build_test_pipeline_hint():
            click.echo(line)

    print()
    click.echo(Colorize.divider("="))
    print()

if __name__ == "__main__":
    main()
