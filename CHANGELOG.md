# CLI Script CHANGELOG

To update your local cli scripts from GitHub repository:

```bash
./cli/update.py
```

- The scripts are still in BETA and features are still being added and tested.
- Report any issues or requests via the [Issues page in the GitHub repository](https://github.com/63Klabs/atlantis-sam-config-scripts/issues)

## v0.0.23 (2026-12-25)

### Added
- **Library: gitops.py v0.1.0** - Added the branch check shared by all CLI scripts [Spec: 0-0-23-ensure-scripts-are-running-on-the-main-branch](.kiro/specs/0-0-23-ensure-scripts-are-running-on-the-main-branch/), addresses [#13](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/13)
  - Added `REQUIRED_BRANCH` (`main`), `GitBranchError`, `Git.get_repo_root()`, `Git.get_current_branch()`, and `Git.exit_if_not_on_required_branch()`
  - `Git.exit_if_not_on_required_branch()` returns when `main` is checked out. In any other state (another branch, a detached HEAD, a directory that is not a git repository, or git not installed) it exits with status 1. Interactive runs show a red bordered error. Headless runs write `Error:` lines to standard error and nothing to standard output.
  - The existing `Git` methods `prompt_git_pull()`, `git_commit_and_push()`, `headless_git_pull()`, and `headless_git_commit_and_push()` now run their git commands with `cwd` set to the repository root (the parent of `cli/`), so they act on the repository that contains the scripts regardless of the current directory.

### Changed
- **Script: config.py v0.3.0** - Stopped the script with exit status 1 unless the SAM config repository has `main` checked out [Spec: 0-0-23-ensure-scripts-are-running-on-the-main-branch](.kiro/specs/0-0-23-ensure-scripts-are-running-on-the-main-branch/), addresses [#13](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/13)
  - A detached HEAD, a directory that is not a git repository, and a missing git installation also stop the script. The check runs right after the arguments are read (`-h` still works on any branch), before any prompt, AWS login, git command, or file access, in interactive, `--skeleton`, and `--headless` modes.
  - With `--headless`, the error is written to standard error as `Error:` lines and standard output stays empty.
  - Git commands now run in the repository that contains `cli/`, not in the current directory.
- **Script: deploy.py v0.3.0** - Stopped the script with exit status 1 unless the SAM config repository has `main` checked out [Spec: 0-0-23-ensure-scripts-are-running-on-the-main-branch](.kiro/specs/0-0-23-ensure-scripts-are-running-on-the-main-branch/), addresses [#13](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/13)
  - A detached HEAD, a directory that is not a git repository, and a missing git installation also stop the script. The check runs before the git pull and before any AWS login.
  - With `--headless`, the error is written to standard error as `Error:` lines and standard output stays empty.
  - Git commands now run in the repository that contains `cli/`, not in the current directory.
- **Script: delete.py v0.1.0** - Stopped the script with exit status 1 unless the SAM config repository has `main` checked out [Spec: 0-0-23-ensure-scripts-are-running-on-the-main-branch](.kiro/specs/0-0-23-ensure-scripts-are-running-on-the-main-branch/), addresses [#13](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/13)
  - A detached HEAD, a directory that is not a git repository, and a missing git installation also stop the script. The check runs before the header, the caution banner, and any AWS login.
  - Git commands now run in the repository that contains `cli/`, not in the current directory.
- **Script: update.py v0.2.0** - Stopped the script with exit status 1 unless the SAM config repository has `main` checked out, and removed the branch switching [Spec: 0-0-23-ensure-scripts-are-running-on-the-main-branch](.kiro/specs/0-0-23-ensure-scripts-are-running-on-the-main-branch/), addresses [#13](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/13)
  - A detached HEAD, a directory that is not a git repository, and a missing git installation also stop the script. The check runs before any prompt or AWS login.
  - With `--headless`, the error is written to standard error as `Error:` lines and standard output stays empty.
  - The script no longer asks `Continue with current branch?`, no longer checks out or creates branches, and no longer switches branches after the update. It pushes the update to `main`.
  - Git commands now run in the repository that contains `cli/`, not in the current directory.
  - **Action for organizations whose SAM config repository uses another default branch (for example `master`):** rename it to `main` before running `update.py`. See [Rename a master branch to main](docs/SCRIPT-GUIDE.md#rename-a-master-branch-to-main) in the script guide for the full steps, including changing the default branch in CodeCommit or GitHub and updating other clones (`git fetch`, `git checkout main`, `git branch -D master`).

    ```bash
    # Run in your SAM config repository before running update.py
    git checkout master
    git pull
    git branch -m master main
    git push -u origin main
    # Make main the default branch in CodeCommit or GitHub, then delete master on the remote:
    git push origin --delete master
    ```

  - **Action for admins of existing installs:** `update.py` does not update `AGENTS.md`. Add this rule to your own `AGENTS.md`, under what AI **SHOULD NOT** do: `Create branches, check out a branch other than main, or commit to any branch other than main. The scripts stop on any other branch.` The updated `AGENTS-FOR-END-USE.md` in the release contains the same rule.
- **Script: import.py v0.2.0** - Stopped the script with exit status 1 unless the SAM config repository has `main` checked out [Spec: 0-0-23-ensure-scripts-are-running-on-the-main-branch](.kiro/specs/0-0-23-ensure-scripts-are-running-on-the-main-branch/), addresses [#13](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/13)
  - A detached HEAD, a directory that is not a git repository, and a missing git installation also stop the script. The check runs right after the arguments are read, before any AWS login.
- **Script: create_repo.py v0.3.0** - Stopped the script with exit status 1 unless the SAM config repository has `main` checked out [Spec: 0-0-23-ensure-scripts-are-running-on-the-main-branch](.kiro/specs/0-0-23-ensure-scripts-are-running-on-the-main-branch/), addresses [#13](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/13)
  - A detached HEAD, a directory that is not a git repository, and a missing git installation also stop the script. The check runs right after the arguments are read, before any AWS login or repository creation.
  - The rule applies to the SAM config repository that contains `cli/`. The application repositories this script creates still use the `dev`, `test`, and `main` branches.
- **Script: report_pipelines_managed_arns_param.py v0.1.0** - Stopped the script with exit status 1 unless the SAM config repository has `main` checked out [Spec: 0-0-23-ensure-scripts-are-running-on-the-main-branch](.kiro/specs/0-0-23-ensure-scripts-are-running-on-the-main-branch/), addresses [#13](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/13)
  - A detached HEAD, a directory that is not a git repository, and a missing git installation also stop the script. The check runs right after the arguments are read, before any AWS login.
- **defaults/pipeline/sample.defaults.json** - Removed the obsolete `DeployBucket` parameter override [Spec: 0-0-23-review-skeleton-creation-and-headless-for-config](.kiro/specs/0-0-23-review-skeleton-creation-and-headless-for-config/), addresses [#6](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/6) (This will only affect new installs, not updates from the update.py script)
- **.gitignore** - Widened the log directory pattern from `cli/logs` to `**/cli/logs/`, so stray `cli/logs/` directories anywhere in the repository are ignored [Spec: 0-0-23-lib-logger-py-log-directory-is-relative-to-the](.kiro/specs/0-0-23-lib-logger-py-log-directory-is-relative-to-the/), addresses [#26](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/26) (This will only affect new installs, not updates from the update.py script)
- **Script: create_repo.py v0.4.0** - Downloaded and checked the source before creating the repository, so a source that fails leaves no repository behind [Spec: 0-0-23-create-repo-py-zip-source-hardening](.kiro/specs/0-0-23-create-repo-py-zip-source-hardening/), addresses [#17](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/17)
  - A source that cannot be downloaded, exceeds a limit, or contains an unsafe path stops the script with exit status 1 before any repository exists. The new messages end with `No repository was created.`
  - GitHub users no longer see the `Delete repository? (y/N)` prompt for source failures, and no CodeCommit repository is created and then deleted for them.
  - Failures after the repository exists (creating the branches or seeding) keep the delete prompt, `--cleanup-on-failure`, and the CodeCommit deletion.
  - The `create_repo.py -h` notes describe the new order.
- **Script: create_repo.py v0.4.0** - Gave new repositories a real description [Spec: 0-0-23-create-repo-py-zip-source-hardening](.kiro/specs/0-0-23-create-repo-py-zip-source-hardening/)
  - The description is `Repository seeded from <source>` when a source is used, and `Repository created by create_repo.py` otherwise. Control characters are replaced with spaces and the text is cut to 200 characters.
  - GitHub repositories previously got the description `asdf`, and CodeCommit repositories created without a source got `Repository seeded from None`.

### Removed
- **Script: config.py v0.3.0** - Stopped saving values to `defaults/` in every mode [Spec: 0-0-23-review-skeleton-creation-and-headless-for-config](.kiro/specs/0-0-23-review-skeleton-creation-and-headless-for-config/), addresses [#6](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/6)
  - The `Would you like to save this '<param>' value as the default choice ...` prompts no longer appear, and no file under `defaults/` is created or changed. `config.py` still reads `defaults/` to pre-fill prompts and skeletons. Admins maintain those files.
  - **Action for admins:** review `defaults/` for `{prefix}-defaults.json` files created by earlier runs, including files for mistyped prefixes, and delete the ones you do not want.

### Fixed
- **Script: config.py v0.3.0** - Fixed `--skeleton` and `--headless` writing parameters the template does not declare [Spec: 0-0-23-review-skeleton-creation-and-headless-for-config](.kiro/specs/0-0-23-review-skeleton-creation-and-headless-for-config/), addresses [#6](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/6)
  - The skeleton contains only the template's parameters. The `parameter_overrides` keys match the template's parameters, in template order.
  - `--headless` rejects parameters the template does not declare and names each one without its value. It exits with status 1, writes `Error: validation failed:` lines and a hint line to standard error, and writes nothing else. The skeleton file is kept.
  - `--headless` no longer prompts to save defaults.
  - Existing skeletons in `local-init/` that contain undeclared parameters must be edited or regenerated with `--skeleton`.
- **Script: deploy.py v0.3.0** - Fixed `Parameters: [...] do not exist in the template` failures on the CloudFormation change-set path (templates with S3 `AWS::Include`) [Spec: 0-0-23-review-skeleton-creation-and-headless-for-config](.kiro/specs/0-0-23-review-skeleton-creation-and-headless-for-config/), addresses [#6](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/6)
  - Parameters the template does not declare are no longer sent to CloudFormation, and a warning names them without their values. Samconfigs written by earlier headless runs deploy without edits.
  - `deploy.py` does not change the samconfig. Rerun `config.py` for the stage to remove the keys.
  - With `--headless`, the warning is one `Warning:` line on standard error.
  - A template that cannot be read or parsed stops the deploy with exit status 1 before any AWS call.
- **Script: update.py v0.2.1** - Fixed the exit status, which was 0 even when the update failed or was cancelled [Spec: 0-0-23-update-py-always-exits-with-status-0-even-when](.kiro/specs/0-0-23-update-py-always-exits-with-status-0-even-when/), addresses [#19](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/19)
  - `update.py` exits 0 when the update was applied (pushed, nothing to commit, or push declined) and 1 on any failure or cancellation.
  - A partial extraction, a failed download, and a failed `git pull`, `git commit`, or `git push` now exit 1. A partial extraction is not pushed, and the error gives the count of failed files and how to restore the working tree.
  - A failed `git pull` stops headless runs with exit status 1. Interactive runs ask `Continue despite git pull failure?` (default no) and exit 1 if you decline.
  - Cancellation, including Ctrl+C, now exits 1 and prints `Operation cancelled by user`.
  - Errors while starting up (for example an unknown `--profile` or invalid update settings) print one error line instead of a traceback.
  - Credentials and tokens in URLs and exception text are redacted from console output and logs.
  - Headless CI jobs that run `update.py` will now fail where they passed before.
  - A failed or interrupted download no longer leaves an empty zip file in the system temporary directory, and a local source no longer creates one.
  - The first run that installs this fix still runs the old code and exits as before. Later runs use the new exit status.
- **Library: logger.py v0.1.1** - Fixed log files being written relative to the current directory [Spec: 0-0-23-lib-logger-py-log-directory-is-relative-to-the](.kiro/specs/0-0-23-lib-logger-py-log-directory-is-relative-to-the/), addresses [#26](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/26)
  - Logs from `config.py`, `create_repo.py`, `delete.py`, `deploy.py`, `import.py`, `report_pipelines_managed_arns_param.py`, and `update.py` now always go to `<repository root>/cli/logs/`, regardless of the current directory. Running a script from `cli/` or any other directory no longer creates a `cli/logs/` directory there.
  - A relative `log_dir` passed to `ScriptLogger.setup()` now resolves against the repository root instead of the current directory. An absolute `log_dir` is used as given.
  - The first `update.py` run that installs this fix still runs the old code and writes its log relative to the current directory. Later runs use the new location.
  - **Action for admins of installs where scripts were run from a directory other than the repository root, and of new installs from the v0.0.19 to v0.0.22 release zips:** remove the stray log directories (for example `cli/cli/logs/`) and widen the `.gitignore` pattern. `update.py` does not update `.gitignore`.

    ```bash
    # Run at the root of your SAM config repository, on main
    # List stray log directories (the real cli/logs is skipped)
    find . -path ./cli/logs -prune -o -type d -path '*/cli/logs' -print
    # List stray log files tracked by git
    git ls-files -- '*/cli/logs/*'
    # For each tracked directory listed, stop tracking it (example: cli/cli/logs)
    git rm -r --cached cli/cli/logs
    # Delete each stray directory listed by find
    rm -r cli/cli/logs
    # In the root .gitignore, replace the line cli/logs with **/cli/logs/
    git add .gitignore
    git commit -m "Remove stray log directories and ignore **/cli/logs/"
    ```

- **Script: update.py v0.2.2** - Fixed files being extracted relative to the current directory [Spec: 0-0-23-update-py-dryrun-creates-target-directories](.kiro/specs/0-0-23-update-py-dryrun-creates-target-directories/), addresses [#23](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/23)
  - Files always go to the repository's `cli/` and `docs/`, whatever the current directory. Running `update.py` from `cli/` or any other directory no longer creates a second `cli/` or `docs/` tree there.
  - The restore lines printed after a failed extraction now use a `git -C <repository root>` form that works from any directory.
- **Script: update.py v0.2.2** - Fixed `--dryrun` and skipped, rejected, or empty zip members creating directories and changing the repository [Spec: 0-0-23-update-py-dryrun-creates-target-directories](.kiro/specs/0-0-23-update-py-dryrun-creates-target-directories/), addresses [#25](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/25)
  - Directories are created only for files that are written. A dry run, a skipped member, a rejected member, and an empty directory entry no longer create directories.
  - A dry run no longer asks for confirmation, pulls, commits, or pushes. It prints two `(DRYRUN)` lines in place of the git steps. Headless CI jobs that used `--dryrun` to pull or push stop doing so.
  - A dry run no longer deletes a local-source zip.
  - The first run that installs this fix still runs the old code. Run it from the repository root without `--dryrun`. Later runs use the new behavior.
  - **Action for admins:** the update does not delete anything left by earlier runs. Stray `cli/` and `docs/` trees may exist in any directory `update.py` was run from. In the SAM config repository, these commands list what earlier runs left behind:

    ```bash
    # Run at the root of your SAM config repository, on main
    # Empty directories left by earlier dry runs and skipped members
    find cli docs -type d -empty
    # Committed trees from runs started in cli/
    git ls-files -- 'cli/cli/*' 'cli/docs/*'
    ```

- **Script: create_repo.py v0.4.0** - Fixed `?versionId=` on an `s3://` source being ignored, so the current version of the object was downloaded [Spec: 0-0-23-create-repo-py-zip-source-hardening](.kiro/specs/0-0-23-create-repo-py-zip-source-hardening/)
  - `--source s3://bucket/key.zip?versionId=<version>` now downloads that version of the object.
  - Pinning a version needs `s3:GetObjectVersion` on the object. For a public bucket, the bucket policy must grant `s3:GetObjectVersion`.

### Security
- **Script: config.py v0.2.1** - Rejected `prefix`, `project_id`, and `stage_id` values that contain anything other than lowercase letters, digits, and dashes, or that start with a dash [Spec: 0-0-23-config-py-validate-prefix-and-project-id](.kiro/specs/0-0-23-config-py-validate-prefix-and-project-id/), addresses [#18](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/18)
  - The check runs before any file, git, or AWS access, in interactive, `--skeleton`, and `--headless` modes. An invalid value stops the run with a clear error and exit status 1.
  - In headless mode the run also fails when the skeleton's `Prefix`, `ProjectId`, or `StageId` differs from the command-line arguments. An empty `Prefix` is allowed. The skeleton file is kept so it can be corrected.
  - Values typed at the Prefix, ProjectId, and StageId prompts, and at the new-stage prompt, are checked the same way. The prompt asks again after an invalid value.
  - Template validation still applies its own allowed patterns and lengths.
  - Existing samconfig directories whose names contain other characters (for example uppercase letters or underscores) must be renamed before these scripts accept them.
- **Script: deploy.py v0.2.1** - Rejected the same `prefix`, `project_id`, and `stage_id` values before any git, AWS, or file access [Spec: 0-0-23-config-py-validate-prefix-and-project-id](.kiro/specs/0-0-23-config-py-validate-prefix-and-project-id/), addresses [#18](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/18)
  - Existing samconfig directories whose names contain other characters (for example uppercase letters or underscores) must be renamed before these scripts accept them.
- **Script: delete.py v0.0.4** - Rejected the same `prefix`, `project_id`, and `stage_id` values before any git, AWS, or file access [Spec: 0-0-23-config-py-validate-prefix-and-project-id](.kiro/specs/0-0-23-config-py-validate-prefix-and-project-id/), addresses [#18](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/18)
  - Existing samconfig directories whose names contain other characters (for example uppercase letters or underscores) must be renamed before these scripts accept them.
- **Library: atlantis.py v0.3.0** - Added the name rule and its helpers [Spec: 0-0-23-config-py-validate-prefix-and-project-id](.kiro/specs/0-0-23-config-py-validate-prefix-and-project-id/), addresses [#18](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/18)
  - Added `NAME_ARGUMENT_PATTERN`, `NAME_ARGUMENT_RULE_TEXT`, `Utils.is_valid_name_argument()`, `Utils.get_name_argument_errors()`, and `Utils.exit_on_name_argument_errors()`
- **Script: update.py v0.2.2** - Checked each zip member against its resolved destination, and escaped member names in output [Spec: 0-0-23-update-py-dryrun-creates-target-directories](.kiro/specs/0-0-23-update-py-dryrun-creates-target-directories/), addresses [#15](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/15) and [#22](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/22)
  - A member whose resolved destination is outside the target directory is rejected as a per-file failure. This includes sibling-prefix names such as `cli/../cli-other/x.py`, which a string-prefix check let through.
  - A member that would leave `cli/` or `docs/` through a symlink is now rejected.
  - Zip member names are escaped in console and log output, so control characters in a name cannot change what the terminal shows.
- **Script: update.py v0.2.2** - Redacted credentials in the `Downloading zip file from` and `Invalid GitHub repository URL` lines, and added warnings about credentials in URLs [Spec: 0-0-23-update-py-dryrun-creates-target-directories](.kiro/specs/0-0-23-update-py-dryrun-creates-target-directories/), addresses [#24](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/24)
  - `docs/SCRIPT-GUIDE.md`, `README.md`, and `update.py -h` now warn not to put tokens, passwords, or access keys in a URL. Source URLs are printed and written to `cli/logs/`.
  - Redaction only catches known forms. Do not rely on it to protect a secret placed in a URL.
- **Script: create_repo.py v0.4.0** - Limited the size of the source zip and checked the limits before anything is written [Spec: 0-0-23-create-repo-py-zip-source-hardening](.kiro/specs/0-0-23-create-repo-py-zip-source-hardening/), addresses [#16](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/16)
  - Defaults are 10,000 entries, 25 MiB (26,214,400 bytes) for one entry, and 250 MiB (262,144,000 bytes) for all entries together. The sizes are read from the zip's central directory before any file is extracted.
  - Every entry counts, including directory entries and entries with the same name. A zip that exceeds a limit stops the script with exit status 1 and no repository is created.
  - `repositories.source_limits` in `defaults/settings.json` raises the limits. The keys are `max_members`, `max_member_bytes`, and `max_total_bytes`. Keys you leave out keep their defaults. Values must be whole numbers greater than 0. An unknown key or an invalid value stops the script with exit status 1.
  - **Action for admins of organizations whose source zips exceed the defaults:** add `repositories.source_limits` to `defaults/settings.json` before or right after updating. Without it, `create_repo.py` rejects those sources.

    ```json
    {
        "repositories": {
            "provider": "codecommit",
            "source_limits": {
                "max_members": 20000,
                "max_total_bytes": 524288000
            }
        }
    }
    ```

  - See [Source zip limits](docs/SCRIPT-GUIDE.md#source-zip-limits) in the script guide.
- **Script: create_repo.py v0.4.0** and **Library: gh_utils.py v0.3.0** - Capped the size of the downloaded source zip, added request timeouts, and redacted credentials in download failure logs [Spec: 0-0-23-create-repo-py-zip-source-hardening](.kiro/specs/0-0-23-create-repo-py-zip-source-hardening/)
  - The download of a source zip, from GitHub or S3, stops once it is larger than `max_total_bytes` plus 16 MiB. The script exits with status 1 and no repository is created.
  - Calls to `requests.get` in `gh_utils.py` now use a 10-second connect timeout and a 60-second read timeout.
  - Download failure lines in `cli/logs/` redact credentials, such as `user:password@` in a URL, `token=` query values, and access key IDs.
  - Added `REQUEST_TIMEOUT_SECONDS`, `DownloadSizeExceededError`, and the `max_bytes` parameter of `GitHubUtils.download_zip_from_url()` to `gh_utils.py`. `max_bytes` defaults to `None`, so other callers are unchanged.


## v0.0.22 (2026-11-15)

### Added
- **Script: config.py v0.2.0** - Added a warning when Prefix, ProjectId, or StageId exceed the recommended lengths [Spec: 0-0-22-the-config-py-script-should-ensure-prefix](.kiro/specs/0-0-22-the-config-py-script-should-ensure-prefix/), addresses [#8](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/8)
  - Recommended lengths are Prefix 6, ProjectId 20, StageId 6, Prefix+ProjectId combined 28, and Prefix+ProjectId+StageId combined 32. The warning names which values or combinations exceed them.
  - The warning is advisory. It never prompts, blocks, or changes exit codes.
  - It applies in interactive, `--skeleton`, and `--headless` modes. In headless mode the warning is written to standard error as `Warning:` lines, so standard output is unchanged.
  - Only parameters the selected template declares are checked. For example, service-role templates are checked for Prefix only, and storage templates are not checked for StageId.
  - Template validation still enforces the maximums (Prefix 8, ProjectId 26, StageId 8).

## v0.0.21 (2026-11-15)

### Fixed
- **Script: create_repo.py v0.2.1** - Fixed seeding of CodeCommit repositories from Windows (Git Bash), where files in subdirectories were committed at the repository root with backslashes in their names and `git checkout` failed with `invalid path` [Spec: 0-0-21-git-for-windows-bug-in-file-seeding](.kiro/specs/0-0-21-git-for-windows-bug-in-file-seeding/), addresses [#9](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/9)
  - Seeded file paths are now normalized to `/` separators on every platform before they are committed. Linux, macOS, and WSL output is unchanged.
  - Repositories already seeded from Windows are not repaired by this update. Delete and recreate them, or re-commit the files into the correct directories.
- **Script: create_repo.py v0.2.5** - Fixed intermittent `gh repo view` failures right after creating a GitHub repository (`Failed to get repository info`) [Spec: 0-0-21-issue-creating-github-repository-error-getting](.kiro/specs/0-0-21-issue-creating-github-repository-error-getting/), addresses [#1](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/1)
  - `gh repo view` is now retried up to 3 times with backoff (1s, 2s, 4s) before the script gives up
  - If seeding a GitHub repository fails, the script now asks "Delete repository? (y/N)" (default `N`) so a half-seeded repository can be removed
  - Added `--cleanup-on-failure` flag to delete the GitHub repository without a prompt when seeding fails, for headless/CI use
  - stderr from failed `gh` commands is now written to the log
  - Failures while downloading or extracting the seed source on the GitHub path (for example a `403 Forbidden` from S3) now also offer the same cleanup (or auto-delete with `--cleanup-on-failure`), so no repository is left behind
  - Temporary directories are now removed after a failed download (for example a `403 Forbidden` from S3) or a failed seeding run. Previously the directory created for the downloaded seed source, and the local clone used for GitHub seeding, could be left behind in the system temp directory. Removal happens after the repository cleanup prompt, never masks the original error, and does not change exit codes or messages.
  - Fixed an undefined variable in the GitHub repository creation error path. If `gh repo create` did not report success, the script printed `name 'e' is not defined` instead of a meaningful message. It now reports that the GitHub CLI did not report success.
  - A failed CodeCommit repository cleanup after a seeding failure no longer hides the original error. If deleting the repository fails, the script reports that it may need to be deleted manually and prints the `aws codecommit delete-repository` command (with `--profile` and `--region` when known). The delete is attempted once per run.
- **Script: create_repo.py v0.2.5** - Fixed binary and non-UTF-8 files in application starters being seeded as base64 text instead of their original bytes in both CodeCommit and GitHub repositories [Spec: 0-0-21-binary-and-non-utf-8-files-are-seeded-as-base64](.kiro/specs/0-0-21-binary-and-non-utf-8-files-are-seeded-as-base64/), addresses [#11](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/11)
  - File content is now kept as bytes from extraction through seeding. Text files are no longer decoded and re-encoded.
  - Extracted files are written as bytes, so on Windows existing CRLF line endings are no longer turned into `\r\r\n`.
  - Repositories already seeded from a starter that contained binary or non-UTF-8 files hold base64 text for those files. This update does not repair them. Delete and recreate them, or re-commit those files.
- **Library: gh_utils.py v0.2.0** - Added retry handling and stderr logging for GitHub CLI and git commands [Spec: 0-0-21-issue-creating-github-repository-error-getting](.kiro/specs/0-0-21-issue-creating-github-repository-error-getting/), addresses [#1](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/1)
  - Added `_retry_gh_command()` helper that runs a `gh` command with up to 3 retries and 1s, 2s, 4s backoff; `get_repository()` now uses it
  - stderr from failed `gh` and `git` commands is now logged at ERROR level
- **Library: gh_utils.py v0.2.0** - Fixed GitHub seeding writing files in text mode, which on Windows used the locale code page and rewrote line endings [Spec: 0-0-21-binary-and-non-utf-8-files-are-seeded-as-base64](.kiro/specs/0-0-21-binary-and-non-utf-8-files-are-seeded-as-base64/), addresses [#10](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/10) and [#11](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/11)
  - `create_init_commit` writes every file as bytes (a `str` is encoded as UTF-8) and clones with `core.autocrlf=false`, so the seeded files match the starter regardless of the user's git line-ending settings.
  - `create_branch_structure` writes the bootstrap README as UTF-8 with `\n` line endings on every platform.

### Security
- **Script: create_repo.py v0.2.6** - Rejected zip members that resolve outside the extraction directory [Spec: 0-0-21-create-repo-py-reject-zip-members-that-extract](.kiro/specs/0-0-21-create-repo-py-reject-zip-members-that-extract/), addresses [#12](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/12)
  - Zip member names that contain `..` segments or are absolute paths now stop the run with a clear error and exit status 1, instead of being written outside the temporary directory.
  - The repository is created before the zip is checked. When a zip is rejected, a CodeCommit repository is deleted. For GitHub, the existing "Delete repository? (y/N)" prompt or `--cleanup-on-failure` applies.
  - Archives whose members stay inside the extraction directory are unaffected.

## v0.0.20 (2026-09-22)

### Added
- **acme-defaults.json** - Added an example for PREFIX-defaults.json (This will only affect new installs, not updates from the update.py script)

### Updated
- **defaults.json** - Changed example values of parameters to match admin documentation (This will only affect new installs, not updates from the update.py script)

## v0.0.19 (2026-08-10)

### Added
- **Library: atlantis.py v0.2.0** - Added `SamconfigReader` for reading deploy configuration from samconfig TOML files [Spec: 0-0-19-yaml-cfn-tag-parsing-fix](.kiro/specs/0-0-19-yaml-cfn-tag-parsing-fix/)
  - `read_parameter_overrides()`, `read_deploy_params()`, and `read_atlantis_params()` merge the shared `atlantis`/`default` section with the active stage's `deploy.parameters` (stage values win)
  - Static `parse_parameter_overrides()` parses SAM CLI `parameter_overrides`/`tags` strings (both plain `Key=Value` and quoted `"Key"="Value"` forms, via `shlex.split`) into a dict

### Changed
- **Script: deploy.py v0.2.0** - Reworked the deploy path for S3-hosted templates that use `AWS::Include` [Spec: 0-0-19-yaml-cfn-tag-parsing-fix](.kiro/specs/0-0-19-yaml-cfn-tag-parsing-fix/)
  - Resolves CloudFormation parameter references (e.g. `${S3ModuleLocation}`) inside `AWS::Include` `Location` values to literal `s3://` URLs so CloudFormation can retrieve the included modules server-side
  - Deploys the resolved template via a boto3 CloudFormation change set (`TemplateBody`, automatically uploading to the artifact bucket and switching to `TemplateURL` when the template exceeds the 51,200-byte inline limit) instead of `sam deploy`, which previously failed to locate S3-hosted templates and their include artifacts
  - CloudFormation resolves `AWS::Include` and the `AWS::Serverless-2016-10-31` transform server-side, so no local `sam package` or module download is required
  - Templates without S3 includes are unaffected and continue to deploy through `sam deploy`
- **Script: deploy.py v0.2.0** - Added formatting, changeset confirmation, and progress output to the CloudFormation deploy branch [Spec: 0-0-19-add-formatting-and-confirmation-to-cfn-deploy](.kiro/specs/0-0-19-add-formatting-and-confirmation-to-cfn-deploy/)
  - Prints a colorized "Deploying with following values" summary (stack name, region, confirm changeset, capabilities, optional role ARN and deployment S3 bucket, parameter overrides, and tags) before creating the change set
  - Lists the change set (Action, LogicalResourceId, ResourceType, and Replacement/PhysicalResourceId when present) instead of dumping raw JSON, and gates execution behind a `y/N` confirmation prompt when `confirm_changeset` is enabled and not running headless; declining deletes the change set and exits non-zero
  - Replaces the silent boto3 stack waiter with a polling loop that prints the current stack status each interval, and shows a green success banner followed by a stack Outputs listing on completion
  - Empty change sets, the SAM deploy branch, and headless behavior are unchanged
- **Script: deploy.py v0.2.0** - Fixed YAML parsing failure for CloudFormation templates using short-form intrinsic tags [Spec: 0-0-19-yaml-cfn-tag-parsing-fix](.kiro/specs/0-0-19-yaml-cfn-tag-parsing-fix/)
  - Added module-level `_CfnLoader`, a PyYAML `SafeLoader` subclass with a catch-all `!` multi-constructor (using `deep=True`) that converts `!Sub`, `!Ref`, `!If`, `!GetAtt`, and all other CloudFormation short-form YAML tags into their long-form dict equivalents, so templates parse without `ConstructorError` and round-trip losslessly
  - `_has_s3_includes()` correctly detects `Fn::Transform: AWS::Include` S3 locations in templates that mix short-form tags, including `Location` values expressed as `Fn::Sub` or `Fn::Join` intrinsics

## v0.0.18 (2026-07-25)

### Added
- **Automatic dev-to-test Merge on Repository Creation** [Spec: 0-0-18-create-repo-auto-merge-test-branch](.kiro/specs/0-0-18-create-repo-auto-merge-test-branch/)
  - **Script: create_repo.py v0.2.0** - When a repository is seeded (via `--source` or a selected application starter), the seeded `dev` branch is now automatically merged into `test` so a test pipeline can be created immediately
  - Added `--skip-test-merge` opt-out flag to leave `test` unchanged; the merge only occurs when the repository is seeded
  - CodeCommit uses a server-side fast-forward merge; GitHub reuses the existing seed clone (no additional clone) and cleans it up afterward
  - Merge failures are non-fatal: the repository and its `dev` branch are preserved, and manual merge instructions are printed
  - On a successful merge, prints a follow-up hint for creating the test pipeline
  - **Library: gh_utils.py v0.1.0** - Added `GitHubUtils.merge_branches_fast_forward()` for fast-forward merging branches in a local clone
- **Script: config.py** - Extended `role_arn` support to `network` infrastructure type [Spec: 0-0-18-network-role-arn-support](.kiro/specs/0-0-18-network-role-arn-support/)
  - Network deployments now prompt for Role ARN during interactive configuration
  - Role ARN propagates to all environments in both `build_config()` and `build_config_headless()`
  - Role ARN included in skeleton generation for network deployments
  - New `NetworkServiceRoleArn` defaults key for persisting network-specific role ARN values
  - `set_future_defaults()` saves network role ARN under the correct key
  - Behavior is identical to existing `pipeline` and `storage` role ARN handling

### Fixed
- **Script: config.py** - Fixed `role_arn` not propagating to per-environment deploy parameters [Spec: 0-0-18-role-arn-propagation-fix](.kiro/specs/0-0-18-role-arn-propagation-fix/)
  - `role_arn` now included in `atlantis_default_deploy_parameters` for `pipeline` and `storage` infra types
  - Propagates correctly to all deployment environments in both `build_config()` and `build_config_headless()`
  - Eliminates redundant top-level `role_arn` entry in `config['atlantis']['deploy']['parameters']`
- **Script: config.py** - Fixed `role_arn` precedence so infra-specific `*ServiceRoleArn` defaults override a generic `role_arn` fallback [Spec: 0-0-18-role_arn-further-fix](.kiro/specs/0-0-18-role_arn-further-fix/), addresses [#3](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/3)
  - infra-specific key now wins over generic `role_arn` for pipeline/storage/network
  - generic `role_arn` is a read-only fallback and is no longer injected into defaults
  - interactive and headless paths consolidated onto a single `resolve_role_arn()` helper

## v0.0.17 (2026-06-01)

- **config.py**: Added headless skeleton mode for AI and CI/CD automation. Two new non-interactive execution modes:
  - `--skeleton` / `--skeleton-verbose`: Generates a pre-populated JSON configuration file in `local-init/` with defaults and (optionally) parameter metadata. Only prompts for template selection.
  - `--headless`: Reads a skeleton file, validates all parameters against template constraints, generates samconfig, performs git operations, and optionally triggers deployment — all without user prompts.
  - `--deploy`: When paired with `--headless`, automatically invokes `deploy.py --headless` after successful configuration.
- **deploy.py**: Added `--headless` flag that suppresses all prompts, auto-performs git pull/commit/push, and overrides `confirm_changeset` to false.
- **Shared**: Added `headless_git_pull()` and `headless_git_commit_and_push()` to the Git class for non-interactive git operations.
- Added `local-init/*` to `.gitignore` for temporary skeleton files.

## v0.0.16 (2026-04-03)

- **config.py v0.1.7/2026-03-26**: Fixed bug where if the template's parameter regex pattern was incorrect it would kill the script. Now it will gracefully ignore the bad pattern and still accept user data. The template will instead fail to deploy, however, at least user data is saved and it will be up to the platform team to fix the template.

## v0.0.11 (2025-08-27)

- Added delete.py script to delete pipelines and associated application stack
- Added git pull and pushes to config.py and deploy.py
- Added repository tags import to config.py

## v0.0.7 (2025-06-10)

Mostly stable. Still in Beta.

I'm going to go into a little more detail than usual.

- update.py (v0.1.5/2025-06-10): Fixed issue where the downloaded release zip file does not contain the `v` in front of the version number even if the release tag in GitHub has the `v`. This irregularity lies in GitHub and is a weird quirk that according to my conversation with GitHub Copilot is "undocumented but reproducible." This is even experienced when downloading a zip directly from the release page. The link will point to `<url>/v0.0.6.zip`, but the downloaded file will be `<repo-name>-0.0.6.zip` with files extracted to `<repo-name>-0.0.6.zip`.
- For the fix, GitHub Copilot recommended that instead of constructing the path beforehand, look inside the zip file and see what the actual path is. This should hopefully fix any future issue.

Below is GitHub Copilot's explanation. (Note: it says "This is a GitHub quirk for repositories with a dash (`-`) in the tag name" but there isn't a dash in the tag name, so there is still some inconsistencies as to why this happens.) However, I provide this information because:

1. GitHub Copilot admitted I was right :)
2. "This is not documented by GitHub, but is reproducible and widely observed." (so there could still be other quirks that need to be accounted for in the future)

### From GitHub Copilot

Thank you for the detailed info and the direct observation.

You are correct: **the downloaded file is named**  

```
atlantis-sam-config-scripts-0.0.6.zip
```
**even though the tag is `v0.0.6`.**

#### Why does this happen?

This is a GitHub quirk for repositories with a dash (`-`) in the tag name.

GitHub strips the leading `v` from the zip file and folder name **if the tag is in the format `vX.Y.Z`**.

- The actual tag in the repo is still `v0.0.6`.
- The zip file and extracted folder are named as if the tag is `0.0.6`.

**This is not documented by GitHub, but is reproducible and widely observed.**

#### What does this mean for your code?

Your code currently does:

```python
zipped_dir = f"{repo}-{tag}/"
```

If `tag` is `v0.0.6`, but the extracted folder is `atlantis-sam-config-scripts-0.0.6/`, your code will not find the right directory.

#### Summary

- GitHub sometimes strips the leading `v` from zip/folder names for tags like `v0.0.6`.
- Adjust your code to check for both possibilities.

## v0.0.6 (2025-06-09)

Mostly stable. Still in Beta.

- Fixed issue in update.py where if the AWS session token required a refresh, it would skip the requested pull

## v0.0.5 (2025-06-07)

Mostly stable. Still in Beta.

- Fixed issue in update.py where it was not pulling the latest changes from the organization's SAM config repository.
- Fixed issue in config.py where CodeCommit and Repository tags are being erroneously added to the tag prompts for the user even though they are automatically managed.
