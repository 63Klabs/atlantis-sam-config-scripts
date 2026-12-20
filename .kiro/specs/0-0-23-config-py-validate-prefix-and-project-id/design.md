# Design: Validate Prefix, ProjectId, and StageId Arguments Before They Are Used in File Paths

## Overview

The name rule lives in `cli/lib/atlantis.py` as two constants and three static methods on `Utils`. `config.py`, `deploy.py`, and `delete.py` call one of them at the top of `main()`, before any git, AWS, or file access. `config.py` also gets a pure comparison function for headless mode and two small edits to its prompts.

| Piece | Location | Kind | Purpose |
|-------|----------|------|---------|
| `NAME_ARGUMENT_PATTERN`, `NAME_ARGUMENT_RULE_TEXT` | `cli/lib/atlantis.py` | module constants | The name rule and its error sentence, defined once (Requirements 1.1, 1.6, 1.8) |
| `Utils.is_valid_name_argument(value)` | `cli/lib/atlantis.py` | pure static method | Whole-string match of one value (1.3, 6.1, 6.4) |
| `Utils.get_name_argument_errors(prefix, project_id, stage_id=None)` | `cli/lib/atlantis.py` | pure static method | One message per invalid name argument (1.2 to 1.7) |
| `Utils.exit_on_name_argument_errors(prefix, project_id, stage_id=None)` | `cli/lib/atlantis.py` | static method | Logs each message and exits 1 with `Error:` lines. Shared by the three `main()` functions (2.2, 3.2, 4.2) |
| `get_skeleton_name_mismatches(parameter_values, parameters, prefix, project_id, stage_id)` | `cli/config.py` | pure function | Lines describing skeleton/argument mismatches (5.2 to 5.5) |

Call sites:

| Script | Where | What |
|--------|-------|------|
| `config.py` | `main()`, after `validate_mode_flags(args)` (`cli/config.py:3317`) | `Utils.exit_on_name_argument_errors(...)` |
| `config.py` | `ConfigManager._validate_args` (`:187`) | `get_name_argument_errors`, raise `click.UsageError` |
| `config.py` | `run_headless_mode`, before the length warnings (`:3139`) | `get_skeleton_name_mismatches`, exit 1 on any line |
| `config.py` | `prompt_for_parameters` (`:328`) | `is_valid_name_argument` on non-empty `Prefix`/`ProjectId`/`StageId` |
| `config.py` | `prompt_for_stage_id` (`:2342`) | `is_valid_name_argument` on a new stage name |
| `deploy.py` | `main()`, after `parse_args()` (`cli/deploy.py:1562`) | `Utils.exit_on_name_argument_errors(...)` |
| `delete.py` | `main()`, after `parse_args()` (`cli/delete.py:694`) | `Utils.exit_on_name_argument_errors(...)` |
| `delete.py` | `StackDestroyer._validate_args` (`:73`) | `get_name_argument_errors`, raise `click.UsageError` |

Template validation (`validate_parameter`, `validate_all_parameters`, `validate_atlantis_deploy_params`) and the 0-0-22 length warnings are not modified (7.3). No argument or option is added (7.2).

## Current vs. target flow

```text
config.py main()                         Target
-------------------------------------    -----------------------------------------------------
parse_args()                             (unchanged)
validate_mode_flags(args)                (unchanged)
                                         Utils.exit_on_name_argument_errors(prefix, project_id, stage_id)
route: skeleton / headless / interactive (unchanged)

run_skeleton_mode()                      (unchanged; os.makedirs(local-init) now runs only after the check)

run_headless_mode()                      Target
-------------------------------------    -----------------------------------------------------
Git.headless_git_pull()                  (unchanged; only reached with valid arguments)
ConfigManager(...)                       (_validate_args also runs the name check)
read skeleton, get template parameters   (unchanged)
validate_all_parameters ... exit         (unchanged; the comparison does not run when this exits)
parameter_values = skeleton[...]         (unchanged)
                                         lines = get_skeleton_name_mismatches(parameter_values, parameters, args...)
                                         if lines: Log.error each, sys.exit("Error: skeleton file does not match ...")
show_name_length_warnings(...)           (unchanged)
build_config_headless, save_config ...   (unchanged)

deploy.py main()                         Target
-------------------------------------    -----------------------------------------------------
parse_args()                             (unchanged)
                                         Utils.exit_on_name_argument_errors(prefix, project_id, stage_id)
Log.info(argv), git pull, TemplateDeployer (unchanged)

delete.py main()                         Target
-------------------------------------    -----------------------------------------------------
parse_args()                             (unchanged)
                                         Utils.exit_on_name_argument_errors(prefix, project_id, stage_id)
Log.info(argv), banner, StackDestroyer   (unchanged; _validate_args also runs the name check)
```

## Constants (`cli/lib/atlantis.py`)

Placed after the imports, before the `Tag Utilities` section. `import re` is added to the standard-library imports (the module does not import it today).

```python
# Allowlist for the prefix, project_id, and stage_id arguments. These values are
# joined into paths under samconfigs/, defaults/, and local-init/, so anything
# that could act as a path separator, a parent reference, a drive letter, or a
# control character must be rejected before a path is built. Lowercase letters,
# digits, and dashes match every Atlantis template and S3 bucket naming.
# This is a path-safety rule only. Templates still apply their own
# AllowedPattern, MinLength, and MaxLength when the values are validated.
NAME_ARGUMENT_PATTERN = r'^[a-z0-9][a-z0-9-]*$'
NAME_ARGUMENT_RULE_TEXT = (
    "must contain only lowercase letters, digits, and dashes, "
    "must not start with a dash, and must not be empty"
)
_NAME_ARGUMENT_REGEX = re.compile(NAME_ARGUMENT_PATTERN)
```

`NAME_ARGUMENT_RULE_TEXT` is the rule text from the Terminology section, character for character. A test pins it. The pattern is not read from any settings file, defaults file, argument, or environment variable (1.1).

## `Utils.is_valid_name_argument`

```python
@staticmethod
def is_valid_name_argument(value) -> bool:
```

Returns `isinstance(value, str) and _NAME_ARGUMENT_REGEX.fullmatch(value) is not None`.

- `fullmatch` is required (1.3). `re.match(NAME_ARGUMENT_PATTERN, 'acme\n')` matches because `$` accepts a trailing newline. `re.fullmatch` returns `None` for the same input (checked under the project's Python 3.12.3).
- Non-`str` input, including `None`, returns `False` without raising (1.7).
- No I/O, no logging, no exit.

Docstring example:

```python
>>> Utils.is_valid_name_argument('my-app')
True
>>> Utils.is_valid_name_argument('bad/name')
False
```

## `Utils.get_name_argument_errors`

```python
@staticmethod
def get_name_argument_errors(prefix, project_id, stage_id=None) -> List[str]:
```

Steps:

1. `errors = []`.
2. If not `Utils.is_valid_name_argument(prefix)`: append `f"prefix {NAME_ARGUMENT_RULE_TEXT}"`. This covers `None` and `''` (1.5).
3. Same for `project_id` with the name `project_id`.
4. If `stage_id is None or stage_id == 'default'`: skip (omitted stage, 1.4). Otherwise, if not valid, append `f"stage_id {NAME_ARGUMENT_RULE_TEXT}"`. An empty string is not skipped, so it is reported.
5. Return `errors`, in the order `prefix`, `project_id`, `stage_id` (1.2).

The messages hold only the argument name and the rule text, never the value (1.6, PLAN.md D4). The method has no side effects (1.7).

Docstring example:

```python
>>> Utils.get_name_argument_errors('acme', 'my-app', 'test')
[]
>>> Utils.get_name_argument_errors('bad/name', 'my-app')
['prefix must contain only lowercase letters, digits, and dashes, must not start with a dash, and must not be empty']
```

## `Utils.exit_on_name_argument_errors`

```python
@staticmethod
def exit_on_name_argument_errors(prefix, project_id, stage_id=None) -> None:
```

```python
errors = Utils.get_name_argument_errors(prefix, project_id, stage_id)
if not errors:
    return
for message in errors:
    Log.error(message)
sys.exit('\n'.join(f"Error: {message}" for message in errors))
```

- `sys.exit` with a string writes the string to standard error and ends the process with status 1. This is the mechanism `validate_mode_flags` already uses (`cli/config.py:2936-2945`), so the three scripts report argument errors the same way (2.2, PLAN.md D5).
- `Log.error` writes to the log file only (`cli/lib/logger.py:128`), so nothing is printed twice. `Log` and `sys` are already imported in `atlantis.py`.
- In tests, `SystemExit.code` is the joined string. Tests assert that `code` is a `str` whose lines each start with `Error: `, which is how exit status 1 is observed without a subprocess.

The three `main()` functions share this method so the log-and-exit behavior cannot drift between scripts. It is the only new method that has side effects, and it is kept separate from `get_name_argument_errors` so that 1.7 holds for the method the requirements name.

## Call sites

### `config.py` `main()`

```python
args = parse_args()
validate_mode_flags(args)
Utils.exit_on_name_argument_errors(args.prefix, args.project_id, args.stage_id)

# Route to skeleton or headless mode if flags are set
```

`Utils` is already imported (`cli/config.py:35`). `main()` wraps its body in `except Exception`, and `SystemExit` is not an `Exception` subclass, so the exit passes through unchanged. Because the check precedes routing, a rejected run has not reached `os.makedirs(local_init_dir)` (`:2968`), `Git.headless_git_pull()` (`:3067`), `ConfigManager`, or `DefaultsLoader` (2.1, 2.3). `args.stage_id` is `None` when omitted, which the method skips.

### `ConfigManager._validate_args`

Appended after the two existing checks, which stay unchanged:

```python
name_errors = Utils.get_name_argument_errors(self.prefix, self.project_id, self.stage_id)
if name_errors:
    raise click.UsageError('\n'.join(name_errors))
```

It runs after the `infra_type` check (2.4). It is placed after the service-role check too, so a service-role run with an invalid `project_id` still shows the existing `project_id must be one of [...]` message first. `self.stage_id` is already `'default'` when omitted (`:115`), which the method skips. In normal runs `main()` has already rejected bad arguments, so this check covers other constructors of `ConfigManager`.

### `config.py` `run_headless_mode`

Inserted after `parameter_values` is extracted (`:3131-3137`) and before `show_name_length_warnings` (`:3139`):

```python
# The skeleton was found by the arguments, so they are the source of truth for
# names. A differing skeleton value would split the samconfig: paths and the
# stack name follow the arguments while parameter_overrides follow the skeleton.
mismatch_lines = get_skeleton_name_mismatches(
    parameter_values, parameters,
    args.prefix, args.project_id, args.stage_id
)
if mismatch_lines:
    for line in mismatch_lines:
        Log.error(line)
    sys.exit('\n'.join(["Error: skeleton file does not match the arguments:"]
                       + [f"  {line}" for line in mismatch_lines]))
```

- The validation exit at `:3126` comes first, so the comparison does not run when validation fails (5.1).
- The exit is before `build_config_headless`, `_headless_auto_save_defaults`, `save_config`, the skeleton `unlink`, and `Git.headless_git_commit_and_push`. No samconfig, defaults file, or commit is written, and the skeleton file is kept (5.6, R4).
- The comparison uses `args`, not `config_manager` attributes. `ConfigManager.__init__` copies `args` into the instance unchanged (except `None` to `'default'` for the stage), so the values are the same in real runs. Using `args` keeps the check independent of the class-attribute patches in the existing headless tests.
- With matching values the function returns `[]` and the flow continues exactly as before (5.7).

### `get_skeleton_name_mismatches` (`cli/config.py`)

Module-level function, placed after `show_name_length_warnings`, next to the other headless helpers.

```python
def get_skeleton_name_mismatches(parameter_values, parameters, prefix, project_id, stage_id) -> List[str]:
```

Steps:

1. Treat a `parameter_values` that is not a `dict` as `{}` and a `parameters` of `None` as `{}`.
2. `is_stage_omitted = stage_id is None or stage_id == 'default'`.
3. For each `(param, argument_name, argument_value)` in `('Prefix', 'prefix', prefix)`, `('ProjectId', 'project_id', project_id)`, `('StageId', 'stage_id', stage_id)`:
   1. If `param` is not in `parameters`, skip it (5.2).
   2. `skeleton_value = parameter_values.get(param)`. If it is `None` or `''`, skip it (5.3). This keeps an empty `Prefix` for `template-storage-s3-artifacts` working.
   3. If `param == 'StageId'` and `is_stage_omitted`: append the `StageId` mismatch line, then `Pass stage_id as the fourth argument.`, and continue (5.5, PLAN.md D7).
   4. If `skeleton_value != argument_value`: append `f"Parameter '{param}' in the skeleton file does not match the {argument_name} argument."` (5.4).
4. Return the lines.

The lines never contain either value (5.4, PLAN.md D4). The function has no I/O, so it can be tested without mocks.

A non-string skeleton value (for example a JSON number) compares unequal to the string argument and is reported as a mismatch. Template validation normally rejects such values earlier.

Example:

```python
>>> get_skeleton_name_mismatches({'Prefix': 'acme', 'ProjectId': 'other'},
...                              {'Prefix': {}, 'ProjectId': {}}, 'acme', 'myapp', 'dev')
["Parameter 'ProjectId' in the skeleton file does not match the project_id argument."]
```

### `prompt_for_parameters` (`cli/config.py:328`)

One check is added between `validate_parameter` and the existing branch:

```python
validation_result = self.validate_parameter(value, param_def)
if (validation_result.get("valid", False)
        and value
        and param_name in ('Prefix', 'ProjectId', 'StageId')
        and not Utils.is_valid_name_argument(value)):
    validation_result = {"valid": False, "reason": f"{param_name} {NAME_ARGUMENT_RULE_TEXT}"}
if validation_result.get("valid", False):
    ...  # existing store and attribute updates, unchanged
else:
    ...  # existing "Invalid value for <param>", reason, "Enter ? for help, ^ to exit"
```

- Turning the result into a failure reuses the existing error branch, which prints `Invalid value for <param>`, the reason line, and the `Enter ? for help, ^ to exit` hint, then loops back to the prompt (6.2). The reason line is the parameter name followed by the rule text, for example `Prefix must contain only lowercase letters, digits, and dashes, must not start with a dash, and must not be empty`. It does not contain the value.
- The store and the `self.prefix`, `self.project_id`, `self.stage_id` updates are in the valid branch, so a rejected value changes nothing (6.1, 6.2).
- `value` is `''` after the `-` entry, and the `and value` term skips the check, so empty values keep their current handling (6.3).
- For Atlantis templates the `AllowedPattern` rejects these values first, so the new check only adds behavior for templates without a strict pattern. Copy mode (typing a different valid `Prefix` or `ProjectId`) is unchanged (7.3).
- `NAME_ARGUMENT_RULE_TEXT` is added to the `from lib.atlantis import ...` line (`:35`).

### `prompt_for_stage_id` (`cli/config.py:2341-2346`)

```python
while True:
    stage_id = Colorize.prompt("Enter a name for the new stage", next_logical_stage, str)
    if not stage_id:
        click.echo(Colorize.error("Stage name cannot be empty"))
    elif not Utils.is_valid_name_argument(stage_id):
        click.echo(Colorize.error(f"stage_id {NAME_ARGUMENT_RULE_TEXT}"))
    else:
        break
```

The empty-name message and its order are unchanged (6.4). A stage picked from the list by `Utils.make_selection_from_list` bypasses this loop and is not checked (6.5, R5). The docstring `Notes` gain one line stating the rule.

### `deploy.py` `main()`

```python
args = parse_args()
Utils.exit_on_name_argument_errors(args.prefix, args.project_id, args.stage_id)
Log.info(f"{sys.argv}")
```

The import line becomes `from lib.atlantis import DefaultsLoader, SamconfigReader, Utils` (`cli/deploy.py:121`). The check precedes `Git.headless_git_pull()` / `Git.prompt_git_pull()` (`:1567-1570`) and `TemplateDeployer` (`:1573`), whose constructor creates the AWS session (3.1, 3.2). `stage_id` defaults to `'default'` in `deploy.py`, which the method skips. `TemplateDeployer` has no `_validate_args` and does not get one, because the requirements do not ask for it.

### `delete.py` `main()` and `StackDestroyer._validate_args`

```python
args = parse_args()
Utils.exit_on_name_argument_errors(args.prefix, args.project_id, args.stage_id)
Log.info(f"{sys.argv}")
```

The check precedes the divider, the `!!! CAUTION !!!` box (`cli/delete.py:704`), and `StackDestroyer` (4.1, 4.2). `stage_id` is a required positional in `delete.py`, so it is always checked.

`StackDestroyer._validate_args` gains the same three lines as `ConfigManager._validate_args`, after the `infra_type` check (4.3). The import line becomes `from lib.atlantis import DefaultsLoader, Utils` (`:26`).

## Error handling

| Situation | Behavior |
|-----------|----------|
| Any name argument invalid, any script, any mode | One `Error: <arg> <rule text>` line per invalid argument on stderr, exit 1, one `Log.error` per message. No git, AWS, or file access except the log (2.2, 2.3, 3.2, 4.2) |
| `stage_id` omitted (`None`, or `'default'` in `deploy.py`) | Not checked (1.4) |
| `stage_id` is `''` | Reported (1.4, R3) |
| `ConfigManager` or `StackDestroyer` built directly with a bad name | `click.UsageError` with the messages joined by newlines (2.4, 4.3) |
| Headless: skeleton name differs from its argument | `Error: skeleton file does not match the arguments:` plus indented lines on stderr, exit 1, skeleton kept (5.4, 5.6) |
| Headless: skeleton name empty or missing, or not declared | Not compared (5.2, 5.3) |
| Headless: validation fails | Existing validation exit. The comparison does not run (5.1) |
| Interactive: typed `Prefix`/`ProjectId`/`StageId` breaks the rule | Existing invalid-value block with the rule reason, prompt again, nothing stored (6.2) |
| Interactive: new stage name breaks the rule | `stage_id <rule text>` error, prompt again (6.4) |

## Logging

- Argument rejections: one `Log.error` per message, without values (D4).
- Headless mismatches: one `Log.error` per line, without values. The requirements do not ask for this. It is added so a failed pipeline run leaves a record in `cli/logs`, and it is safe because the lines hold no values (G4).
- Interactive re-prompts are not logged, matching the existing invalid-value branch.

## Testing strategy

Tests run under the existing pytest and Hypothesis setup in `cli/requirements-test.txt`, with no AWS, git, or network access (8.1). Baseline: 609 tests collected and passing in `tests/` and `cli/lib/` at `050dae4`.

### `tests/test_name_argument_validation.py` (new)

| Test group | Covers |
|------------|--------|
| Valid names: `acme`, `my-app`, `a`, `0abc`, `test`, `pipeline`, `storage`, `network` return `[]` | 8.2, 1.2 |
| Invalid values in each position: `bad/name`, `bad\name`, `..`, `/tmp/x`, `c:`, `Acme`, `my_app`, `my.app`, `my app`, `-acme`, `acme\n` | 8.2, 1.3 |
| `prefix`/`project_id` of `''` and `None` are reported; `stage_id` of `None` and `'default'` are not; `stage_id` of `''` is | 8.2, 1.4, 1.5 |
| Several invalid arguments: count and order `prefix`, `project_id`, `stage_id` | 8.2, 1.2 |
| `NAME_ARGUMENT_RULE_TEXT` pinned; each message is `f"{name} {NAME_ARGUMENT_RULE_TEXT}"` | 1.6 |
| No message contains the value, using `'ev\x1b[31mil\n'` in each position | 8.3, 1.6 |
| `is_valid_name_argument` returns `False` for `None`, `''`, and non-`str` input | 1.7 |
| Property: `get_name_argument_errors` never raises for `st.one_of(st.none(), st.text())` in all three positions | 8.4, 1.7 |
| Property: a value is reported exactly when an independent oracle says it is invalid. The oracle is written with string membership (`value[0] in LOWER_DIGITS and all(c in LOWER_DIGITS + '-' for c in value)`), not the regex, so it does not share a bug with the implementation | 8.4, 1.2 |
| Property: every accepted value, drawn from `st.from_regex(NAME_ARGUMENT_PATTERN, fullmatch=True)`, gives `(base / 'samconfigs' / value / value).resolve()` and `(base / 'local-init' / f"{value}-{value}.json").resolve()` that are `is_relative_to(base.resolve())` | 8.4 |
| `exit_on_name_argument_errors`: returns `None` for valid input; for invalid input raises `SystemExit` whose `code` lines each start with `Error: `, and calls `Log.error` once per message (patched) | 2.2 |
| `get_skeleton_name_mismatches` unit cases: each parameter mismatch line text; empty and missing values pass; undeclared parameters skipped; omitted stage with non-empty `StageId` gives the two lines in order; omitted stage with empty `StageId` passes; non-`dict` `parameter_values` returns `[]`; no line contains a value | 5.2 to 5.5 |
| `ConfigManager._validate_args` and `StackDestroyer._validate_args` on instances built with `__new__`: invalid name raises `click.UsageError` with the message; bad `infra_type` and the service-role `project_id` check keep their existing messages | 8.8, 2.4, 4.3 |

Hypothesis settings follow `tests/test_validation.py` (`@settings(max_examples=100)`).

### Flow tests (new, same file or `tests/test_name_argument_flow.py`)

| Flow | Approach | Covers |
|------|----------|--------|
| `config.py` interactive, `--skeleton`, `--headless` | Patch `sys.argv` with `prefix` `bad/name`, plus `config.Git`, `config.ConfigManager`, `config.DefaultsLoader`, and `config.os.makedirs`. Call `main()`, expect `SystemExit` with `Error: prefix ...`. Assert `Git.headless_git_pull`, `Git.prompt_git_pull`, `ConfigManager`, `DefaultsLoader`, and `os.makedirs` were not called | 8.5, 2.1 to 2.3 |
| `deploy.py`, with and without `--headless` | Patch `sys.argv`, `deploy.Git`, `deploy.TemplateDeployer`. Expect `SystemExit`. Assert neither git pull nor `TemplateDeployer` was called | 8.6, 3.1 |
| `delete.py` | Patch `sys.argv`, `delete.StackDestroyer`, `delete.Colorize.box_error`. Expect `SystemExit`. Assert neither was called | 8.7, 4.1 |
| Headless mismatch for `Prefix`, `ProjectId`, `StageId` | Reuse the `_run_headless` patch stack from `tests/test_name_length_flow.py`. Expect `SystemExit` with the heading and the line. Assert `build_config_headless`, `save_config`, and `Git.headless_git_commit_and_push` were not called, and the skeleton `unlink` was not called | 8.9, 5.4, 5.6 |
| Headless empty or missing `Prefix`; undeclared `StageId` with a differing skeleton value; matching values | Same stack. Assert `save_config` called once | 8.9, 5.3, 5.2, 5.7 |
| Headless omitted stage | `args.stage_id=None`, `ConfigManager.stage_id` patched to `'default'`, skeleton under `deployments.default` with `StageId: 'test'`. Expect both lines | 8.9, 5.5 |
| Headless validation failure | `validate_all_parameters` returns a failure and `config.get_skeleton_name_mismatches` is patched. Assert the existing validation exit and that the patch was not called | 8.9, 5.1 |
| Interactive typed values | `ConfigManager.__new__`, attributes set, `Colorize.prompt` patched with a side effect that returns `'Bad_Name'` then `'acme'` and records `self.prefix` at the second call. Parameter definition with no `AllowedPattern`, so `validate_parameter` accepts both. Assert the invalid-value block was printed, the recorded attribute was the original value, and the result is `'acme'`. Repeat for `ProjectId` and `StageId` (with `defaults['StageId']` set, because the `StageId` branch reads it at `:346`) | 8.10, 6.1, 6.2 |
| Interactive empty value | Prompt returns `'-'` for `Prefix`. Assert `is_valid_name_argument` (patched as a spy) was not called | 8.10, 6.3 |
| `prompt_for_stage_id` | `local_config` with stages, `Utils.make_selection_from_list` returns `None`, prompt returns `'Bad/Stage'` then `'beta'`. Assert one rule error and result `'beta'`. A second test returns an existing stage from the list and asserts no check | 8.10, 6.4, 6.5 |

### Existing tests that encode the removed behavior

Four existing tests run headless mode with a skeleton `Prefix` that differs from the `prefix` argument (`acme`). Decision 3 makes that an error, so they will exit 1 after this change:

| Test | Skeleton `Prefix` | Change |
|------|-------------------|--------|
| `tests/test_integration_round_trip.py::TestFullRoundTrip::test_modified_prefix_propagates_to_save_config` (`:123`) | `newprefix` | Pass `_make_headless_args(prefix='newprefix')`. The test still proves that the skeleton value reaches `build_config_headless` and `save_config`. Update the docstring to say the argument matches |
| `tests/test_integration_round_trip.py::TestModifiedValuePropagation::test_changed_prefix_reaches_build_config_headless` (`:372`) | `newprefix` | Same |
| `tests/test_name_length_flow.py::TestHeadlessWarns::test_long_prefix_warns_on_stderr_only_and_saves` (`:259`) | `acmecorp` | Pass `args=_make_headless_args(prefix='acmecorp')` to `_run_headless` |
| `tests/test_name_length_flow.py::TestHeadlessMissingStageId::test_missing_stage_id_completes_without_stage_id_line` (`:305`) | `acmecorp` | Same |

This conflicts with Requirement 8.11 ("All existing tests SHALL continue to pass"). The tests assert behavior that Requirement 5.4 removes, so they cannot pass unchanged. Requirement 8.11 needs an amendment that names these four tests and states that only their arguments change, not their assertions. The list was found by searching every test that calls `run_headless_mode` for skeleton values that differ from the arguments. The implementation task runs the full suite to confirm that no other test is affected.

Other existing tests are not affected by inspection: every `main()` and `run_*_mode` test uses `acme`, `acmecorp`, `myapp`, and `dev`, and tests that use generated names (`tests/test_config_role_arn.py`) build `ConfigManager` with `__new__`, which skips `_validate_args`.

## Versioning, changelog, and docs

| Item | Change | Requirement |
|------|--------|-------------|
| `cli/config.py` `VERSION` | `v0.2.0/2026-11-15` to `v0.2.1/<date>` | 9.1 |
| `cli/deploy.py` `VERSION` | `v0.2.0/2026-08-06` to `v0.2.1/<date>` | 9.1 |
| `cli/delete.py` `VERSION` | `v0.0.3/2025-08-26` to `v0.0.4/<date>` | 9.1 |
| `cli/lib/atlantis.py` `VERSION` | `v0.2.0/2026-08-06` to `v0.3.0/<date>` (new public constants and methods) | 9.1 |
| `CHANGELOG.md` | `### Security` under `## v0.0.23 (unreleased)`. One entry per script and one for `Library: atlantis.py v0.3.0`, each linking this spec and #18, with the content listed in 9.2 | 9.2 |
| `docs/SCRIPT-GUIDE.md` | `config.py` section (`:25`): the name rule, the headless match rule with the empty-`Prefix` exception, and that typed values are checked. `deploy.py` (`:49`) and `delete.py` (`:124`) sections: the name rule | 9.3 |
| `EPILOG` in `cli/config.py` | Two lines under `Notes:` after the `--skeleton-verbose wins` line (`:2866`), shown below | 9.4 |
| Docstrings | Google style with Args, Returns, and Example on the three `Utils` methods and `get_skeleton_name_mismatches`; constant comment as above | 9.5 |
| `README.md`, `AGENTS-FOR-END-USE.md` | No change. Neither states a name rule | 9.6 |

`EPILOG` lines:

```text
    prefix, project_id, and stage_id must contain only lowercase letters, digits, and dashes, and must not start with a dash.
    In --headless mode, Prefix, ProjectId, and StageId in the skeleton file must match the arguments. An empty Prefix is allowed.
```

The `delete.py` and `deploy.py` `EPILOG` texts are not changed, because the requirements name only `config.py`.

All changes stay in `cli/`, `docs/`, `tests/`, and `CHANGELOG.md`, so `update.py` delivers the user-facing files (9.6).

## Coordination with sibling specs

`0-0-23-review-skeleton-creation-and-headless-for-config` also edits `run_headless_mode`, and `0-0-23-ensure-scripts-are-running-on-the-main-branch` will likely add a check near the git pull in all three `main()` functions. Both have only an ISSUE.md today. Whichever lands second rebases. The name check should stay first after argument parsing, because a branch check runs git, and git should not run on a rejected argument.

## Design decisions beyond the requirements

These refine the requirements. They can be vetoed before tasks are written.

| # | Decision | Why |
|---|----------|-----|
| G1 | Add `Utils.is_valid_name_argument(value)` and `NAME_ARGUMENT_RULE_TEXT` as public names | The prompt checks need a single-value check and the bare rule text with a parameter name in front. Requirement 1.8 allows the constant and rule text to be shared. Without them the prompts would call `get_name_argument_errors` with dummy arguments |
| G2 | Add `Utils.exit_on_name_argument_errors` and use it in all three `main()` functions | One implementation of log-and-exit instead of three copies. Keeps `get_name_argument_errors` free of side effects (1.7) |
| G3 | The typed-value check turns the validation result into a failure and reuses the existing error branch | Gives the exact output 6.2 asks for with one inserted `if` and no change to the store branch |
| G4 | Headless mismatch lines are also written with `Log.error` | Leaves a record for pipeline runs. Lines hold no values |
| G5 | The headless comparison reads `args`, not `config_manager` attributes | Same values in real runs. Keeps existing tests that patch `ConfigManager` class attributes from interfering |
| G6 | In `ConfigManager._validate_args` the name check runs after the service-role check | A service-role run with a bad `project_id` keeps its existing, more specific message |
| G7 | Four existing tests get matching arguments | They assert behavior that 5.4 removes. Needs the 8.11 amendment described above |

## Requirements traceability

| Requirement | Design section |
|-------------|----------------|
| 1.1 | Constants |
| 1.2 to 1.7 | `Utils.is_valid_name_argument`, `Utils.get_name_argument_errors` |
| 1.8 | Overview; every call site uses the `Utils` methods or the constants |
| 2.1 to 2.3 | Call sites: `config.py` `main()`; `Utils.exit_on_name_argument_errors` |
| 2.4 | Call sites: `ConfigManager._validate_args` |
| 3.1, 3.2 | Call sites: `deploy.py` `main()` |
| 4.1 to 4.3 | Call sites: `delete.py` |
| 5.1, 5.6, 5.7 | Call sites: `run_headless_mode` |
| 5.2 to 5.5 | `get_skeleton_name_mismatches` |
| 6.1 to 6.3 | Call sites: `prompt_for_parameters` |
| 6.4, 6.5 | Call sites: `prompt_for_stage_id` |
| 7.1 to 7.4 | Overview; Current vs. target flow (no other changes) |
| 8.1 to 8.10 | Testing strategy |
| 8.11 | Testing strategy: existing tests that encode the removed behavior (needs amendment) |
| 9.1 to 9.6 | Versioning, changelog, and docs |
| 10.1 to 10.4 | Manual verification by the maintainer, described in the requirements |
