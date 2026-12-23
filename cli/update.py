#!/usr/bin/env python3

VERSION = "v0.2.2/2026-12-23"
# Created by Chad Kluck with AI assistance from Amazon Q Developer

import os
import sys
import requests
import tempfile
import zipfile
import click
import argparse
import subprocess
import traceback
import re
import shlex

from enum import Enum
from typing import Dict, List, Literal, Optional, Union
from pathlib import Path

from lib.aws_session import AWSSessionManager, TokenRetrievalError
from lib.logger import ScriptLogger, Log, ConsoleAndLog
from lib.tools import Colorize
from lib.atlantis import DefaultsLoader
from lib.gitops import Git, REQUIRED_BRANCH

# Second line of the error printed when a git command fails after the files were updated
COMMIT_FAILED_TEXT = "The files were updated locally but not committed."
PUSH_FAILED_TEXT = f"The update was committed locally but not pushed to {REQUIRED_BRANCH}."

# Lines printed in place of the git steps during --dryrun
DRYRUN_PULL_TEXT = "Would pull the latest changes from this repository (DRYRUN)"
DRYRUN_PUSH_TEXT = f"Would commit the changes and push them to {REQUIRED_BRANCH} (DRYRUN)"

if sys.version_info[0] < 3:
    sys.stderr.write("Error: Python 3 is required\n")
    sys.exit(1)

# Initialize logger for this script
ScriptLogger.setup('update')

# Directories to update
DEFAULT_GITHUB_REPO = "63klabs/atlantis-sam-config-scripts"
DEFAULT_S3_BUCKET = "63klabs"
DEFAULT_S3_PATH = "/atlantis/utilities/v2/"

TARGET_DIRS = ['docs', 'cli']
DEFAULT_SRC = f"https://github.com/{DEFAULT_GITHUB_REPO}"
DEFAULT_SRC_VER = "release:latest"
SETTINGS_DIR = "defaults"


class _UnsuccessfulOutcome(Enum):
    """Base for git outcomes other than success.

    Members are falsy so that ``True`` remains the only truthy result of
    ``pull_changes()`` and ``push_changes()``.
    """

    def __bool__(self) -> bool:
        return False


class PullOutcome(_UnsuccessfulOutcome):
    """Results of ``GitOperationsManager.pull_changes()`` other than a pull."""

    DECLINED = "declined"   # the user answered NO
    FAILED = "failed"       # git pull returned a non-zero status


class PushOutcome(_UnsuccessfulOutcome):
    """Results of ``GitOperationsManager.push_changes()`` other than a push."""

    NO_CHANGES = "no_changes"        # git status --porcelain was empty
    DECLINED = "declined"            # the user answered NO
    COMMIT_FAILED = "commit_failed"  # git status, git add, or git commit failed
    PUSH_FAILED = "push_failed"      # git push failed after a local commit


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


def _escape_member_name(name: str, max_length: int = 200) -> str:
    """Return a zip member name that is safe to print and log.

    Args:
        name: The member name, or a value derived from it. Untrusted.
        max_length: Maximum length of the result, including the quotes and
            the trailing ``...``. Defaults to 200.

    Returns:
        ``repr(name)``, cut to ``max_length`` characters and ending with
        ``...`` when cut. Control characters such as ``\\x1b`` appear as
        escape sequences, not as raw bytes.

    Example:
        >>> _escape_member_name("cli/x\\x1b[31m.py")
        "'cli/x\\\\x1b[31m.py'"
        >>> _escape_member_name("a" * 500).endswith("...")
        True
    """
    escaped = repr(name)
    if len(escaped) > max_length:
        escaped = escaped[:max_length - 3] + '...'
    return escaped


def _resolve_member_path(base_dir: Path, relative_name: str) -> Path:
    """Resolve a member's destination and require it to stay in base_dir.

    Follows RepositoryCreator._resolve_member_path() in create_repo.py.
    ``..`` segments, absolute names, sibling directories that share the
    base directory's name prefix, and symlinks that lead out of the base
    directory are all detected, because the destination is resolved before
    it is compared. A name that resolves to base_dir itself is accepted.

    Args:
        base_dir: The resolved base directory, ``(<repository root> /
            <target directory>).resolve()``. It is not resolved again, so a
            caller that passes an unresolved path gets rejections, not escapes.
        relative_name: The member name after ``<zipped_dir><target dir>/``.
            Untrusted.

    Returns:
        The resolved destination: base_dir or a path inside it. This is the
        path to write to, so the path that was checked is the path used.

    Raises:
        ValueError: "Attempted path traversal in zip file" when the resolved
            destination is not base_dir or inside it.

    Example:
        >>> _resolve_member_path(Path("/repo/cli"), "lib/a.py")
        PosixPath('/repo/cli/lib/a.py')
        >>> _resolve_member_path(Path("/repo/cli"), "../cli-other/x.py")
        Traceback (most recent call last):
        ...
        ValueError: Attempted path traversal in zip file
    """
    destination = (base_dir / relative_name).resolve()
    if not destination.is_relative_to(base_dir):
        raise ValueError("Attempted path traversal in zip file")
    return destination


def _redacted_traceback() -> str:
    """Return the current exception's traceback with secrets removed.

    Returns:
        The text of ``traceback.format_exc()`` after it passes through
        ``_redact()``. Call it inside an ``except`` block.

    Example:
        >>> try:
        ...     raise ValueError("bad url https://u:p@host/x")
        ... except ValueError:
        ...     "u:p" in _redacted_traceback()
        False
    """
    return _redact(traceback.format_exc())


def _remove_temp_zip(path: str) -> None:
    """Remove a temporary zip that download_zip() will not return.

    Logs the removal with ``Log.info``. A removal error is logged with
    ``Log.warning`` and not raised, so it cannot replace the download's
    own result or exception. Prints nothing to the console.

    Args:
        path: Path of the temporary zip file.
    """
    try:
        os.remove(path)
    except FileNotFoundError:
        # Already gone, nothing left behind
        return
    except OSError as e:
        Log.warning(f"Could not remove temporary zip file {path}: {_redact(str(e))}")
        return
    Log.info(f"Temporary zip file {path} removed after the download did not complete")


def _get_extraction_failure_lines(failed_count: int, target_dirs: List[str], is_dryrun: bool,
                                  repo_root: Path) -> List[str]:
    """Build the error lines for an extraction where some files failed.

    The restore commands use the ``git -C <repository root>`` form, so they
    work from any directory. The root is quoted with ``shlex.quote()``. The
    target directories are not quoted because argument validation limits them
    to ``docs`` and ``cli``.

    Args:
        failed_count: Number of zip members that failed to extract.
        target_dirs: The configured target directories, in settings order.
        is_dryrun: True when ``--dryrun`` is set. No files were written, so
            no restore steps are given.
        repo_root: The repository root that the files were written under.

    Returns:
        List[str]: One line with the count, followed by two restore lines
        unless ``is_dryrun`` is True.

    Example:
        >>> _get_extraction_failure_lines(2, ['docs', 'cli'], False, Path('/srv/my repo'))
        ['Failed to extract 2 file(s) from the zip.',
         "To restore the working tree, run: git -C '/srv/my repo' checkout -- docs cli",
         "Then run 'git -C '/srv/my repo' status' to find new untracked files added by the update."]
    """
    lines = [f"Failed to extract {failed_count} file(s) from the zip."]
    if not is_dryrun:
        root = shlex.quote(str(repo_root))
        lines.append(f"To restore the working tree, run: git -C {root} checkout -- {' '.join(target_dirs)}")
        lines.append(f"Then run 'git -C {root} status' to find new untracked files added by the update.")
    return lines


class UpdateManager:

    def __init__(self, profile: Optional[str] = None, dryrun: Optional[bool] = False, no_browser: Optional[bool] = False):

        self.profile = "default" if profile == None else profile
        self.dryrun = dryrun

        config_loader = DefaultsLoader(
            settings_dir=self.get_settings_dir()
        )

        self.settings = config_loader.load_settings()

        # Assemble the source info
        update_settings = self.settings.get('updates', {})
        self.target_dirs = update_settings.get('target_dirs', TARGET_DIRS)
        self.source = update_settings.get('source', DEFAULT_SRC)
        ver = DEFAULT_SRC_VER if self.source == DEFAULT_SRC else ""
        self.src_type = self.get_type(self.source)
        self.src_ver = self.get_version(self.source, self.src_type, update_settings.get('ver', ver))
        self.source = self.update_source(self.source, self.src_type, self.src_ver)

        # Check the arguments before moving on
        self._validate_args()

        # Set up AWS session and clients
        self.aws_session = AWSSessionManager(self.profile, None, no_browser)
        self.s3_client = self.aws_session.get_client('s3')

    def _validate_args(self) -> None:
        """Validate arguments"""
        
        # validate target dirs
        # Target directories must be a list and can only include strings defined in TARGET_DIRS
        if not isinstance(self.target_dirs, list):
            raise click.UsageError(f"target_dirs must be a list")
        if not all(isinstance(item, str) for item in self.target_dirs):
            raise click.UsageError(f"target_dirs must be a list of strings")
        if not all(item in TARGET_DIRS for item in self.target_dirs):
            raise click.UsageError(f"target_dirs must be a subset of {TARGET_DIRS}")
        
        # validate source
        # Source must be a string and must be either a GitHub URL, S3 location, or local file path
        if not isinstance(self.source, str):
            raise click.UsageError(f"source must be a string")
        if not self.source.lower().startswith(('https://github.com/', 's3://', '/')):
            raise click.UsageError(f"source must be a valid URL, S3 location, or local file path")
        
        # validate profile
        if self.profile and not isinstance(self.profile, str):
            raise click.UsageError(f"profile must be a string")

    def get_settings_dir(self) -> Path:
        """Get the settings directory path"""
        # Get the script's directory in a cross-platform way
        script_dir = Path(__file__).resolve().parent
        return script_dir.parent / SETTINGS_DIR
    
    def get_type(self, source: str) -> str:
        """Determine the type of the source
        From the source string, determine if we are going to use a local zip file,
        download a zip from S3, the GitHub repository main branch, or the GitHub repository release
        """
        # Source may be
        # - a local zip file
        # - a S3 location
        # - a GitHub repository main branch
        # - a GitHub repository release (either latest or a specific release)
        
        # if source is http/https and ends with .zip, then we can just use it
        if source.startswith("https://github.com/"):
            return "github"

        # If source is an S3 location, then we can just use it
        if source.startswith("s3://"):
            return "s3"

        # If source is a local zip file, then we can just use it
        if source.endswith(".zip"):
            return "local"

    def get_version(self, source: str, src_type: str, ver: str) -> str:
        """Get the version of the source
        For GitHub, this is either "latest", "commit:latest", "release:latest", or "release:<tag>"
        For S3, this is "latest" or the version_id
        For local, this is always "latest"
        """

        if src_type == "":
            src_type = self.get_type(source)

        if src_type == "github":
            if '/archive/refs/heads/' in source:
                return "commit:latest"
            elif source.endswith('.zip') and '/archive/refs/tags/' in source:
                # get release tag from source
                tag = source.split('/')[-1].split('-')[-1].split('.')[0]
                return f"release:{tag}"
            elif '/archive/refs/tags/' in source:
                return "release:latest"
            elif ver.startswith("release:"):
                return ver
            elif ver == "release:latest":
                return "release:latest"
            elif ver == "commit:latest":
                return "commit:latest"
            elif ver == "":
                return "release:latest"
            elif ver == "latest":
                return "release:latest"
            else:
                raise click.UsageError(f"Invalid GitHub source/ver combo: {ver} from {source}")
        elif src_type == "s3":
            # valid source is:
            # s3://bucket/path/to/file.zip
            # s3://bucket/path/to/file.zip?versionId=version_id
            # s3://bucket
            if '?versionId=' in source:
                return source.split('?versionId=')[-1]
            elif ver != "latest" and ver != "":
                return ver
            else:
                return "latest"
        elif src_type == "local":
            return "latest"
        else:
            raise click.UsageError(f"Invalid source/ver combo: {ver} from {source}")
    
    def update_source(self, source: str, src_type: str, ver: str) -> str:
        """Using the source, src_type, and ver, generate the full urls needed"""

        # https://github.com/63klabs/atlantis-sam-config-scripts/archive/refs/heads/main.zip
        # https://github.com/63klabs/atlantis-sam-config-scripts/archive/refs/tags/v1.1.4.zip
        # s3://63klabs/atlantis/utilities/v2/config_cli.zip

        if src_type == "github":
            # Get owner and repo from source
            result = self.get_github_repo_info(self.source)
            owner = result['owner']
            repo = result['repo']

            if ver == "commit:latest":
                return f"https://github.com/{owner}/{repo}/archive/refs/heads/main.zip"
            elif ver.startswith("release:"):
                if ver == "release:latest":
                    try:
                        tag = self.get_latest_github_release(owner, repo)
                        ConsoleAndLog.info(f"Latest release tag: {tag}")
                    except Exception as e:
                        ConsoleAndLog.error(f"Error getting latest release tag: {_redact(str(e))}")
                        Log.error(f"Error occurred at:\n{_redacted_traceback()}")
                        return ""
                else:
                    tag = ver.split(':')[1]

                return f"https://github.com/{owner}/{repo}/archive/refs/tags/{tag}.zip"

        elif src_type == "s3":
            if '?versionId=' in source:
                t_split = source.split('?versionId=')
                source = t_split[0]
                ver = source.split('?versionId=')[-1]

            # Get bucket and path from source
            bucket = source.split('/')[2]
            path = '/'.join(source.split('/')[3:])

            # if path is blank or / then use default
            if path == "" or path == "/":
                path = f"{DEFAULT_S3_PATH}config_cli.zip"

            if ver == "latest":
                return f"s3://{bucket}{path}"
            else:
                return f"s3://{bucket}{path}?versionId={ver}"

        elif src_type == "local":
            # if local path exists and ends with zip then return source
            if os.path.exists(source) and source.endswith('.zip'):
                return source
            else:
                raise click.UsageError(f"Invalid local path: {source}")
        else:
            raise click.UsageError(f"Invalid source/ver combo: {ver} from {source}")

    def get_github_repo_info(self, source: str) -> Dict:
        """
        Get the owner and repo from a GitHub repository URL

        Args:
            source (str): GitHub repository URL

        Returns:
            Dict: Dictionary containing owner and repo
        """
        try:
            # Split the URL into parts
            parts = source.split('/')

            # Get the owner and repo from the URL
            owner = parts[3]
            repo = parts[4]
            tag = ""

            # if source ends with .zip then it is a release
            if source.endswith('.zip'):
                tag = Path(source).stem
                #tag = source.split('/')[-1].split('-')[-1].split('.')[0]

            return {
                'owner': owner,
                'repo': repo,
                'tag': tag
            }

        except IndexError:
            ConsoleAndLog.error(f"Invalid GitHub repository URL {_redact(source)}")
            raise Exception("Invalid GitHub repository URL")
        
    def get_latest_github_release(self, owner: str, repo: str) -> str:
        """
        Get the latest release tag from a GitHub repository
        
        Args:
            owner (str): GitHub repository owner
            repo (str): GitHub repository name
        
        Returns:
            str: Latest release tag (e.g. 'v1.0.0')
        """
        try:
            # Query the GitHub API for latest release
            response = requests.get(
                f"https://api.github.com/repos/{owner}/{repo}/releases/latest",
                headers={
                    'Accept': 'application/vnd.github.v3+json'
                }
            )
            response.raise_for_status()
            
            # Extract the tag name from the response
            return response.json()['tag_name']
            
        except requests.exceptions.RequestException as e:
            ConsoleAndLog.error(f"Failed to get latest release {_redact(str(e))}");
            raise Exception(f"Failed to get latest release: {_redact(str(e))}")
        
    def download_zip(self) -> Union[str, bool]:
        """Download the update zip, or locate the local zip, and return its path.

        For a GitHub or S3 source the zip is written to a new temporary file.
        For a local source the configured path is returned as is, and no
        temporary file is created. The temporary file is removed when the
        download fails or is interrupted, so a file exists only when its path
        is returned.

        Returns:
            Union[str, bool]: The path of the zip when the download succeeded or
            the local zip exists. ``False`` when the GitHub or S3 download failed;
            the error is already printed and logged.

        Raises:
            click.UsageError: When a local source does not exist or is not a
                ``.zip``, or when the source type is not GitHub, S3, or local.
            KeyboardInterrupt: When the download is interrupted. The temporary
                file is removed first.
        """
        click.echo(Colorize.output_with_value("Downloading zip file from ", _redact(self.source)))
        Log.info(f"Downloading zip file from {_redact(self.source)}")

        # Local and invalid sources are handled before any temporary file exists
        if self.src_type == "local":
            # if local path exists and ends with zip then return source
            if os.path.exists(self.source) and self.source.endswith('.zip'):
                return self.source
            raise click.UsageError(f"Invalid local path: {self.source}")

        if self.src_type not in ("github", "s3"):
            raise click.UsageError(f"Invalid source/ver combo: {self.src_ver} from {self.source}")

        # Create a temporary file with .zip extension for the download
        temp_zip = tempfile.NamedTemporaryFile(suffix='.zip', delete=False)
        temp_path = temp_zip.name
        try:
            # Leaving the with block closes the file before any removal
            with temp_zip:
                if self.src_type == "github":
                    try:
                        response = requests.get(self.source)
                        response.raise_for_status()
                        temp_zip.write(response.content)
                        return temp_path
                    except Exception as e:
                        click.echo(Colorize.error(f"Error downloading zip file: {_redact(str(e))}"))
                        Log.error(f"Error downloading zip file: {_redact(str(e))}")
                        Log.error(f"Error occurred at:\n{_redacted_traceback()}")

                else:  # s3
                    try:
                        # Get bucket and path from source
                        t_source = self.source.split('?versionId=')
                        ver = t_source[1] if '?versionId=' in self.source else None
                        bucket = t_source[0].split('/')[2]
                        path = '/'.join(t_source[0].split('/')[3:])

                        # Get the object from S3
                        params = {
                            'Bucket': bucket,
                            'Key': path
                        }
                        if ver:
                            params['VersionId'] = ver

                        response = self.s3_client.get_object(**params)
                        temp_zip.write(response['Body'].read())
                        return temp_path
                    except Exception as e:
                        ConsoleAndLog.error(f"Error downloading zip file: {_redact(str(e))}")
                        Log.error(f"Error occurred at:\n{_redacted_traceback()}")
        except BaseException:
            # Interrupted (for example KeyboardInterrupt): clean up, keep the exception
            _remove_temp_zip(temp_path)
            raise

        # Handled download failure: the error is already printed and logged
        _remove_temp_zip(temp_path)
        return False

    def update_from_zip(self, zip_location: str ) -> bool:
        """Update the target directories from a zip file.

        Extracts every allowed file under the configured target directories.
        Files are written under ``<repository root>/<target dir>``, where the
        repository root is ``Git.get_repo_root()``, whatever the current
        directory is. With ``--dryrun`` nothing is written.

        A member whose resolved destination leaves its target directory (by
        ``..`` segments, an absolute name, a sibling directory that shares the
        target directory's name prefix, or a symlink) is rejected. The check
        runs before the extension check, so it applies to every extension. A
        rejected member is reported and counted as a failure, and extraction
        continues with the remaining members. Files skipped by extension are
        not counted as failures.

        Parent directories are created only in a normal run, only for a file
        that is written, and immediately before it is written. A dry run, a
        member skipped by extension, a rejected member, and a directory entry
        create no directory, so a directory that exists only as an empty
        directory entry in the zip is not created.

        Member names are untrusted. Every value derived from a member name is
        escaped before it is printed or logged.

        Args:
            zip_location: Path of the zip file to read.

        Returns:
            bool: ``True`` when every target member was extracted or, with
            ``--dryrun``, would be. ``False`` when the zip cannot be read or any
            member failed; the errors are already printed and logged.

        Note:
            This method raises nothing. Errors are caught and reported.
        """
        failed_count = 0
        click.echo(Colorize.output_with_value("Updating from zip file:", zip_location))
        Log.info(f"Updating from zip file: {zip_location}")
        try:
            repo_root = Git.get_repo_root()

            # One resolved base directory per target directory
            base_dirs = {
                target_dir: (repo_root / target_dir).resolve()
                for target_dir in self.target_dirs
            }

            # If the zip file is from github, then the extracted base path will be <repo>-<tag>
            zipped_dir = ""

            with zipfile.ZipFile(zip_location, 'r') as zip_ref:

                # Dynamically detect the top-level directory in the zip
                top_level_dirs = set(
                    file_info.filename.split('/')[0]
                    for file_info in zip_ref.filelist
                    if '/' in file_info.filename
                )
                if self.src_type == "github" and top_level_dirs:
                    # There should be only one top-level directory in a GitHub zip
                    zipped_dir = list(top_level_dirs)[0] + "/"

                print(f"Zipped dir: {_escape_member_name(zipped_dir)}")

                ConsoleAndLog.info(f"Extracted directory: {_escape_member_name(zipped_dir)}")
                ConsoleAndLog.info(f"Target directories: {self.target_dirs}")

                # Extract only the directories we want
                for file_info in zip_ref.filelist:
                    for target_dir in self.target_dirs:
                        src_dir = zipped_dir + target_dir + '/'
                        if not file_info.filename.startswith(src_dir):
                            continue
                        try:
                            relative_name = file_info.filename[len(src_dir):]

                            # Containment first, so it applies to every extension
                            dest = _resolve_member_path(base_dirs[target_dir], relative_name)

                            shortened_path = _escape_member_name(
                                str(Path(*Path(file_info.filename).parts[-2:]))
                            )
                            dest_shortened_path = _escape_member_name(
                                str(Path(*dest.parts[-2:]))
                            )

                            # Check if we care about the file
                            if not self.is_allowed_file(file_info.filename):
                                ConsoleAndLog.info(f"Skipping file based on extension: {shortened_path}")
                                continue

                            # Dry run: report only, create nothing
                            if self.dryrun:
                                ConsoleAndLog.info(f"Would extract {shortened_path} to {dest_shortened_path} (DRYRUN)")
                                continue

                            ConsoleAndLog.info(f"Extracting {shortened_path} to {dest_shortened_path}")

                            # Create the parent directory only for a file that is written
                            dest.parent.mkdir(parents=True, exist_ok=True)

                            # Extract the file content and write it to the correct location
                            with zip_ref.open(file_info) as source, open(dest, 'wb') as target:
                                target.write(source.read())

                        except Exception as e:
                            ConsoleAndLog.error(
                                f"Failed to extract {_escape_member_name(file_info.filename)}: {_redact(str(e))}"
                            )
                            Log.error(f"Error occurred at:\n{_redacted_traceback()}")
                            failed_count += 1

        except Exception as e:
            ConsoleAndLog.error(f"Error updating from zip: {_redact(str(e))}")
            Log.error(f"Error occurred at:\n{_redacted_traceback()}")
            return False

        if failed_count > 0:
            for line in _get_extraction_failure_lines(failed_count, self.target_dirs, self.dryrun, repo_root):
                ConsoleAndLog.error(line)
            return False

        return True

    def is_allowed_file(self, filename: str) -> bool:
        # Define allowed files
        allowed_extensions = {'.py', '.sh', '.md', '.txt', '.json', '.toml'}
        allowed_filenames = {'.gitignore'}
        
        # Get just the base filename without the path
        base_filename = os.path.basename(filename)
        
        # Check if it's a special filename first
        if base_filename in allowed_filenames:
            return True
            
        # Check extensions
        file_extension = os.path.splitext(filename)[1].lower()
        return file_extension in allowed_extensions

    
# =============================================================================
# ----- GitOperations Class ---------------------------------------------------
# =============================================================================

class GitOperationsManager:
    def __init__(self, headless: Optional[bool] = False):
        self.headless = headless

    def confirm_update(self) -> bool:
        """Prompt user to confirm the update"""

        if self.headless:
            return True
        
        click.echo(Colorize.error("WARNING: This will update files in your repository."))
        choice = Colorize.prompt("Type 'UPDATE' to continue", "", str, False)
        return choice == "UPDATE"

    def pull_changes(self) -> Union[Literal[True], PullOutcome]:
        """Ask whether to pull, then run git pull in the repository root.

        Headless mode pulls without asking.

        Returns:
            ``True`` when git pull succeeded. ``PullOutcome.DECLINED`` when the
            user answered NO. ``PullOutcome.FAILED`` when git pull returned a
            non-zero status; the error is already printed and logged.

        Raises:
            click.Abort: When the user presses Ctrl+C or ends input at the prompt.
        """
        try:
            # prompt until choice is either YES or NO
            choice = "YES" if self.headless else ""
            while choice not in ['YES', 'NO']:
                choice = Colorize.prompt("Would you like to pull latest changes from this repository before updating? (YES/NO)", "YES", str)
                if choice not in ['YES', 'NO']:
                    click.echo(Colorize.error("Please enter 'YES' or 'NO'"))
            if choice.strip().upper() == 'YES':
                ConsoleAndLog.info("Pulling latest changes...")
                subprocess.run(
                    ["git", "pull"],
                    check=True,
                    cwd=Git.get_repo_root()
                )
                return True
            return PullOutcome.DECLINED
        except subprocess.CalledProcessError as e:
            click.echo(Colorize.error(f"Failed to pull changes: {_redact(str(e))}"))
            Log.error(f"Failed to pull changes: {_redact(str(e))}")
            Log.error(f"Error occurred at:\n{_redacted_traceback()}")
            return PullOutcome.FAILED

    @staticmethod
    def _report_git_failure(summary: str, consequence: str, error: subprocess.CalledProcessError) -> None:
        """Print and log a failed git command and what it left behind.

        Args:
            summary: First line, for example "Failed to push changes".
            consequence: Second line, saying what stayed local.
            error: The failed command's exception.

        Example:
            >>> GitOperationsManager._report_git_failure(
            ...     "Failed to push changes", PUSH_FAILED_TEXT, error)
        """
        message = f"{summary}: {_redact(str(error))}"
        click.echo(Colorize.error(message))
        click.echo(Colorize.error(consequence))
        Log.error(message)
        Log.error(consequence)
        Log.error(f"Error occurred at:\n{_redacted_traceback()}")

    def push_changes(self) -> Union[Literal[True], PushOutcome]:
        """Show the changes, ask whether to commit and push, then commit and push to main.

        Headless mode commits with the default message and pushes without asking.

        Returns:
            ``True`` when the changes were committed and pushed.
            ``PushOutcome.NO_CHANGES`` when git status reports nothing to commit.
            ``PushOutcome.DECLINED`` when the user answered NO.
            ``PushOutcome.COMMIT_FAILED`` when git status, git add, or git commit
            failed. ``PushOutcome.PUSH_FAILED`` when git push failed after the
            commit. Failures are already printed and logged.

        Raises:
            click.Abort: When the user presses Ctrl+C or ends input at a prompt.
        """
        try:
            # Check if there are any changes to commit
            status = subprocess.run(
                ["git", "status", "--porcelain"],
                check=True,
                capture_output=True,
                text=True,
                cwd=Git.get_repo_root()
            )
        except subprocess.CalledProcessError as e:
            self._report_git_failure("Failed to commit changes", COMMIT_FAILED_TEXT, e)
            return PushOutcome.COMMIT_FAILED

        if not status.stdout.strip():
            ConsoleAndLog.info("No changes to commit")
            return PushOutcome.NO_CHANGES

        # Parse status output
        modified_files = []
        deleted_files = []
        new_files = []

        for line in status.stdout.splitlines():
            if len(line) >= 2:
                status_code = line[:2]
                file_path = line[3:]

                if status_code == ' M' or status_code == 'M ':
                    modified_files.append(file_path)
                elif status_code == ' D' or status_code == 'D ':
                    deleted_files.append(file_path)
                elif status_code == '??':
                    new_files.append(file_path)

        # Show organized status to user
        click.echo(Colorize.output_bold("\nChanges to be committed:"))

        if modified_files:
            click.echo(Colorize.output_bold("\nModified files:"))
            for file in modified_files:
                click.echo(Colorize.output_with_value("  ", file))

        if deleted_files:
            click.echo(Colorize.output_bold("\nDeleted files:"))
            for file in deleted_files:
                click.echo(Colorize.output_with_value("  ", file))

        if new_files:
            click.echo(Colorize.output_bold("\nNew files:"))
            for file in new_files:
                click.echo(Colorize.output_with_value("  ", file))

        print()

        # Prompt until choice is either YES or NO
        choice = "YES" if self.headless else ""
        while choice not in ['YES', 'NO']:
            choice = Colorize.prompt("Would you like to commit and push these changes? (YES/NO)", "YES", str)
            if choice not in ['YES', 'NO']:
                click.echo(Colorize.error("Please enter 'YES' or 'NO'"))

        if choice.strip() != 'YES':
            ConsoleAndLog.info("Push cancelled by user")
            return PushOutcome.DECLINED

        default_commit_msg = "chore: Updated cli with latest release"
        commit_msg = default_commit_msg if self.headless else ""
        # Get commit message from user
        while commit_msg == "":
            commit_msg = Colorize.prompt("Enter commit message", default_commit_msg, str)
            if not commit_msg.strip():
                click.echo(Colorize.error("Commit message cannot be empty"))

        try:
            ConsoleAndLog.info("Committing changes...")
            subprocess.run(
                ["git", "add", "."],
                check=True,
                cwd=Git.get_repo_root()
            )
            subprocess.run(
                ["git", "commit", "-m", commit_msg],
                check=True,
                cwd=Git.get_repo_root()
            )
        except subprocess.CalledProcessError as e:
            self._report_git_failure("Failed to commit changes", COMMIT_FAILED_TEXT, e)
            return PushOutcome.COMMIT_FAILED

        try:
            ConsoleAndLog.info("Pushing changes...")
            subprocess.run(
                ["git", "push", "origin", REQUIRED_BRANCH],
                check=True,
                cwd=Git.get_repo_root()
            )
        except subprocess.CalledProcessError as e:
            self._report_git_failure("Failed to push changes", PUSH_FAILED_TEXT, e)
            return PushOutcome.PUSH_FAILED

        click.echo(Colorize.success("Changes successfully pushed to repository"))
        return True

    def final_confirm_update(self) -> bool:
        """
        Prompt user for final confirmation before proceeding with update.

        Headless mode confirms without asking.

        Returns:
            bool: True if the user confirmed (or headless mode is on). False
            if the user typed CANCEL, or if an unexpected error occurred while
            prompting (the error is already printed and logged).

        Raises:
            KeyboardInterrupt: When the user presses Ctrl+C at the prompt.
            click.Abort: When the user presses Ctrl+C or ends input at a
                ``click`` prompt.
        """

        if self.headless:
            return True
        
        try:
            click.echo(Colorize.output_bold("\nFinal Confirmation"))
            click.echo(Colorize.warning("You are about to update the configuration script files."))
            click.echo(Colorize.warning("Type 'CONTINUE' to proceed with the update or 'CANCEL' to exit."))
            
            # Prompt until valid input is received
            choice = ""
            while choice not in ['CONTINUE', 'CANCEL']:
                choice = Colorize.prompt("Enter your choice (CONTINUE/CANCEL)", "", str, False)
                if choice not in ['CONTINUE', 'CANCEL']:
                    click.echo(Colorize.error("Please type either 'CONTINUE' or 'CANCEL'"))
            
            if choice == 'CONTINUE':
                Log.info("Update confirmed by user")
                click.echo(Colorize.output("Update confirmed. Proceeding with the update..."))
                return True
            
            Log.info("Update cancelled by user")
            click.echo(Colorize.warning("Update cancelled."))
            return False
                
        except (KeyboardInterrupt, click.Abort):
            raise
        except Exception as e:
            message = _redact(str(e))
            click.echo(Colorize.error(f"Error during confirmation prompt: {message}"))
            Log.error(f"Error during confirmation prompt: {message}")
            Log.error(f"Error occurred at:\n{_redacted_traceback()}")
            return False


# =============================================================================
# ----- Main function ---------------------------------------------------------
# =============================================================================

EPILOG = """
Supports both AWS SSO and IAM credentials.
For SSO users, credentials will be refreshed automatically.
For IAM users, please ensure your credentials are valid using 'aws configure'.

Update from a zip stored locally or downloaded from s3 or GitHub (commit or release)

For settings, update settings.json in the defaults directory (see below for samples).

Examples:

    # Basic
    update.py 
    
    # Use specific AWS profile
    update.py --profile <yourprofile>

    # Optional flags:
    --headless
        Run with no user interaction for automated tasks.
    --dryrun
        Show what would be extracted. Does not prompt, pull, write files or directories, commit, or push.
    --no-browser
        For an AWS SSO login session, whether or not to set the --no-browser flag.

-----------------
Settings (defaults/settings.json):

The latest release from the GitHub repository will be used by default if no "updates" property is specified in settings.json 
"updates.source" is printed and written to cli/logs/. It must not contain tokens, passwords, or access keys.

Otherwise, you can customize where updates are downloaded from:

-- Update using a latest release from GitHub --

{
	"updates": {
		"source": "https://github.com/63klabs/atlantis-sam-config-scripts",
		"ver": "release:latest",
		"target_dirs": [ "docs", "cli" ]
}


}-- Update using latest commit from GitHub: --

{
	"updates": {
		"source": "https://github.com/63klabs/atlantis-sam-config-scripts",
		"ver": "commit:latest",
		"target_dirs": [ "docs", "cli" ]
	}
}

-- Update using a zip from local or S3 (version_id is only available for S3) --

{
	"updates": {
		"source": "s3://63klabs/atlantis/utilities/v2/config_cli.zip",
        "ver": "latest",
		"target_dirs": [ "docs", "cli" ]
	}
}

{
	"updates": {
		"source": "s3://63klabs/atlantis/utilities/v2/config_cli.zip",
        "ver": "74ssh_some-version-12345",
		"target_dirs": [ "docs", "cli" ]
	}
}

{
	"updates": {
		"source": "~/downloaded.zip",
		"target_dirs": [ "docs", "cli" ]
	}
}

https://github.com/63klabs/atlantis-sam-config-scripts
https://github.com/63klabs/atlantis-sam-config-scripts/archive/refs/heads/main.zip
https://github.com/63klabs/atlantis-sam-config-scripts/archive/refs/tags/v0.0.1.zip
s3://63klabs/atlantis/utilities/v2/config_cli.zip
s3://63klabs # since this is known, the script will fill in the path itself

------------------
Version:

GitHub Commit (archive/refs/head): if using latest commit as source, "commit:latest" 
GitHub Release (archive/refs/tags): "release:latest" or "release:<version>"
S3: "latest" or S3 Object Version ID

If a GitHub repo url is used and "ver" is not provided, "release:latest" is default.
If a S3 location is used and "ver" is not provided, "latest" is default.

ONLY USE TRUSTED SOURCES - You can host your own s3 bucket or GitHub repository or use the ones offered by 63klabs and chadkluck 

-----------------
Target Directories:

"docs" and "cli" are the only valid target_dirs. You can include one, both, or leave target_dirs as [] (never update even when script is run)

    - docs : overwrites docs/*
    - cli : overwrites cli/*

It is recommended you store custom docs and cli OUTSIDE the provided directories. While update.py does not currently delete files, it will replace any with conflicting names.

-----------------
Self-Hosted ZIPs

The update script will automatically extract files from the "<repository-name>-main" directory within the ZIP when GitHub is the source.

ALL OTHER ZIPS (s3 and locally downloaded) MUST have all files in the base directory of the zip file.

-----------------
Exit Status:

    0  The update was applied: pushed, nothing to commit, or push declined.
    1  Any failure or cancellation, including a failed download, a partial
       extraction, a failed git pull, git commit, or git push, and Ctrl+C.
       After a failed or partial extraction, restore the target directories
       with 'git checkout -- <target_dirs>' and check 'git status'.

    Run this script from the 'main' branch of your SAM config repository. It stops on any other branch.
"""

def parse_args() -> argparse.Namespace:

    parser = argparse.ArgumentParser(
        description='Update cli and Documentation',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(EPILOG)
    )

    # Positional arguments
    # - there are no positional arguments for this script

    # Optional Named Arguments
    parser.add_argument('--profile',
                        required=False,
                        default=None,
                        help='AWS credential profile name')
    
    # Optional Flags
    parser.add_argument('--headless',
                        action='store_true',  # This makes it a flag
                        default=False,        # Default value when flag is not used
                        help='Run with no user interaction for automated tasks.')
    parser.add_argument('--dryrun',
                        action='store_true',  # This makes it a flag
                        default=False,        # Default value when flag is not used
                        help='Show what would be extracted. Does not prompt, pull, write files or directories, commit, or push.')
    parser.add_argument('--no-browser',
                        action='store_true',  # This makes it a flag
                        default=False,        # Default value when flag is not used
                        help='For an AWS SSO login session, whether or not to set the --no-browser flag.')
        
    args = parser.parse_args()
        
    return args

def main() -> int:
    """Run the update and return the process exit status.

    Parses arguments, stops on a branch other than main, then confirms,
    pulls, downloads, extracts, commits, and pushes. With ``--dryrun``, skips
    both confirmations, ``git pull``, and the commit and push, and prints a
    ``(DRYRUN)`` line in place of each git step. A local-source zip is kept.

    Returns:
        int: 0 when the update was applied (pushed, nothing to commit, or
        push declined). A dry run returns 0 when every member would extract.
        1 on any failure or cancellation.

    Raises:
        SystemExit: From ``parse_args()`` for ``-h`` or invalid arguments, and
            from ``Git.exit_if_not_on_required_branch()`` with status 1 when
            the branch check fails. Other code's ``SystemExit`` propagates
            unchanged.
    """

    args = parse_args()
    Git.exit_if_not_on_required_branch(headless=args.headless)
    is_updated = False
    zip_loc = None

    try:
        git_manager = GitOperationsManager(args.headless)
        update_manager = UpdateManager(
            args.profile, args.dryrun,
            args.no_browser
        )

        Log.info(_redact(f"{sys.argv}"))
        Log.info(f"Version: {VERSION}")
        
        print()
        click.echo(Colorize.divider("="))
        click.echo(Colorize.output_bold(f"Update Manager ({VERSION})"))
        click.echo(Colorize.divider("="))
        print()

        # Get confirmation to proceed (a dry run does not prompt)
        if not args.dryrun and not git_manager.confirm_update():
            ConsoleAndLog.info("Update cancelled by user.")
            return 1

        # Pull changes if requested (a dry run runs no git command)
        if args.dryrun:
            ConsoleAndLog.info(DRYRUN_PULL_TEXT)
        else:
            pull_result = git_manager.pull_changes()
            if pull_result is PullOutcome.FAILED:
                if args.headless:
                    return 1
                if not click.confirm("Continue despite git pull failure?", default=False):
                    Log.info("Update stopped: user chose not to continue after the git pull failure")
                    return 1
                Log.info("User chose to continue despite the git pull failure")

        # Perform Update
        try:

            zip_loc = update_manager.download_zip()
            if zip_loc is False:
                click.echo(Colorize.error("Update failed!"))
                Log.error("Update failed!")
                return 1

            # After downloading the zip file but before updating
            if not args.dryrun and not git_manager.final_confirm_update():
                return 1

            is_updated = update_manager.update_from_zip(zip_loc)
        except (KeyboardInterrupt, click.Abort):
            raise
        except TokenRetrievalError as e:
            message = _redact(str(e))
            click.echo(Colorize.error(f"AWS authentication error: {message}"))
            Log.error(f"AWS authentication error: {message}")
            Log.error(f"Error occurred at:\n{_redacted_traceback()}")
            return 1
        except Exception as e:
            message = _redact(str(e))
            click.echo(Colorize.error(f"Error initializing update manager: {message}"))
            Log.error(f"Error initializing update manager: {message}")
            Log.error(f"Error occurred at:\n{_redacted_traceback()}")
            return 1
        finally:
            # A dry run keeps a local-source zip: it is the admin's file, not a temporary download
            is_kept_local_zip = args.dryrun and update_manager.src_type == "local"
            if zip_loc and not is_kept_local_zip and os.path.exists(zip_loc):
                os.remove(zip_loc)
                click.echo(Colorize.output_with_value("Temporary zip file removed:", zip_loc))
                Log.info(f"Temporary zip file {zip_loc} removed")

        if not is_updated:
            click.echo(Colorize.error("Update failed!"))
            Log.error("Update failed!")
            return 1

        click.echo(Colorize.success("\nUpdate completed successfully!"))
        Log.info("Update completed successfully!")

        # A dry run runs no git status, add, commit, or push
        if args.dryrun:
            ConsoleAndLog.info(DRYRUN_PUSH_TEXT)
            return 0

        push_result = git_manager.push_changes()
        if push_result is True:
            Log.info("Changes pushed to repository")
            return 0
        if push_result in (PushOutcome.NO_CHANGES, PushOutcome.DECLINED):
            click.echo(Colorize.warning("No changes pushed to repository."))
            Log.info("No changes pushed to repository")
            return 0
        return 1

    except (KeyboardInterrupt, click.Abort):
        click.echo(Colorize.error("Operation cancelled by user"))
        Log.info("Operation cancelled by user")
        return 1
    except TokenRetrievalError as e:
        message = _redact(str(e))
        click.echo(Colorize.error(f"AWS authentication error: {message}"))
        Log.error(f"AWS authentication error: {message}")
        Log.error(f"Error occurred at:\n{_redacted_traceback()}")
        return 1
    except click.UsageError as e:
        message = _redact(e.format_message())
        click.echo(Colorize.error(f"Error: {message}"))
        Log.error(f"Error: {message}")
        Log.error(f"Error occurred at:\n{_redacted_traceback()}")
        return 1
    except Exception as e:
        message = _redact(str(e))
        click.echo(Colorize.error(f"Unexpected error: {message}"))
        Log.error(f"Unexpected error: {message}")
        Log.error(f"Error occurred at:\n{_redacted_traceback()}")
        return 1
    finally:
        print()

if __name__ == '__main__':
    sys.exit(main())
