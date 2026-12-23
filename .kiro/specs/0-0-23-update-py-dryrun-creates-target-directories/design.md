# Design: update.py Extracts Safely into the Repository, and --dryrun Changes Nothing

## Overview

The work changes one script, `cli/update.py` (8.3). No `cli/lib/` module and no other script changes. Tests, `docs/SCRIPT-GUIDE.md`, `README.md`, and `CHANGELOG.md` are updated (11.6). The design follows the locked decisions in [PLAN.md](PLAN.md) and the requirements in [requirements.md](requirements.md). Line numbers refer to `cli/update.py` at `d584dd4`.

| Piece | Kind | Purpose |
|-------|------|---------|
| `import shlex` | new import | Quotes the repository root in the restore text (5.2) |
| `DRYRUN_PULL_TEXT`, `DRYRUN_PUSH_TEXT` | new module constants | The two `(DRYRUN)` lines that replace the git steps (6.3) |
| `_escape_member_name(name, max_length=200)` | new private module function | `repr()` of a member name, cut to 200 characters (4.1) |
| `_resolve_member_path(base_dir, relative_name)` | new private module function | Resolved-path containment check (2.2 to 2.4) |
| `_get_extraction_failure_lines(failed_count, target_dirs, is_dryrun, repo_root)` | changed private module function | Restore text in the `git -C <root>` form (5.1 to 5.4) |
| `UpdateManager.update_from_zip()` | changed method | Loop body rewritten once: anchor, contain, filter, then create and write (1, 2, 3, 4) |
| `UpdateManager.get_github_repo_info()` | changed method | `Invalid GitHub repository URL` line redacted (7.1) |
| `UpdateManager.download_zip()` | changed method | `Downloading zip file from` lines redacted (7.2). Temporary file creation unchanged (6.4 SEC) |
| `main()` | changed function | Dry run skips both confirmations and every git write step, prints the two `(DRYRUN)` lines, and keeps a local-source zip (6.1 to 6.3, 6.9) |
| `parse_args()` `--dryrun` help, `EPILOG` | changed text | New `--dryrun` wording (6.8) and the `updates.source` warning (7.4) |

`GitOperationsManager` does not change. Every dry-run decision is made in `main()` (D1).

No argument, option, or flag is added or removed. `VERSION` stays `v0.2.1/2026-12-22` because the change lands on 2026-12-22 (11.1). If it lands later, it becomes `v0.2.2/<date>`.

## Current vs. target flow of `main()`

```text
Today (normal run and --dryrun)          Target, normal run           Target, --dryrun
---------------------------------------  ---------------------------  ------------------------------------
parse_args()                             unchanged                    unchanged
branch check                             unchanged                    unchanged
construct managers                       unchanged                    unchanged
header                                   unchanged                    unchanged
confirm_update()   ("Type 'UPDATE'")     unchanged                    skipped
pull_changes()     (prompt, git pull)    unchanged                    ConsoleAndLog.info(DRYRUN_PULL_TEXT)
  pull failed -> continue prompt         unchanged                    not reachable
download_zip()                           unchanged                    unchanged (sign-in, temp download)
final_confirm_update() ("CONTINUE")      unchanged                    skipped
update_from_zip()                        new loop                     new loop (writes nothing)
finally: remove zip_loc                  unchanged                    removed only for GitHub or S3
not updated -> "Update failed!", 1       unchanged                    unchanged
"Update completed successfully!"         unchanged                    unchanged (8.1)
push_changes() (status/add/commit/push)  unchanged                    ConsoleAndLog.info(DRYRUN_PUSH_TEXT), return 0
```

The branch check stays immediately after `parse_args()` (8.2).

## Module helpers

### `_escape_member_name()` (4.1)

A module function next to `_redact()`, with the same body as `RepositoryCreator._escape_member_name()` in `cli/create_repo.py`. `create_repo.py` does not change (2.2).

```python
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
```

Ordinary names gain quotes in output (`Extracting 'lib/a.py' to 'lib/a.py'`). PLAN.md Section 8 accepts this.

### `_resolve_member_path()` (2.2 to 2.4)

```python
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
```

How each 2.3 case is caught:

| Relative name (target `cli`) | `(base / name).resolve()` | Result |
|------------------------------|---------------------------|--------|
| `lib/a.py` | `<root>/cli/lib/a.py` | contained |
| `` (the `cli/` entry) | `<root>/cli` | contained, then skipped by extension (2.4) |
| `../cli-other/x.py` | `<root>/cli-other/x.py` | `ValueError` (sibling prefix) |
| `../../evil.py` | `<root>/../evil.py` | `ValueError` (above the root) |
| `/etc/x.py` (member `cli//etc/x.py`) | `/etc/x.py` (`/` with an absolute right side discards the base) | `ValueError` (absolute) |
| `link/x.py`, where `<root>/cli/link` is a symlink to `/tmp` | `/tmp/x.py` | `ValueError` (symlink) |

`Path.resolve()` with the default `strict=False` reads the file system to follow symlinks but creates nothing, so the check is safe in a dry run (3.3, 6.5). `Path.is_relative_to` needs Python 3.9; `create_repo.py` already uses it.

The helper takes no member name for its message. The `Failed to extract` line in the loop already names the member, escaped (4.2).

### `_get_extraction_failure_lines()` (5.1 to 5.4)

`repo_root` is added as the last positional argument. The function stays pure.

```python
def _get_extraction_failure_lines(failed_count: int, target_dirs: List[str],
                                  is_dryrun: bool, repo_root: Path) -> List[str]:
    lines = [f"Failed to extract {failed_count} file(s) from the zip."]
    if not is_dryrun:
        root = shlex.quote(str(repo_root))
        lines.append(f"To restore the working tree, run: git -C {root} checkout -- {' '.join(target_dirs)}")
        lines.append(f"Then run 'git -C {root} status' to find new untracked files added by the update.")
    return lines
```

The target directories are not quoted. `_validate_args()` limits them to `docs` and `cli`. The docstring example becomes:

```text
>>> _get_extraction_failure_lines(2, ['docs', 'cli'], False, Path('/srv/my repo'))
['Failed to extract 2 file(s) from the zip.',
 "To restore the working tree, run: git -C '/srv/my repo' checkout -- docs cli",
 "Then run 'git -C '/srv/my repo' status' to find new untracked files added by the update."]
```

The second line keeps today's outer single quotes, so a root that needs quoting shows nested quotes. The command inside them is still the correct shell text, and the guide shows the plain form (11.3).

## `UpdateManager.update_from_zip()` (1.1 to 4.3)

The outer structure stays: the `Updating from zip file:` line, the `zipped_dir` detection, the outer `try`/`except` that prints `Error updating from zip: ...` and returns `False` (3.5), and the failure count after the loop. The loop body is replaced.

```python
try:
    repo_root = Git.get_repo_root()
    # One resolved base per target directory (2.1)
    base_dirs = {target_dir: (repo_root / target_dir).resolve() for target_dir in self.target_dirs}

    with zipfile.ZipFile(zip_location, 'r') as zip_ref:
        # ... zipped_dir detection unchanged ...
        print(f"Zipped dir: {_escape_member_name(zipped_dir)}")
        ConsoleAndLog.info(f"Extracted directory: {_escape_member_name(zipped_dir)}")
        ConsoleAndLog.info(f"Target directories: {self.target_dirs}")

        for file_info in zip_ref.filelist:
            for target_dir in self.target_dirs:
                src_dir = zipped_dir + target_dir + '/'
                if not file_info.filename.startswith(src_dir):
                    continue
                try:
                    relative_name = file_info.filename[len(src_dir):]

                    # 1. Containment, before the extension check (2.5)
                    dest = _resolve_member_path(base_dirs[target_dir], relative_name)

                    shortened_path = _escape_member_name(str(Path(*Path(file_info.filename).parts[-2:])))
                    dest_shortened_path = _escape_member_name(str(Path(*dest.parts[-2:])))

                    # 2. Extension (3.1)
                    if not self.is_allowed_file(file_info.filename):
                        ConsoleAndLog.info(f"Skipping file based on extension: {shortened_path}")
                        continue

                    # 3. Dry run: report only, create nothing (3.3)
                    if self.dryrun:
                        ConsoleAndLog.info(f"Would extract {shortened_path} to {dest_shortened_path} (DRYRUN)")
                        continue

                    # 4. Normal run: parent directory immediately before the write (3.2)
                    ConsoleAndLog.info(f"Extracting {shortened_path} to {dest_shortened_path}")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zip_ref.open(file_info) as source, open(dest, 'wb') as target:
                        target.write(source.read())

                except Exception as e:
                    ConsoleAndLog.error(
                        f"Failed to extract {_escape_member_name(file_info.filename)}: {_redact(str(e))}"
                    )
                    Log.error(f"Error occurred at:\n{_redacted_traceback()}")
                    failed_count += 1
except Exception as e:
    ...  # unchanged (3.5)

if failed_count > 0:
    for line in _get_extraction_failure_lines(failed_count, self.target_dirs, self.dryrun, repo_root):
        ConsoleAndLog.error(line)
    return False
return True
```

Notes:

- **Anchor (1.1, 1.2, 1.3).** Every destination is under `Git.get_repo_root()`. The current directory is never read, and `os.chdir` is not called. `repo_root` is set inside the outer `try`, and the code after the loop only runs when the `try` completed, so `repo_root` is always bound there.
- **`dest.parent`.** For a contained destination other than the base itself, the parent is the base or a directory inside it. `mkdir(parents=True)` creates the missing levels, including the target directory itself for a top-level file such as `cli/x.py` (3.2). Nothing is created for the base itself, because the base is only reached by directory entries, which are skipped by extension.
- **Directory entries (3.4).** `cli/`, `cli/lib/`, and other names that end in `/` have no allowed extension, so they are logged as `Skipping file based on extension` (unchanged, PLAN.md Section 7) and create nothing. A directory that exists only as an empty entry is no longer created. The docstring says so.
- **The `Extracting` line moves before `mkdir`.** Today it is printed before the write, after `makedirs`. Printing it before `mkdir` keeps the line, its text, and its order relative to the write, and a `mkdir` failure is then reported right under it as `Failed to extract`.
- **A destination that is a directory.** A member such as `cli/lib.py/..` resolves to the base. If a contained member with an allowed name points at an existing directory, `open()` raises `IsADirectoryError`, which is a per-file failure, as today.
- **Escaping (4.2, 4.3).** The six lines in 4.2 print only escaped values. `zipped_dir` is escaped too (A1), so a local or S3 zip prints `Zipped dir: ''`. Exception text still goes through `_redact()`. `OSError.__str__` shows the file name with `repr()`, so a traceback for a failed write does not carry raw control characters either.
- **No `abspath`.** `os.path.abspath` and the string-prefix check are removed (2.2). `os` stays imported for other uses.

Docstring changes (11.2): the summary says that files are written under `<repository root>/<target dir>` whatever the current directory; that a member whose resolved destination leaves its target directory (by `..`, an absolute name, a sibling prefix, or a symlink) is a per-file failure; that parent directories are created only for files that are written, so a dry run, a skipped member, a rejected member, and an empty directory entry create no directory; and that member names are escaped in output. Args, Returns, and the existing "raises nothing" note stay.

## `main()` (6.1 to 6.3, 6.6, 6.7, 6.9)

New module constants, next to `COMMIT_FAILED_TEXT` (6.3):

```python
DRYRUN_PULL_TEXT = "Would pull the latest changes from this repository (DRYRUN)"
DRYRUN_PUSH_TEXT = f"Would commit the changes and push them to {REQUIRED_BRANCH} (DRYRUN)"
```

Both are printed and logged with `ConsoleAndLog.info`, like the `Would extract ... (DRYRUN)` line.

Changes inside the outer `try`, in order:

```python
# 6.1: no "Type 'UPDATE'" in a dry run
if not args.dryrun and not git_manager.confirm_update():
    ConsoleAndLog.info("Update cancelled by user.")
    return 1

# 6.2, 6.3: no pull prompt, no git pull, no "Continue despite git pull failure?"
if args.dryrun:
    ConsoleAndLog.info(DRYRUN_PULL_TEXT)
else:
    pull_result = git_manager.pull_changes()
    if pull_result is PullOutcome.FAILED:
        ...  # unchanged

try:
    zip_loc = update_manager.download_zip()
    ...  # False check unchanged

    # 6.1: no "Type 'CONTINUE'" in a dry run
    if not args.dryrun and not git_manager.final_confirm_update():
        return 1

    is_updated = update_manager.update_from_zip(zip_loc)
except ...:
    ...  # unchanged
finally:
    # 6.9: a dry run removes only the temporary file of a GitHub or S3 download
    is_kept_local_zip = args.dryrun and update_manager.src_type == "local"
    if zip_loc and not is_kept_local_zip and os.path.exists(zip_loc):
        ...  # removal and "Temporary zip file removed" lines unchanged

if not is_updated:
    ...  # "Update failed!", return 1, unchanged

click.echo(Colorize.success("\nUpdate completed successfully!"))
Log.info("Update completed successfully!")

# 6.2, 6.3: no git status, add, commit, or push in a dry run
if args.dryrun:
    ConsoleAndLog.info(DRYRUN_PUSH_TEXT)
    return 0

push_result = git_manager.push_changes()
...  # unchanged
```

- **Exit statuses (6.6).** A clean dry run returns 0. A per-file failure or unreadable zip makes `update_from_zip()` return `False`, so the run returns 1. A failed download returns 1. Ctrl+C and `click.Abort` still reach the outer handler and return 1.
- **Local-source zip (6.9).** `download_zip()` returns `self.source` for a local source, so the `finally` would delete the admin's file. The new condition skips removal for a local source in a dry run, on every exit path through the `finally` (success, failure, and `KeyboardInterrupt`). `update_manager` is always bound there, because it is constructed before the inner `try`. A normal run keeps today's removal (Out of Scope).
- **Normal run (6.7).** Every normal-run branch is the same code as today. Only the `if args.dryrun` guards are added.
- **Docstring (11.2).** The `main()` summary gains: "With `--dryrun`, skips both confirmations, `git pull`, and the commit and push, and prints a `(DRYRUN)` line in place of each git step. A local-source zip is kept." Returns gains: "A dry run returns 0 when every member would extract."

## Temporary zip (6.4, SEC-REQUIREMENTS-REQ-9-SEM-377-1)

No code change. `download_zip()` creates the file with `tempfile.NamedTemporaryFile(suffix='.zip', delete=False)`, which uses `tempfile.mkstemp`: the file is opened with `O_CREAT | O_EXCL` (exclusive creation), the name has a random component (unpredictable), and the mode is `0o600` (owner only; checked on this workstation with Python 3.12). The design keeps that call and adds a test that pins the behavior (see Testing).

## Redaction (7.1 to 7.3)

Two call sites change. `_redact()` and its patterns do not.

```python
# get_github_repo_info(), today at :398
ConsoleAndLog.error(f"Invalid GitHub repository URL {_redact(source)}")

# download_zip(), today at :449-450
click.echo(Colorize.output_with_value("Downloading zip file from ", _redact(self.source)))
Log.info(f"Downloading zip file from {_redact(self.source)}")
```

The `raise Exception("Invalid GitHub repository URL")` after the first line carries no source and stays.

## Help text (6.8, 7.4)

The `--dryrun` text becomes the same sentence in the `EPILOG` flag list and in `parser.add_argument('--dryrun', help=...)`:

```text
Show what would be extracted. Does not prompt, pull, write files or directories, commit, or push.
```

The old sentence `Perform all actions (including git) but do not update files from zip.` is removed from both places.

The `Settings (defaults/settings.json):` block gains one line after its first sentence:

```text
"updates.source" is printed and written to cli/logs/. It must not contain tokens, passwords, or access keys.
```

The line names no URL form (7.5).

## Error handling

| Condition | Behavior |
|-----------|----------|
| Member not contained (any extension) | `Failed to extract '<member>': Attempted path traversal in zip file`, counted, nothing created, extraction continues |
| Member skipped by extension | `Skipping file based on extension: '<a/b>'`, not counted, nothing created |
| `mkdir` or write fails in a normal run | `Failed to extract ...` with the redacted error, counted |
| Zip cannot be opened or read | `Error updating from zip: ...`, `False` (unchanged) |
| Any per-file failure, normal run | Count line and the two `git -C <root>` restore lines, `False` |
| Any per-file failure, dry run | Count line only, `False` |

## Testing strategy

All tests run under `cli/requirements-test.txt` with no AWS, network, or real git, and rely on the autouse `branch_check` fixture (10.1).

### `tests/test_update_from_zip.py` (10.2, 10.3, 10.8)

Fixture changes. The `console` fixture creates `tmp_path/'root'` and `tmp_path/'cwd'`, patches `update.Git.get_repo_root` to return the resolved root, and `chdir`s to `cwd`. `_make_zip` writes to `tmp_path/'zips'/update.zip`, outside both. A `_tree(path)` helper returns every file and directory under a path, so "nothing created" assertions compare a snapshot taken before the call with one taken after.

Existing tests move their expected paths from `tmp_path/'cli'` to `root/'cli'`. The restore-text assertions change to the 5.2 form. These are the only assertion changes (10.8).

New `update_from_zip()` cases:

| Case | Assertion |
|------|-----------|
| Normal run, `cli/lib/sub/a.py` and `docs/b.md` | Files under `root`, nested parents created; `cwd` is empty |
| Dry run, same members plus a skipped `.png` and `cli/../cli-other/x.py` | `root` and `cwd` trees unchanged (no directory, no file) |
| Normal run, `cli/img/p.png` | `root/cli/img` does not exist |
| Normal run, `cli/../../evil.py` | No directory created for it |
| `cli/../cli-other/x.py` and `docs/../docs2/y.md`, normal and dry (parametrized) | Two failures, `False`, `root/cli-other` and `root/docs2` absent |
| `cli//etc/x.py` (absolute relative name) | One failure, nothing written outside `root` |
| Run from `root/cli` | Same files at the same paths as a run from `root`; no `root/cli/cli` |
| Member `cli/x\x1b[31m.py` | The `Extracting` and `Skipping` or `Failed` messages passed to `ConsoleAndLog` contain `\\x1b` and not `\x1b`; same for `Zipped dir:` (capsys) with a GitHub-style zip whose top directory holds the character |
| Empty directory entry `cli/empty/` | `root/cli/empty` not created, not a failure |
| Root with a space (`tmp_path/'my root'`) and a traversal member | Error lines equal the 5.2 text with `shlex.quote` output |

Because `ConsoleAndLog` writes the same string to the console and the log, asserting on the mock's messages covers both outputs (4.2).

New helper unit tests:

- `_get_extraction_failure_lines()`: both target directories, one target directory, a dry run (count line only), and a root that needs quoting (5.2 to 5.4).
- `_resolve_member_path()`: contained name, empty name returns the base (2.4), sibling prefix, above the root, absolute name, and a symlink inside the base that points outside. The symlink test is skipped when `os.symlink` raises `OSError` or `NotImplementedError` (Windows without the privilege).
- `_escape_member_name()`: an ordinary name, a control character, and a 500-character name that comes back at 200 characters ending with `...` (4.1).

### `tests/test_update_exit_status.py` (10.4 to 10.6, 10.9)

`TestEntryPoint.test_entry_point_exit_status` is the only flow test that runs the real `update_from_zip()`. It gains `patch.object(Git, 'get_repo_root', return_value=<tmp root>)`, where `Git` is `lib.gitops.Git`. The `runpy` namespace imports the same class from `sys.modules`, so the patch applies there, like the existing `branch_check` patch. It also patches `lib.tools.Colorize.prompt` and `click.confirm` with `side_effect=AssertionError(...)`. Assertions for the `--headless --dryrun` run (10.5):

- exit status as today (0 for the applied case, 1 for the failed download)
- `run_mock` was not called with `git pull`, `git status`, `git add`, `git commit`, or `git push` (in practice, not called at all)
- the tmp root has no `cli/` or `docs/` directory, and `cwd` is empty; the comment that the dry run "may create the empty target directory" and its file-only filter are removed
- `_snapshot_cli_files()` is unchanged (kept, 10.4)

New `TestDryRun` class, with `UpdateManager` mocked as in the rest of the file:

| Test | Setup | Assertion |
|------|-------|-----------|
| Interactive dry run, clean extraction | `['update.py', '--dryrun']`, prompts fail the test if called | Returns 0; `confirm_update` and `final_confirm_update` spies not called; `run_mock` not called; `DRYRUN_PULL_TEXT` and `DRYRUN_PUSH_TEXT` passed to `ConsoleAndLog.info` |
| Interactive dry run, per-file failure | `update_from_zip.return_value = False` | Returns 1; no git call; `DRYRUN_PUSH_TEXT` not printed |
| Headless dry run, clean | `['update.py', '--headless', '--dryrun']` | Returns 0; no git call |
| Local source kept: clean, failure, `KeyboardInterrupt` (parametrized) | `src_type = 'local'`, `download_zip` returns a zip in `tmp_path`, `update_from_zip` returns `True`, `False`, or raises `KeyboardInterrupt` | Zip exists with the same bytes; return 0, 1, 1; `Temporary zip file removed` not in the output and not logged |
| GitHub source in a dry run | `src_type = 'github'` | Zip removed, `Temporary zip file removed` printed |
| Normal run, local source | `src_type = 'local'`, no `--dryrun` | Zip removed, as today (Out of Scope) |

Existing `TestMainExitStatus` tests use a `MagicMock` manager, whose `src_type` is not `'local'`, so their removal behavior is unchanged.

### `tests/test_update_redaction.py` (10.7)

- `download_zip()` with `self.source = 'https://github.com/o/r/archive/refs/heads/main.zip?token=SECRET'` and `requests.get` failing: neither capsys output nor the `Log.info` calls contain `SECRET`, and both contain `Downloading zip file from`.
- `get_github_repo_info('https://github.com/ghp_' + 'a' * 36)`: raises, and the `ConsoleAndLog.error` message contains `Invalid GitHub repository URL` and `***`, not the token. `ConsoleAndLog` prints and logs the same string, so one assertion covers both.

### `tests/test_update_download_zip.py` (6.4 SEC)

One new test, skipped on Windows: a GitHub download with `requests.get` patched to succeed returns a path whose mode is `0o600`, and two downloads return different names under `tempfile.gettempdir()`.

### Existing tests (10.8)

All existing tests pass. The only changed assertions are the current-directory paths and restore text in `test_update_from_zip.py` and the dry-run assertions in `test_entry_point_exit_status`.

## Versioning, changelog, and docs

### `VERSION` (11.1)

Unchanged: `v0.2.1/2026-12-22`. If the change lands after 2026-12-22, `v0.2.2/<date>`, and the CHANGELOG entries name `v0.2.2`.

### `CHANGELOG.md` (11.5)

Entries are added under `## v0.0.23 (unreleased)`. Existing text is not edited. Each entry names `Script: update.py v0.2.1`, links `[Spec: 0-0-23-update-py-dryrun-creates-target-directories](.kiro/specs/0-0-23-update-py-dryrun-creates-target-directories/)`, and says "addresses [#N](...)".

- `### Security`, #22: members are checked against their resolved destination, so `cli/../cli-other/x.py` and similar sibling-prefix names are rejected as per-file failures; members that leave `cli/` or `docs/` through a symlink are now rejected; member names are escaped in console and log output.
- `### Security`, #24: the `Downloading zip file from` and `Invalid GitHub repository URL` lines are redacted; `docs/SCRIPT-GUIDE.md`, `README.md`, and `update.py -h` warn not to put tokens, passwords, or access keys in URLs; redaction only catches known forms.
- `### Fixed`, #23: files always go to the repository's `cli/` and `docs/`, whatever the current directory; the restore lines print a `git -C <root>` form.
- `### Fixed`, #25: no directories for dry runs, skipped members, rejected members, or empty directory entries; a dry run no longer prompts, pulls, commits, or pushes, and prints two `(DRYRUN)` lines instead (headless CI jobs that used `--dryrun` to pull or push stop doing so); a dry run no longer deletes a local-source zip.
- First-run note (under the #25 entry): the run that installs this fix still runs the old code, so run it from the repository root without `--dryrun`.
- Admin action (under the #25 entry), listing only:

  ```bash
  # Run at the root of your SAM config repository, on main
  # Empty directories left by earlier dry runs and skipped members
  find cli docs -type d -empty
  # Committed trees from runs started in cli/
  git ls-files -- 'cli/cli/*' 'cli/docs/*'
  ```

  plus a sentence that stray `cli/` and `docs/` trees may exist in any directory `update.py` was run from, and that the update does not delete any of these.

### `docs/SCRIPT-GUIDE.md` (11.3, 11.4)

`update.py` section:

- The paragraph about pulling and pushing gains: "Files always go to the repository's target directories (`cli/` and `docs/` by default), whatever directory you run the script from."
- New `### Dry run` subsection: `./cli/update.py --dryrun` checks AWS credentials first, as a normal run does, and starts an SSO sign-in if they have expired, whatever the source is, then downloads the zip to the system temporary directory and removes it afterward, lists each member it would extract or skip, and writes the log under `cli/logs/`. It does not ask for confirmation, pull, create or change files or directories, commit, or push, and it does not delete a local-source zip. It exits 0 when every member would extract and 1 otherwise.
- `### Exit status`: the restore block stays in the plain form (`git checkout -- docs cli`, `git status`), with "Run these at the root of your SAM config repository. The script prints the same commands in a `git -C <repository root>` form that works from any directory."
- The shared warning below, plus: "`update.py` redacts credentials it recognizes in the lines that print the source, but redaction only catches known forms. `update.py` downloads GitHub sources without signing in, so a GitHub source must be public."

`create_repo.py`, `config.py`, and `deploy.py` sections each get the shared warning, as a blockquote after the usage block:

> **Warning**: URLs and locations you give the scripts (`--source`, `updates.source`, template locations) are printed and written to `cli/logs/`. CI systems keep console output. Do not put tokens, passwords, or access keys in a URL. Use your AWS CLI profile for `s3://` locations and your GitHub CLI login for GitHub.

No new page is added (11.4).

### `README.md` (11.4)

The `### Updates` section, which documents `defaults/settings.json`, gets the same warning after the settings JSON. `README.md` reaches new installs only. Existing installs get the warning through `docs/` and `update.py -h`.

`AGENTS.md` and `AGENTS-FOR-END-USE.md` do not change (11.6).

## Verification (12.1 to 12.5)

The implementing agent runs the test suite only. The maintainer runs the 12.1 to 12.4 checks in a scratch clone of a SAM config repository on `main` before release. The agent does not run `update.py` against, or push to, a real SAM config repository without the maintainer's go-ahead (12.5).

## Design decisions beyond the requirements

| # | Decision | Why |
|---|----------|-----|
| D1 | Dry-run handling lives in `main()`. `GitOperationsManager` is unchanged | Passing `dryrun` into `GitOperationsManager` would need new falsy outcome members (`SKIPPED`) and their mapping in `main()`. Guards in `main()` keep every dry-run decision in one place and leave `tests/test_update_git_outcomes.py` untouched |
| D2 | Helpers are module functions, not `UpdateManager` methods | Matches `_redact()` and `_get_extraction_failure_lines()` in the same file, and they can be tested without building a manager |
| D3 | `_resolve_member_path()` does not resolve `base_dir` again | 2.1 asks for the base once per target directory. An unresolved base fails closed (rejects), it cannot let a member escape |
| D4 | `repo_root` is the last parameter of `_get_extraction_failure_lines()` | Smallest change to existing positional calls |
| D5 | The local-zip rule keys on `update_manager.src_type == "local"` | `download_zip()` returns the configured path only for a local source. Comparing paths would also work, but the source type states the intent |
| D6 | The `update.py` part of the docs says GitHub sources must be public | 11.4's "use the GitHub CLI login for GitHub" fits `create_repo.py`. `update.py` uses unauthenticated `requests.get` calls, so saying it uses the GitHub CLI login would be wrong |
| D7 | The `DRYRUN_*` texts are module constants | Tests compare the exact text, as with `COMMIT_FAILED_TEXT` |

## Observations for follow-up issues

These are outside this spec and are not changed by it.

- **`Update completed successfully!` in a dry run.** 8.1 keeps the message, so a dry run prints it before `DRYRUN_PUSH_TEXT`. A dry-run-specific wording would read better. It needs a requirement change.
- **`EPILOG` exit-status block.** It still shows `git checkout -- <target_dirs>` without saying where to run it. The printed lines and the guide cover this; the epilog text is unchanged under 8.1.
- **Local-source zip deleted after a normal run.** Still the open spin-off from the #19 spec (its PLAN.md S1).
- **Spin-offs from PLAN.md Decision 15**: the `~/downloaded.zip` help example, the warning in the Atlantis documentation repository, and a shared redaction helper in `cli/lib/`.

## Requirements traceability

| Requirement | Design element | Tests |
|-------------|----------------|-------|
| 1.1 to 1.3 | `repo_root` and `base_dirs` in `update_from_zip()` | normal run, run from `root/cli`, `cwd` empty |
| 2.1 to 2.5 | `base_dirs`, `_resolve_member_path()`, check order | helper unit tests, sibling, absolute, above-root cases |
| 3.1 to 3.5 | loop order, `dest.parent.mkdir`, docstring | dry-run tree, skipped, rejected, empty entry, not-a-zip |
| 4.1 to 4.3 | `_escape_member_name()`, the six output lines | escape unit tests, control-character case |
| 5.1 to 5.4 | `_get_extraction_failure_lines()` | helper tests, quoted-root case |
| 6.1 to 6.3 | `main()` guards, `DRYRUN_*` | `TestDryRun`, entry-point test |
| 6.4, SEC-REQUIREMENTS-REQ-9-SEM-377-1 | `download_zip()` unchanged, `mkstemp` semantics | `test_update_download_zip.py` mode and name test |
| 6.5 | loop (no writes in a dry run), `main()` (no git) | dry-run tree, entry-point test |
| 6.6, 6.7 | `main()` | `TestDryRun`, existing `TestMainExitStatus` |
| 6.8 | `--dryrun` help, `EPILOG` | review |
| 6.9 | `is_kept_local_zip` in the `finally` | local-source parametrized test, GitHub case |
| 7.1 to 7.3 | two redacted call sites | `test_update_redaction.py` |
| 7.4, 7.5 | `EPILOG` settings line | review |
| 8.1 to 8.3 | only `cli/update.py` changes | existing suite |
| 9.1 to 9.3 | no cleanup code; CHANGELOG first-run note | review |
| 10.1 to 10.9 | Testing strategy | all |
| 11.1 to 11.6 | Versioning, changelog, and docs | review |
| 12.1 to 12.5 | Verification | manual |
