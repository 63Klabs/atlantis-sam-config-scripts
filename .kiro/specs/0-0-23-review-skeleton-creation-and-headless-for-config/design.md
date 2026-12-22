# Design: Skeleton and Headless Parameters Match the Template, and config.py Stops Writing Defaults

## Overview

The work changes two scripts and one sample file. No `cli/lib/` file changes.

- `cli/config.py`: `generate_skeleton()` builds `parameter_overrides` from the template's `parameters` dict. `validate_all_parameters()` reports undeclared parameters. A new module function formats the `Error: validation failed:` lines. The defaults writers and their two call sites are deleted.
- `cli/deploy.py`: `_cfn_deploy_packaged()` reads the declared names from the resolved template, sends only declared parameters to `create_change_set`, and warns about the rest. Three new module functions and one new method hold the logic.
- `defaults/pipeline/sample.defaults.json`: `DeployBucket` is removed.

| Piece | Location | Kind | Purpose |
|-------|----------|------|---------|
| `generate_skeleton()` | `cli/config.py` `ConfigManager` | changed method | Output keys are the declared parameters, in template order (1.1 to 1.5) |
| `validate_all_parameters()` | `cli/config.py` `ConfigManager` | changed method | Reports undeclared parameters with `is_undeclared: True` and no `value` (2.1, 2.2) |
| `UNDECLARED_PARAMETER_HINT` | `cli/config.py` | module constant | The trailing hint line text (2.4) |
| `get_validation_error_lines(failures)` | `cli/config.py` | new pure module function | Builds the lines of the `Error: validation failed:` message (2.3 to 2.5) |
| `run_headless_mode()` | `cli/config.py` | changed function | Uses `get_validation_error_lines()`; no longer calls `_headless_auto_save_defaults()` (2.6, 3.3, 3.6) |
| `save_config()` | `cli/config.py` `ConfigManager` | changed method | No longer calls `check_for_default_json()` (3.2, 3.3) |
| Defaults writers | `cli/config.py` | deleted | `check_for_default_json`, `set_future_defaults`, `read_defaults_file`, `write_defaults_file`, `_headless_auto_save_defaults` (3.4) |
| `_read_declared_parameter_names(template_text)` | `cli/deploy.py` | new pure module function | Declared names from the top-level `Parameters` mapping; raises `ValueError` (4.1, 4.7) |
| `_split_declared_parameters(params, declared_names)` | `cli/deploy.py` | new pure module function | Kept parameters and dropped keys, both in samconfig order (4.2) |
| `_get_undeclared_parameter_warning(dropped, infra_type, prefix, project_id, stage_id)` | `cli/deploy.py` | new pure module function | The warning text (4.3) |
| `TemplateDeployer._warn_undeclared_parameters(dropped)` | `cli/deploy.py` | new method | Writes the warning to stderr or the console, and the log (4.3, 4.4) |
| `TemplateDeployer._cfn_deploy_packaged()` | `cli/deploy.py` | changed method | Reads names, filters, warns, then continues as before (4.1 to 4.8) |

No argument, option, flag, or `-h` text changes (6.1).

## Current vs. target flow

```text
config.py --skeleton                     Target
-------------------------------------    -----------------------------------------------------
merge stage defaults, defaults           (unchanged: the merge builds `merged`)
  hierarchy, samconfig, Prefix/
  ProjectId/StageId into one dict
add template Default for missing         replaced: build output from `parameters` in template
  declared names (extras kept)             order, merged value or Default or ''

config.py --headless                     Target
-------------------------------------    -----------------------------------------------------
1  Git.headless_git_pull()               (unchanged)
2  ConfigManager(...)                    (unchanged)
3  read skeleton                         (unchanged)
4  resolve template                      (unchanged)
5  get_template_parameters()             (unchanged)
6  validate_all_parameters()             undeclared names are failures
   (undeclared skipped)
7  validate_atlantis_deploy_params()     (unchanged)
   exit on failures                      lines from get_validation_error_lines()
   skeleton name comparison              (unchanged)
   name length warnings                  (unchanged)
8  build_config_headless()               (unchanged)
9  _headless_auto_save_defaults()        removed
10 save_config()                         no defaults prompts or writes
11 delete skeleton                       (unchanged)
12 Git.headless_git_commit_and_push()    (unchanged)
13 --deploy: deploy.py --headless        (unchanged)

config.py interactive                    Target
-------------------------------------    -----------------------------------------------------
... build_config()                       (unchanged)
save_config()                            no defaults prompts or writes
  -> check_for_default_json()            removed
Git.git_commit_and_push()                (unchanged)

deploy.py _cfn_deploy_packaged()         Target
-------------------------------------    -----------------------------------------------------
parse parameter_overrides                (unchanged)
                                         read template text, get declared names (exit 1 on error)
                                         split into kept and dropped; warn if any dropped
build cfn_parameters from all            build cfn_parameters from kept only
parse tags                               (unchanged)
read template body                       moved up (same file, read once)
size check / S3 upload                   (unchanged)
values summary                           lists kept parameters only
describe_stacks, create_change_set, ...  (unchanged)
```

## `cli/config.py`

### `generate_skeleton()`

The merge block stays as it is up to and including the `Prefix`, `ProjectId`, and `StageId` assignments. The local variable that holds the merge is renamed from `parameter_overrides` to `merged_parameter_overrides` so it cannot be mistaken for the output. The final "ensure all template parameters" loop is replaced:

```python
# Build the output from the template's declared parameters only, in template
# order. Keys from stage defaults, the defaults hierarchy, or the samconfig
# that the template does not declare are dropped: CloudFormation rejects
# them on the change-set path, and headless mode now rejects them too.
parameter_overrides = {}
for param_name, param_def in parameters.items():
    if param_name in merged_parameter_overrides:
        parameter_overrides[param_name] = merged_parameter_overrides[param_name]
    else:
        parameter_overrides[param_name] = (param_def or {}).get('Default', '')
```

- `param_def or {}` handles a declared key with an empty or `None` definition (Terminology, R2). The current code would raise on `None`.
- The `atlantis` section, `applyTemplateUpdateIfAvailable`, `stack_name`, `s3_prefix`, `tags`, and `_parameter_metadata` code is not touched (1.5).
- A merged value of `None` or `''` counts as "the merged result has that key", which matches today's `if param_name not in parameter_overrides` test (1.3).

Docstring update (8.4), added after the summary line:

```text
parameter_overrides contains exactly one key for each parameter the template
declares, in template order. Each value is taken from the merge of
stage-derived defaults, the defaults hierarchy, the existing samconfig stage,
and the Prefix, ProjectId, and StageId arguments (later sources win). A
declared parameter missing from the merge gets the template Default, or ''
when the template has none. Keys the template does not declare are left out.
```

### `validate_all_parameters()`

```python
for param_name, value in parameter_overrides.items():
    if param_name not in parameters:
        failures.append({
            'parameter': param_name,
            'reason': 'Parameter is not declared by the template.',
            'is_undeclared': True,
        })
        continue

    param_def = parameters[param_name]
    if not param_def:
        # Declared with an empty definition: there are no constraints to check.
        continue

    result = self.validate_parameter(str(value), param_def)
    ...  # unchanged constraint failure
```

- The undeclared failure has no `value` key, so no formatter can print the value by mistake (2.2, 2.3).
- Constraint failures keep `parameter`, `value`, and `reason` and have no `is_undeclared` key. Every consumer reads the flag with `failure.get('is_undeclared', False)`, so the failure dicts built by `validate_atlantis_deploy_params()` and by existing tests need no change.
- The loop still covers every stage under `deployments` (2.1).
- A declared parameter with an empty definition is skipped as before. Only the reason it is skipped changes.

Docstring: replace "Iterates over all parameter_overrides ... calls validate_parameter() for each" with a statement that undeclared keys are reported as failures, and document the two failure shapes under `Returns:`:

```text
Returns:
    List[Dict]: Failures in skeleton order. Empty when everything is valid.
        A constraint failure has keys parameter, value, and reason.
        An undeclared parameter failure has keys parameter, reason, and
        is_undeclared (True), and no value key, so its value is never shown.
```

### `UNDECLARED_PARAMETER_HINT` and `get_validation_error_lines()`

Placed with the other headless helpers, before `get_name_length_warnings()`:

```python
UNDECLARED_PARAMETER_HINT = (
    "Remove the undeclared parameters from the skeleton file, "
    "or rerun config.py with --skeleton to create a new one."
)


def get_validation_error_lines(failures: List[Dict]) -> List[str]:
    """Build the lines of the headless validation error message.

    Args:
        failures: Failures from validate_all_parameters() followed by those
            from validate_atlantis_deploy_params().

    Returns:
        List[str]: 'Error: validation failed:' followed by one line per
        failure, indented by two spaces, in input order. An undeclared
        parameter line names the parameter without its value. When at least
        one undeclared parameter is present, UNDECLARED_PARAMETER_HINT is
        added as the last line, indented by two spaces. An empty input
        returns an empty list.

    Example:
        >>> get_validation_error_lines([
        ...     {'parameter': 'DeployBucket', 'reason': '...', 'is_undeclared': True}])
        ['Error: validation failed:',
         "  Parameter 'DeployBucket' is not declared by the template.",
         '  Remove the undeclared parameters from the skeleton file, or rerun config.py with --skeleton to create a new one.']
    """
```

Behavior:

| Failure | Line |
|---------|------|
| `is_undeclared` true | `  Parameter '<Name>' is not declared by the template.` |
| otherwise | `  Parameter '<Name>' value '<value>': <reason>` (current format, 2.5) |

The hint is appended once, after all failure lines (R1).

### `run_headless_mode()`

The failure block becomes:

```python
all_failures = param_failures + deploy_param_failures
if all_failures:
    sys.exit('\n'.join(get_validation_error_lines(all_failures)))
```

`sys.exit` with a string writes it to standard error and exits 1, as today (2.6). Because the exit is before the skeleton name comparison, nothing later runs: no samconfig, no commit, no deploy, and the skeleton file is not deleted.

The `_headless_auto_save_defaults(config_manager, config)` call and its two comment lines are removed. The comment about `save_config()` mutating `parameter_overrides` goes with them.

New docstring step list (3.6):

```text
1. Git pull (automatic, exits on failure)
2. Initialize ConfigManager
3. Read and parse skeleton file from local-init/
4. Resolve template (check for update if applyTemplateUpdateIfAvailable == "y")
5. Get template parameters via get_template_parameters()
6. Validate ALL parameters, including parameters the template does not
   declare, and atlantis deploy parameters. Collect all errors, exit 1 if any
7. Compare skeleton Prefix/ProjectId/StageId with the arguments
8. Show name length warnings (advisory)
9. Call build_config_headless() with pre-validated values
10. Call save_config()
11. Delete skeleton file
12. Git commit & push (automatic, exits on failure)
13. If --deploy: invoke deploy.py --headless via subprocess

config.py never writes files under defaults/.
```

The inline step comments (`# 8.`, `# 10.`, and so on) are renumbered to match.

### `save_config()`

The `self.check_for_default_json(...)` call and its comment are removed. Nothing else in the method changes. The docstring becomes:

```text
Save configuration to the samconfig file.

Writes the header, the atlantis section, and each deployment section,
converting parameter_overrides and tags to their string forms, then prints
the deploy commands. Does not prompt and does not write files under defaults/.
```

### Deletions

Deleted from `ConfigManager`: `check_for_default_json`, `set_future_defaults`, `read_defaults_file`, `write_defaults_file`. Deleted module function: `_headless_auto_save_defaults`. The `# - Read in Settings and Defaults` section header stays only if other methods remain under it; otherwise it is removed.

After deletion, `grep -rn` for the five names in `cli/` and `tests/` (excluding `__pycache__`) must return nothing (3.4). `os`, `json`, and `traceback` stay imported; other code in `config.py` uses them.

`DefaultsLoader` calls in `ConfigManager.__init__`, `generate_skeleton()`, and the interactive path are not touched (3.5).

## `cli/deploy.py`

### `_read_declared_parameter_names()`

Module-level, after `_CfnLoader` registration:

```python
def _read_declared_parameter_names(template_text: str) -> List[str]:
    """Return the names in the template's top-level Parameters section.

    Args:
        template_text: The resolved template, YAML or JSON.

    Returns:
        List[str]: Keys of the Parameters mapping in template order. Empty
        when the template has no Parameters key.

    Raises:
        ValueError: When the text is not valid YAML, the top level is not a
            mapping, or Parameters is present but is not a mapping (this
            includes an empty `Parameters:` line, which parses as null).
    """
```

It parses with `yaml.load(template_text, Loader=_CfnLoader)` and converts `yaml.YAMLError` to `ValueError` with the parser message. Names are returned as `str(key)`.

### `_split_declared_parameters()`

```python
def _split_declared_parameters(
    params: Dict[str, str], declared_names: List[str]
) -> Tuple[Dict[str, str], List[str]]:
    """Split samconfig parameters into declared and undeclared ones.

    Returns:
        Tuple of (kept, dropped). kept holds the declared entries with their
        values unchanged, and dropped lists the undeclared keys. Both keep the
        samconfig order.
    """
```

### `_get_undeclared_parameter_warning()`

```python
def _get_undeclared_parameter_warning(
    dropped: List[str], infra_type: str, prefix: str,
    project_id: str, stage_id: Optional[str]
) -> str:
```

Returns one line:

```text
Parameters not declared by the template were not sent to CloudFormation: DeployBucket, CodeCommitBranch, ServiceRolePath. To remove them from the samconfig, run ./cli/config.py pipeline acme myapp test
```

The `stage_id` is left out of the command when it is `None`, empty, or `default` (the `deploy.py` default for the optional argument). The text names keys only, never values (4.3).

### `TemplateDeployer._warn_undeclared_parameters()`

```python
def _warn_undeclared_parameters(self, dropped: List[str]) -> None:
```

- No output when `dropped` is empty (4.5).
- Headless (`self.override_confirm_changeset` is true): `click.echo(f"Warning: {text}", err=True)` then `Log.warning(text)`. `Log` writes to the log file only, so the warning appears once on standard error and not on standard output (4.4).
- Otherwise: `ConsoleAndLog.warning(text)`, the style already used in this method for "Could not list change set changes" (4.4). It writes to the console and the log.

`override_confirm_changeset` is the only headless marker `TemplateDeployer` has. `main()` sets it only for `--headless`, and the existing confirmation gate already treats it as "running headless". See D2.

### `_cfn_deploy_packaged()` changes

The start of the method becomes:

```python
params_dict = SamconfigReader.parse_parameter_overrides(parameter_overrides_str)

# Read the resolved template once: its text is both the change set body and
# the source of the declared parameter names.
try:
    with open(template_path, 'r') as f:
        template_body = f.read()
    declared_names = _read_declared_parameter_names(template_body)
except (OSError, ValueError) as e:
    ConsoleAndLog.error(
        f"Failed to read parameters from template {template_path}: {str(e)}"
    )
    return 1

# CloudFormation rejects parameters the template does not declare, while
# sam deploy drops them. Match sam deploy so samconfigs written by earlier
# config.py runs still deploy. The samconfig itself is not changed.
kept_params, dropped_keys = _split_declared_parameters(params_dict, declared_names)
self._warn_undeclared_parameters(dropped_keys)
cfn_parameters = [
    {'ParameterKey': k, 'ParameterValue': v}
    for k, v in kept_params.items()
]
```

- The later `with open(template_path, 'r') ...` block is removed; `template_body` is reused for the size check and `TemplateBody`.
- The read and parse run before the S3 upload, the values summary, `describe_stacks`, and `create_change_set` (4.1, 4.7). A failure therefore makes no AWS call.
- `_print_deploy_values_summary()` already receives `cfn_parameters`, so it lists only the kept parameters without change (4.6).
- When nothing is dropped, `cfn_parameters` is the same list as before, so `cs_kwargs` is identical (4.5).
- Nothing writes the samconfig (4.8). `_run_sam_deploy()` and `deploy_with_temp_template()` are not changed (4.9).

Docstring additions (8.4): a paragraph saying that parameters the template does not declare are left out of the change set and named in a warning, the new step "Read the template and its declared parameter names" as step 1, and under `Returns:` that 1 is also returned when the template cannot be read or its `Parameters` section is malformed.

`typing` imports grow from `Optional` to `Dict, List, Optional, Tuple`.

## `defaults/pipeline/sample.defaults.json`

```json
{
	"atlantis": {
		"role_arn": "arn:aws:iam::123456789012:role/ACME-CloudFormation-Service-Role"
	},
	"parameter_overrides": {},
	"tags": [
		{
			"Key": "ServiceTeam",
			"Value": "DeveloperOperations"
		}
	]
}
```

Tab indentation is kept to match the current file (5.1).

## Error handling

| Condition | Where | Result |
|-----------|-------|--------|
| Skeleton has undeclared keys | `run_headless_mode()` | Exit 1, `Error: validation failed:` with name-only lines and the hint; skeleton kept |
| Undeclared keys and constraint failures | `run_headless_mode()` | All lines in one message, then the hint |
| Declared key with empty definition | `validate_all_parameters()` | Not a failure, no constraint check |
| Samconfig stage has undeclared keys | `_cfn_deploy_packaged()` | Keys dropped, one warning, deploy continues |
| Resolved template unreadable or invalid YAML | `_cfn_deploy_packaged()` | `ConsoleAndLog.error` naming the file, return 1, no AWS call |
| `Parameters` present but not a mapping, or top level not a mapping | `_cfn_deploy_packaged()` | Same as above |
| Template has no `Parameters` key | `_cfn_deploy_packaged()` | Every samconfig parameter dropped and named in the warning |

## Testing strategy

All tests run under `.ve` with `cli/requirements-test.txt`, and mock AWS, git, and the network (7.1).

### New file `tests/test_skeleton_declared_parameters.py`

Uses the `ConfigManager.__new__` pattern from `tests/test_skeleton_generation.py` with `read_samconfig`, `get_settings_dir`, `get_stack_name`, `get_user_editable_tags`, and `config.DefaultsLoader` patched.

Property test (7.2), `@settings(max_examples=100)`:

- Strategies: template `parameters` as a dict of 0 to 8 names (identifier-like text) to definitions that may include `Type` and `Default`; defaults `parameter_overrides` and samconfig stage `parameter_overrides` as dicts whose keys are drawn from the template names plus extra names, always including some of `CodeCommitBranch`, `RepositoryBranch`, `DeployEnvironment`; a valid `stage_id`.
- Property: `list(skeleton[...]['parameter_overrides'].keys()) == list(parameters.keys())`.

Unit tests (7.3):

| Test | Setup | Assertion |
|------|-------|-----------|
| samconfig wins over defaults | both set `RolePath` | samconfig value |
| defaults win over stage-derived | template declares `RepositoryBranch`; defaults set it | defaults value |
| arguments set names | template declares `Prefix`, `ProjectId`, `StageId`; samconfig holds other values | `acme`, `myapp`, `dev` |
| template Default fallback | declared `Foo` with `Default: bar`, no source | `bar` |
| empty fallback | declared `Foo` without `Default` | `''` |
| undeclared sources dropped | stage-derived, defaults, and samconfig extras | none present |
| empty definition | declared `Foo: {}` and `Bar: None` | keys present, value `''` |
| other sections unchanged | verbose run with fixed inputs | `atlantis`, `applyTemplateUpdateIfAvailable`, `stack_name`, `s3_prefix`, `tags`, and `_parameter_metadata` equal hand-written expected values for those inputs |

### `tests/test_validate_all_parameters.py` (7.4)

- `test_parameter_not_in_template_is_skipped` is replaced by `test_undeclared_parameter_is_reported`: one failure with `parameter == 'UnknownParam'`, `is_undeclared is True`, and no `value` key.
- `test_several_undeclared_parameters_are_reported`: every name reported, in skeleton order.
- `test_undeclared_and_constraint_failures_reported_together`: both kinds in one list; the constraint failure keeps `value` and has no `is_undeclared`.
- `test_undeclared_parameter_in_second_stage_is_reported`: two stages under `deployments`.
- `test_only_declared_parameters_returns_no_undeclared_failures`.
- `test_declared_parameter_with_empty_definition_is_not_a_failure`.

### New file `tests/test_validation_error_lines.py`

Unit tests for `get_validation_error_lines()`: empty input returns `[]`; constraint-only output matches today's format exactly; undeclared lines contain the name and not the value (the test builds the failure from a skeleton value such as `secret-bucket-123` through `validate_all_parameters()` and asserts the string is absent); the hint appears once and last; no hint without undeclared failures.

### Headless flow tests, added to `tests/test_headless_flow.py` (7.5, 7.6)

`TestHeadlessUndeclaredParameters`, following the patch layout of `TestHeadlessValidationFailures` but using the real `validate_all_parameters()`:

- The skeleton adds `"DeployBucket": "secret-bucket-123"` to `_valid_skeleton()`.
- Assert `SystemExit` with the `Error: validation failed:` message, the line `  Parameter 'DeployBucket' is not declared by the template.`, the hint as the last line, and no `secret-bucket-123` in the message.
- `build_config_headless`, `save_config`, and `get_skeleton_name_mismatches` are patched as mocks and asserted not called; `mock_git.headless_git_commit_and_push.assert_not_called()`; `fake_path.unlink.assert_not_called()` (the skeleton is kept).
- Exit status: the test asserts `exc_info.value.code` is a string. Python writes a string exit code to standard error and exits with status 1, which is the contract the other headless validation tests already rely on.

`TestHeadlessDoesNotWriteDefaults` (7.6):

- `tmp_path` holds `defaults/defaults.json` and `defaults/acme-defaults.json` with known content, and an empty `samconfigs/` tree. `monkeypatch.chdir(tmp_path)` so `save_config()`'s `relative_to(os.getcwd())` works.
- The ConfigManager instance gets `infra_type`, `prefix`, `project_id`, `stage_id`, `profile`, and `template_file` set; `get_samconfig_file_path` and `get_settings_dir` are patched to paths under `tmp_path`.
- `build_config_headless` returns a small config dict; `save_config` is the real method.
- `click.confirm` and `click.prompt` are patched with `side_effect=AssertionError("prompted")`.
- Before and after the run, the test records a snapshot of `defaults/` (relative path, bytes, and `st_mtime_ns` for every file and directory) and asserts the snapshots are equal and the samconfig file exists.

### Interactive `save_config()` test, new file `tests/test_save_config_no_defaults.py` (7.7)

The same temp directory setup as above, calling `ConfigManager.save_config(config)` directly with `click.confirm` and `click.prompt` patched to fail. Assertions: no prompt, `defaults/` snapshot unchanged, a `defaults/` directory that did not exist is still absent, and `capsys` output contains neither `Would you like to save this` nor `Atlantis Configuration Defaults`.

### `deploy.py` tests, new file `tests/test_deploy_undeclared_parameters.py` (7.8)

Pure function tests:

- `_read_declared_parameter_names`: names in order; short-form tags (`!Ref`, `!Sub`) parse; JSON text parses; no `Parameters` returns `[]`; `Parameters:` null, a list, a scalar top level, and invalid YAML raise `ValueError`.
- `_split_declared_parameters`: order and values preserved; empty declared list drops everything.
- `_get_undeclared_parameter_warning`: names in order, command with and without stage, `default` stage omitted, no value text.

Flow tests reuse `make_deployer()`, `base_deploy_params()`, and `make_cfn_client()` from `tests/test_deploy_cfn_formatting.py` (imported, or copied into a shared helper if import is awkward):

| Test | Template | samconfig `parameter_overrides` | Assertion |
|------|----------|--------------------------------|-----------|
| filters to declared | declares `Prefix`, `ProjectId` | `DeployBucket=b Prefix=acme CodeCommitBranch=dev ProjectId=myapp` | `create_change_set` `Parameters` is `[Prefix=acme, ProjectId=myapp]` in that order |
| warning content | same | same | warning names `DeployBucket, CodeCommitBranch` in order; contains no `=b` / `dev` value |
| headless stderr | same, `override_confirm_changeset=True` | same | `capsys.readouterr().err` has exactly one line, starting `Warning: `; stdout has no `Warning:`; `Log.warning` called once |
| interactive | same, `override_confirm_changeset=False`, confirm patched true | same | `ConsoleAndLog.warning` called once with the text |
| nothing dropped | declares every key | all declared | no warning call; `cs_kwargs` equals the pre-change construction |
| no `Parameters` | `SMALL_TEMPLATE` | `Env=test Prefix=acme` | `Parameters == []`; warning names `Env, Prefix` |
| summary | declares `Prefix` | `Prefix=acme Extra=x` | `Parameter overrides` line shows `Prefix` and not `Extra` |
| unparsable | `key: [unclosed` | any | returns 1; `describe_stacks`, `upload_file`, and `create_change_set` not called; error names the file |
| malformed `Parameters` | `Parameters: [a, b]` | any | same as unparsable |

### Existing tests (7.9, 7.10)

- Remove the 12 `with patch('config._headless_auto_save_defaults'):` lines (5 in `tests/test_headless_flow.py`, 6 in `tests/test_integration_round_trip.py`, 1 `stack.enter_context(...)` in `tests/test_name_length_flow.py`) and dedent their bodies.
- Delete `TestFutureDefaultsPersistence` from `tests/test_config_role_arn.py`, and any imports that only it used.
- Two probes run at `f020bf0` while writing this design support 7.10. First, wrapping `validate_all_parameters()` to record undeclared keys found only `test_parameter_not_in_template_is_skipped`. Second, filtering `generate_skeleton()` output to declared keys left all 874 tests passing.
- `tests/test_deploy_cfn_formatting.py` flow tests use `SMALL_TEMPLATE`, which has no `Parameters`, with `Env=test Prefix=acme`. After the change they send `Parameters=[]` and emit the warning through the patched `ConsoleAndLog` (or stderr for the headless case). None of their assertions read `Parameters`, standard error, or warning calls, so they keep passing unchanged.
- `tests/test_deploy_s3_include_flow.py` patches `_cfn_deploy_packaged` or uses empty `parameter_overrides`, so it is unaffected.
- Run the full suite: `python -m pytest tests cli/lib`.

## Versioning, changelog, and docs

### `VERSION` markers (8.1)

Both scripts are `v0.3.0/2026-12-21`.

| File | Implemented on 2026-12-21 | Implemented later |
|------|---------------------------|-------------------|
| `cli/config.py` | unchanged | `v0.4.0/<date>` (feature removed, headless input tightened) |
| `cli/deploy.py` | unchanged | `v0.3.1/<date>` (fix) |

No `cli/lib/` file changes.

### `CHANGELOG.md` (8.2)

New `### Fixed` and `### Removed` headings are added under `## v0.0.23 (unreleased)`, in Keep a Changelog order (Added, Changed, Removed, Fixed, Security). The `defaults` sample entry goes under the existing `### Changed`. No existing line is edited. `<cv>` and `<dv>` stand for the `config.py` and `deploy.py` versions from the table above.

```markdown
### Changed
- **defaults/pipeline/sample.defaults.json** - Removed the obsolete `DeployBucket` parameter override [Spec: 0-0-23-review-skeleton-creation-and-headless-for-config](.kiro/specs/0-0-23-review-skeleton-creation-and-headless-for-config/), addresses [#6](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/6) (This will only affect new installs, not updates from the update.py script)

### Removed
- **Script: config.py <cv>** - Stopped saving values to `defaults/` in every mode [Spec: ...](...), addresses [#6](...)
  - The `Would you like to save this '<param>' value as the default choice ...` prompts no longer appear, and no file under `defaults/` is created or changed. `config.py` still reads `defaults/` to pre-fill prompts and skeletons. Admins maintain those files.
  - **Action for admins:** review `defaults/` for `{prefix}-defaults.json` files created by earlier runs, including files for mistyped prefixes, and delete the ones you do not want.

### Fixed
- **Script: config.py <cv>** - Fixed `--skeleton` and `--headless` writing parameters the template does not declare [Spec: ...](...), addresses [#6](...)
  - The skeleton's `parameter_overrides` lists exactly the template's parameters, in template order.
  - `--headless` rejects parameters the template does not declare. It exits with status 1 and names each one without its value. Nothing is written and the skeleton file is kept.
  - `--headless` no longer stops at a defaults prompt.
  - Existing skeletons in `local-init/` that contain undeclared parameters must be edited or regenerated with `--skeleton`.
- **Script: deploy.py <dv>** - Fixed `Parameters: [...] do not exist in the template` failures on the CloudFormation change-set path [Spec: ...](...), addresses [#6](...)
  - Parameters the template does not declare are no longer sent to CloudFormation, and a warning names them. Samconfigs written by earlier headless runs deploy without edits.
  - With `--headless` the warning is one `Warning:` line on standard error.
  - The samconfig is not changed. Rerun `config.py` for the stage to remove the keys.
```

The `[Spec: ...](...)` placeholders are written out in full, as in the first entry.

### `docs/SCRIPT-GUIDE.md` (8.3)

- `config.py` section, after the `-h` block: "`config.py` reads default values from the files in `defaults/` but never writes them. Your administrator maintains those files."
- "Headless mode and the skeleton file":
  - Line 134: "The arguments decide the samconfig and defaults file names" becomes "The arguments decide the samconfig file name and the defaults files that are read".
  - Line 141: "no samconfig, no defaults file, and no git commit" becomes "no samconfig and no git commit".
  - New paragraph and example, before the mismatch paragraph since validation runs first:

    ```text
    Error: validation failed:
      Parameter 'DeployBucket' is not declared by the template.
      Parameter 'CodeCommitBranch' is not declared by the template.
      Remove the undeclared parameters from the skeleton file, or rerun config.py with --skeleton to create a new one.
    ```

    The text states that `--skeleton` lists only the template's parameters, that headless mode rejects any other key, that values are not printed, and that nothing is written and the skeleton is kept.
- `deploy.py` section: a paragraph that, for templates deployed through a CloudFormation change set (templates with S3 `AWS::Include` entries), parameters in the samconfig that the template does not declare are not sent, and a warning names them and gives the `config.py` command to remove them. With `--headless` the warning is one `Warning:` line on standard error. Templates deployed with `sam deploy` already ignore such parameters.

### Other files (8.5, 8.6)

`README.md`, `AGENTS-FOR-END-USE.md`, and the `config.py` `EPILOG` contain no statement that `config.py` writes defaults (the `EPILOG` says admins add files to `defaults/`, which stays true), so they do not change.

## Design decisions beyond the requirements

| # | Decision | Why |
|---|----------|-----|
| D1 | Undeclared failures carry `is_undeclared: True` and no `value` key | A missing key makes printing the value impossible, not just avoided. `.get()` keeps old failure dicts working. |
| D2 | `deploy.py` uses `override_confirm_changeset` as its headless signal | It is set only by `--headless` and is already used that way by the confirmation gate. A new attribute would need setting in `__init__`, which the test helpers bypass. |
| D3 | The template is read once, before the S3 upload | One read gives both the body and the names, and a parse failure makes no AWS call or upload. |
| D4 | An empty `Parameters:` (null) is a malformed section, not "no Parameters" | Requirement 4.7 covers a present non-mapping value. CloudFormation also rejects a null `Parameters`. |
| D5 | Validation error formatting moves to `get_validation_error_lines()` | It can be tested without running the headless flow, like `get_skeleton_name_mismatches()`. |
| D6 | Undeclared names in several stages produce one line per stage occurrence | Matches how constraint failures are already reported per stage. A skeleton normally has one stage. |

## Requirements traceability

| Requirement | Design element | Tests |
|-------------|----------------|-------|
| 1.1, 1.2, 1.4 | `generate_skeleton()` output loop | property test, "undeclared sources dropped" |
| 1.3 | merged value, then `Default`, then `''` | precedence unit tests |
| 1.5 | other skeleton sections untouched | "other sections unchanged" |
| 2.1, 2.2 | `validate_all_parameters()`, D1 | `test_validate_all_parameters.py` |
| 2.3, 2.4, 2.5 | `get_validation_error_lines()`, `UNDECLARED_PARAMETER_HINT` | `test_validation_error_lines.py` |
| 2.6 | exit before name comparison | `TestHeadlessUndeclaredParameters` |
| 2.7 | interactive path untouched | existing suite |
| 3.1, 3.2, 3.3 | `save_config()`, `run_headless_mode()` call removals | `TestHeadlessDoesNotWriteDefaults`, `test_save_config_no_defaults.py` |
| 3.4 | deletions | grep check |
| 3.5 | `DefaultsLoader` untouched | existing skeleton tests |
| 3.6 | docstring step list | review |
| 3.7 | 0-0-17 spec not edited | review |
| 4.1, 4.7 | `_read_declared_parameter_names()`, D3, D4 | parser and "unparsable"/"malformed" tests |
| 4.2 | `_split_declared_parameters()` | "filters to declared" |
| 4.3, 4.4 | `_get_undeclared_parameter_warning()`, `_warn_undeclared_parameters()`, D2 | warning, headless, interactive tests |
| 4.5 | no warning, same `cs_kwargs` | "nothing dropped" |
| 4.6 | summary receives filtered list | "summary" |
| 4.8, 4.9 | no samconfig write, `_run_sam_deploy()` untouched | review, existing suite |
| 5.1 | sample file | JSON parse check |
| 6.1 to 6.5 | no argument or library change | existing suite |
| 7.1 to 7.10 | Testing strategy | all |
| 8.1 to 8.6 | Versioning, changelog, and docs | review |
| 9.1 to 9.4 | Maintainer runs the sandbox checks before release; the agent does not create stacks or push | none (manual) |
