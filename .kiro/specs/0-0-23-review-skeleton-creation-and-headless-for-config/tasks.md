# Implementation Plan

## Overview

Make the `config.py` skeleton and headless input match the selected template's parameters, stop `config.py` from writing files under `defaults/`, and make the `deploy.py` change-set path leave undeclared parameters out of `create_change_set` with a warning ([issue #6](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/6)). The pipeline sample defaults file loses `DeployBucket`. Requirements are in [requirements.md](requirements.md), the design and exact output text are in [design.md](design.md), and the locked decisions are in [PLAN.md](PLAN.md).

**Order of work:** skeleton output first, then headless rejection of undeclared parameters, then removal of the defaults writers, then `deploy.py`, then the sample file, then versions, documentation, and the changelog. Each code task is followed by its tests so a failure points at one change. The defaults-writer removal is kept in its own task because it is the only step that edits existing tests.

**Test conventions:**
- Run tests with `source .ve/bin/activate && python -m pytest ...`. Baseline: `python -m pytest tests cli/lib -q` reports 874 passed at `f020bf0`.
- New test files: `tests/test_skeleton_declared_parameters.py`, `tests/test_validation_error_lines.py`, `tests/test_save_config_no_defaults.py`, and `tests/test_deploy_undeclared_parameters.py`. New headless flow classes go in `tests/test_headless_flow.py`.
- Import as the existing tests do: `sys.path.insert(0, <repo>/cli)`, then `from config import ...` or `import deploy`. The autouse `branch_check` fixture in `tests/conftest.py` already patches the branch check.
- Follow `tests/test_skeleton_generation.py` for the `ConfigManager.__new__` pattern, `tests/test_validation.py` for Hypothesis tests (`@settings(max_examples=100)`), `tests/test_headless_flow.py` (`TestHeadlessValidationFailures`) for the headless patch stack, and `tests/test_deploy_cfn_formatting.py` (`make_deployer()`, `base_deploy_params()`, `make_cfn_client()`, `SMALL_TEMPLATE`) for change-set flow tests.
- Tests need no AWS, git, or network access. Patch `Git`, `AWSSessionManager`, boto3 clients, and `subprocess` as the existing tests do.
- Running tests rewrites log files under `cli/logs/`. Ignore them when reviewing `git diff`.
- Names follow `naming-conventions-python`: constants `UPPER_SNAKE_CASE`, functions `snake_case`, private helpers `_snake_case`, booleans `is_`/`has_`, test functions `test_<what>_<expected>`.
- Docstrings are Google style per `.kiro/steering/documentation-standards-python.md`.

## Tasks

- [x] 1. Confirm the starting state
  - Run `git status --short -- cli tests docs defaults CHANGELOG.md`. Report unrelated uncommitted changes and do not overwrite them. Uncommitted files under `.kiro/specs/` belong to this spec and its sibling specs.
  - Record today's date and the current `VERSION` of `cli/config.py` and `cli/deploy.py` (both `v0.3.0/2026-12-21` at planning time) for task 9.
  - Run the baseline: `source .ve/bin/activate && python -m pytest tests cli/lib -q`. Record the pass count (874 at `f020bf0`). If sibling work has changed the count, record the new baseline.
  - Run `grep -rn --include=*.py "_headless_auto_save_defaults\|check_for_default_json\|set_future_defaults\|read_defaults_file\|write_defaults_file" cli tests`. At planning time the hits are the definitions and internal calls in `cli/config.py`, the call in `save_config()` (`cli/config.py:2282`), the call in `run_headless_mode()` (`:3277`), 12 test patches (5 in `tests/test_headless_flow.py`, 6 in `tests/test_integration_round_trip.py`, 1 in `tests/test_name_length_flow.py`), and `TestFutureDefaultsPersistence` in `tests/test_config_role_arn.py:501`. If the list differs, adapt tasks 4.3 and 4.4 to the actual hits without changing the required behavior.
  - Read `generate_skeleton()` (`cli/config.py:1212`), `validate_all_parameters()` (`:643`), `save_config()` (`:2163`), `run_headless_mode()` (`:3136`), and `_cfn_deploy_packaged()` (`cli/deploy.py:1206`). Confirm the integration points still match design.md. If sibling work has moved them, adapt the tasks without changing the required behavior.
  - No code is changed in this task.
  - _Requirements: 7.10, 8.1_

- [x] 2. Skeleton contains only declared parameters (`cli/config.py`)
  - [x] 2.1 Change `generate_skeleton()`
    - Rename the local merge variable from `parameter_overrides` to `merged_parameter_overrides` through the existing merge block, up to and including the `Prefix`, `ProjectId`, and `StageId` assignments. Do not change the merge order or sources.
    - Replace the final "ensure all template parameters" loop with the output loop from design.md: iterate `parameters.items()` in order, take the merged value when the key is in `merged_parameter_overrides` (including `None` and `''`), otherwise `(param_def or {}).get('Default', '')`
    - Add the comment from design.md explaining why undeclared keys are dropped
    - Make sure every later use of the output (the `deployments.<stage_id>.deploy.parameters.parameter_overrides` assignment) reads the new `parameter_overrides`, and that nothing else reads `merged_parameter_overrides` by mistake
    - Do not touch the `atlantis` section, `applyTemplateUpdateIfAvailable`, `stack_name`, `s3_prefix`, `tags`, or `_parameter_metadata` code
    - Add the docstring paragraph from design.md after the summary line
    - _Requirements: 1.1 to 1.5, 8.4_
  - [x] 2.2 Property and unit tests (`tests/test_skeleton_declared_parameters.py`, new file)
    - Module docstring with a `Feature: skeleton-declared-parameters` line
    - Build with `ConfigManager.__new__` and patch `read_samconfig`, `get_settings_dir`, `get_stack_name`, `get_user_editable_tags`, and `config.DefaultsLoader`, following `tests/test_skeleton_generation.py`. Read that file and `generate_skeleton()` first so every attribute the method reads is set.
    - `TestSkeletonKeysMatchTemplate` (property, `@settings(max_examples=100)`): template `parameters` as a dict of 0 to 8 identifier-like names to definitions that may include `Type` and `Default`; defaults and samconfig stage `parameter_overrides` with keys drawn from the template names plus extra names, always including some of `CodeCommitBranch`, `RepositoryBranch`, `DeployEnvironment`; a valid `stage_id`. Assert `list(skeleton['deployments'][stage_id]['deploy']['parameters']['parameter_overrides'].keys()) == list(parameters.keys())`
    - `TestSkeletonValuePrecedence`, one test per row of the design.md table: samconfig wins over defaults (`RolePath`); defaults win over stage-derived (`RepositoryBranch`); arguments set `Prefix`, `ProjectId`, `StageId` (`acme`, `myapp`, `dev`) over samconfig values; template `Default` fallback (`Foo` → `bar`); empty fallback (`Foo` without `Default` → `''`)
    - `TestSkeletonDropsUndeclared`: extras from stage-derived defaults, the defaults hierarchy, and the samconfig are all absent
    - `TestSkeletonEmptyDefinition`: declared `Foo: {}` and `Bar: None` are present with value `''` and do not raise
    - `TestSkeletonOtherSectionsUnchanged`: a verbose run with fixed inputs; `atlantis`, `applyTemplateUpdateIfAvailable`, `stack_name`, `s3_prefix`, `tags`, and `_parameter_metadata` equal hand-written expected values
    - Run `source .ve/bin/activate && python -m pytest tests/test_skeleton_declared_parameters.py tests/test_skeleton_generation.py tests/test_skeleton_flow.py -v`. All must pass.
    - _Requirements: 7.2, 7.3, 3.5_
  - Run the full baseline command. Confirm every existing test still passes (design.md records that filtering the output left all 874 passing).

- [x] 3. Headless rejects undeclared parameters (`cli/config.py`)
  - [x] 3.1 Change `validate_all_parameters()`
    - Replace the skip of names missing from `parameters` with the failure from design.md: `{'parameter': name, 'reason': 'Parameter is not declared by the template.', 'is_undeclared': True}`, with no `value` key, then `continue`
    - A declared parameter with an empty definition (`{}` or `None`) is skipped without a failure and without a constraint check
    - Keep the constraint failure shape (`parameter`, `value`, `reason`, no `is_undeclared`) and the loop over every stage under `deployments`
    - Update the docstring as design.md describes, including both failure shapes under `Returns:`
    - _Requirements: 2.1, 2.2, 8.4_
  - [x] 3.2 Add `UNDECLARED_PARAMETER_HINT` and `get_validation_error_lines()`
    - Module level, placed with the other headless helpers, before `get_name_length_warnings()` (`cli/config.py:2640`)
    - `UNDECLARED_PARAMETER_HINT` holds the hint text from requirement 2.4, character for character
    - `get_validation_error_lines(failures)` returns `[]` for empty input. Otherwise it returns `Error: validation failed:`, then one two-space-indented line per failure in input order, then `'  ' + UNDECLARED_PARAMETER_HINT` once when any failure has `failure.get('is_undeclared', False)` true
    - Undeclared line: `  Parameter '<Name>' is not declared by the template.` Constraint line: the current format, `  Parameter '<Name>' value '<value>': <reason>`. Read the current `run_headless_mode()` failure block and copy its format exactly.
    - No I/O. Google-style docstring with Args, Returns, and the Example from design.md
    - _Requirements: 2.3, 2.4, 2.5, 8.4_
  - [x] 3.3 Use the helper in `run_headless_mode()`
    - Replace the existing failure-message construction with `sys.exit('\n'.join(get_validation_error_lines(all_failures)))`, where `all_failures = param_failures + deploy_param_failures`
    - Keep the exit before the skeleton name comparison, the name length warnings, and `build_config_headless()`
    - _Requirements: 2.6_
  - [x] 3.4 Update `tests/test_validate_all_parameters.py`
    - Replace `test_parameter_not_in_template_is_skipped` with `test_undeclared_parameter_is_reported`: one failure, `parameter == 'UnknownParam'`, `is_undeclared is True`, and `'value' not in failure`
    - Add `test_several_undeclared_parameters_are_reported` (every name, skeleton order), `test_undeclared_and_constraint_failures_reported_together` (the constraint failure keeps `value` and has no `is_undeclared`), `test_undeclared_parameter_in_second_stage_is_reported` (two stages under `deployments`), `test_only_declared_parameters_returns_no_undeclared_failures`, and `test_declared_parameter_with_empty_definition_is_not_a_failure`
    - Do not change the other tests in the file
    - _Requirements: 7.4_
  - [x] 3.5 Unit tests for the error lines (`tests/test_validation_error_lines.py`, new file)
    - Empty input returns `[]`
    - Constraint-only input matches today's format exactly and has no hint line
    - An undeclared failure built through the real `validate_all_parameters()` from a skeleton value `secret-bucket-123` gives the name-only line, and no line contains `secret-bucket-123`
    - With several undeclared failures and one constraint failure, the lines keep input order and the hint appears exactly once, as the last line, indented by two spaces
    - Pin `UNDECLARED_PARAMETER_HINT` to the literal text from requirement 2.4
    - _Requirements: 7.4, 7.5_
  - [x] 3.6 Headless flow test (`TestHeadlessUndeclaredParameters` in `tests/test_headless_flow.py`)
    - Follow the patch layout of `TestHeadlessValidationFailures`, but use the real `validate_all_parameters()`. Read that class first.
    - The skeleton is `_valid_skeleton()` plus `"DeployBucket": "secret-bucket-123"` in `parameter_overrides`
    - Assert `SystemExit` whose `code` is a `str` that starts with `Error: validation failed:`, contains `  Parameter 'DeployBucket' is not declared by the template.`, ends with the hint line, and does not contain `secret-bucket-123`
    - Patch `build_config_headless`, `save_config`, and `get_skeleton_name_mismatches` as mocks and assert none is called. Assert `mock_git.headless_git_commit_and_push.assert_not_called()` and `fake_path.unlink.assert_not_called()`
    - Run `source .ve/bin/activate && python -m pytest tests/test_validate_all_parameters.py tests/test_validation_error_lines.py tests/test_headless_flow.py -v`. All must pass.
    - _Requirements: 7.5_
  - Run the full baseline command. Only the replaced `test_parameter_not_in_template_is_skipped` may disappear. If any other existing test fails, stop and report it to the maintainer instead of changing it.

- [x] 4. Stop writing defaults (`cli/config.py`)
  - [x] 4.1 `save_config()`
    - Remove the `self.check_for_default_json(...)` call and its `# Check if default.json and prefix.json exists` comment (`cli/config.py:2281-2282`). Nothing else in the method changes.
    - Replace the docstring with the text from design.md
    - _Requirements: 3.2, 3.3, 8.4_
  - [x] 4.2 `run_headless_mode()`
    - Remove the `_headless_auto_save_defaults(config_manager, config)` call and its comment lines, including the comment about `save_config()` mutating `parameter_overrides`
    - Replace the docstring step list with the 13 steps from design.md, ending with `config.py never writes files under defaults/.`
    - Renumber the inline step comments (`# 8.`, `# 10.`, and so on) to match the new list
    - _Requirements: 3.3, 3.6, 8.4_
  - [x] 4.3 Delete the defaults writers
    - Delete `ConfigManager.check_for_default_json`, `set_future_defaults`, `read_defaults_file`, and `write_defaults_file`, and the module function `_headless_auto_save_defaults`
    - At planning time these four methods are the only content of the `# - Read in Settings and Defaults` section (`:993-1171`). Remove the section header too if nothing else remains under it.
    - Keep the `os`, `json`, and `traceback` imports, which other code uses. Do not touch any `DefaultsLoader` call.
    - Do not edit the 0-0-17 spec files
    - _Requirements: 3.4, 3.5, 3.7_
  - [x] 4.4 Update existing tests
    - Remove the 12 `patch('config._headless_auto_save_defaults')` uses found in task 1 and dedent the bodies of the 11 `with` blocks. In `tests/test_name_length_flow.py`, delete the `stack.enter_context(...)` line. Do not change any assertion.
    - Delete `TestFutureDefaultsPersistence` from `tests/test_config_role_arn.py`, and any import or helper that only that class used. Check `given`, `settings`, `assume`, `st`, `patch`, and module-level helpers against the remaining classes before removing anything.
    - _Requirements: 7.9_
  - [x] 4.5 Headless no-defaults test (`TestHeadlessDoesNotWriteDefaults` in `tests/test_headless_flow.py`)
    - `tmp_path` holds `defaults/defaults.json` and `defaults/acme-defaults.json` with known content, and an empty `samconfigs/` tree. Use `monkeypatch.chdir(tmp_path)` so the `relative_to(os.getcwd())` call in `save_config()` works
    - Set `infra_type`, `prefix`, `project_id`, `stage_id`, `profile`, and `template_file` on the `ConfigManager` instance. Patch `get_samconfig_file_path` and `get_settings_dir` to paths under `tmp_path`. `build_config_headless` returns a small config dict and `save_config` is the real method. Read `save_config()` first to find every attribute and method it calls.
    - Patch `click.confirm` and `click.prompt` with `side_effect=AssertionError("prompted")`
    - Snapshot `defaults/` before and after (relative path, bytes, and `st_mtime_ns` for every file and directory). Assert the snapshots are equal and the samconfig file exists
    - _Requirements: 7.6_
  - [x] 4.6 Interactive `save_config()` test (`tests/test_save_config_no_defaults.py`, new file)
    - Same temporary directory setup as task 4.5, calling `ConfigManager.save_config(config)` directly with `click.confirm` and `click.prompt` patched to fail
    - Assert no prompt ran, the `defaults/` snapshot is unchanged, a `defaults/` directory that did not exist is still absent, and `capsys` output contains neither `Would you like to save this` nor `Atlantis Configuration Defaults`
    - _Requirements: 7.7_
  - Run `grep -rn --include=*.py "_headless_auto_save_defaults\|check_for_default_json\|set_future_defaults\|read_defaults_file\|write_defaults_file" cli tests`. It must return nothing.
  - Run `source .ve/bin/activate && python -m pytest tests/test_headless_flow.py tests/test_integration_round_trip.py tests/test_name_length_flow.py tests/test_config_role_arn.py tests/test_save_config_no_defaults.py -v`. All must pass.

- [x] 5. Checkpoint - Ensure all tests pass
  - Run `source .ve/bin/activate && python -m pytest tests cli/lib -q`. All pass. The count is the baseline, minus `test_parameter_not_in_template_is_skipped` and the `TestFutureDefaultsPersistence` tests, plus the new tests.
  - Run `./cli/config.py -h` and confirm the help text is unchanged
  - Ensure all tests pass, ask the user if questions arise
  - _Requirements: 2.7, 6.1, 6.2, 6.4, 7.10_

- [x] 6. Drop undeclared parameters on the change-set path (`cli/deploy.py`)
  - [x] 6.1 Add the pure helpers
    - Change the `typing` import (`cli/deploy.py:112`) to `from typing import Dict, List, Optional, Tuple`
    - After the `_CfnLoader` registration (`:109`), add `_read_declared_parameter_names(template_text)`, `_split_declared_parameters(params, declared_names)`, and `_get_undeclared_parameter_warning(dropped, infra_type, prefix, project_id, stage_id)` with the signatures and docstrings from design.md
    - `_read_declared_parameter_names`: parse with `yaml.load(template_text, Loader=_CfnLoader)`, convert `yaml.YAMLError` to `ValueError` with the parser message, raise `ValueError` when the top level is not a mapping or `Parameters` is present but not a mapping (including null), return `[]` when `Parameters` is absent, and return `str(key)` for each key in order
    - `_split_declared_parameters`: return `(kept, dropped)`, both in samconfig order, values unchanged
    - `_get_undeclared_parameter_warning`: one line in the form shown in design.md. Leave `stage_id` out of the command when it is `None`, `''`, or `default`. Names only, never values
    - _Requirements: 4.1, 4.2, 4.3, 4.7, 8.4_
  - [x] 6.2 Add `TemplateDeployer._warn_undeclared_parameters(dropped)`
    - No output when `dropped` is empty
    - When `self.override_confirm_changeset` is true (headless): `click.echo(f"Warning: {text}", err=True)` then `Log.warning(text)`
    - Otherwise: `ConsoleAndLog.warning(text)`. Confirm `ConsoleAndLog.warning` exists and is the style used for "Could not list change set changes"
    - Read `TemplateDeployer.__init__` to confirm the attributes for `infra_type`, `prefix`, `project_id`, and `stage_id`, and pass them to `_get_undeclared_parameter_warning`
    - Google-style docstring stating the headless and interactive output
    - _Requirements: 4.3, 4.4, 4.5_
  - [x] 6.3 Change `_cfn_deploy_packaged()`
    - After `params_dict` is parsed, add the block from design.md: read `template_path` once into `template_body`, get `declared_names`, and on `OSError` or `ValueError` call `ConsoleAndLog.error(f"Failed to read parameters from template {template_path}: {str(e)}")` and return 1
    - Split, warn, and build `cfn_parameters` from `kept_params` only. Add the comment from design.md
    - Remove the later `with open(template_path, 'r')` block and reuse `template_body` for the size check and `TemplateBody`
    - Confirm the read runs before the S3 upload, `_print_deploy_values_summary()`, `describe_stacks`, and `create_change_set`, and that the summary receives the filtered `cfn_parameters`
    - Do not write the samconfig. Do not change `_run_sam_deploy()` or `deploy_with_temp_template()`
    - Update the docstring as design.md describes: the paragraph on undeclared parameters, the new step 1, and the extra return-1 case
    - _Requirements: 4.1, 4.2, 4.5 to 4.9, 8.4_
  - [x] 6.4 Pure function tests (`tests/test_deploy_undeclared_parameters.py`, new file)
    - Module docstring with a `Feature: deploy-undeclared-parameters` line
    - `_read_declared_parameter_names`: names in template order; short-form tags (`!Ref`, `!Sub`) parse; JSON text parses; no `Parameters` returns `[]`; `Parameters:` null, `Parameters` as a list, a scalar top level, and invalid YAML each raise `ValueError`
    - `_split_declared_parameters`: order and values preserved; an empty declared list drops everything
    - `_get_undeclared_parameter_warning`: names in the given order; the command with a stage; the command without a stage for `None`, `''`, and `default`; no value text appears
    - _Requirements: 7.8_
  - [x] 6.5 Change-set flow tests (same file)
    - Import `make_deployer()`, `base_deploy_params()`, `make_cfn_client()`, and `SMALL_TEMPLATE` from `tests/test_deploy_cfn_formatting.py`. If the import is awkward, move them into a shared helper module and update that file to import from it, without changing its tests.
    - One test per row of the design.md flow table: filters to declared (`Parameters == [Prefix=acme, ProjectId=myapp]` in that order); warning content (names `DeployBucket, CodeCommitBranch` in order, no values); headless stderr (`capsys.readouterr().err` has exactly one line starting `Warning: `, stdout has no `Warning:`, `Log.warning` called once); interactive (`ConsoleAndLog.warning` called once with the text); nothing dropped (no warning call, `cs_kwargs` equals the pre-change construction); no `Parameters` (`Parameters == []`, warning names `Env, Prefix`); summary (`Parameter overrides` line shows `Prefix` and not `Extra`); unparsable template (`key: [unclosed`) and malformed `Parameters: [a, b]` each return 1, call none of `describe_stacks`, `upload_file`, and `create_change_set`, and name the file in the error
    - Run `source .ve/bin/activate && python -m pytest tests/test_deploy_undeclared_parameters.py tests/test_deploy_cfn_formatting.py tests/test_deploy_s3_include_flow.py tests/test_deploy_s3_includes.py tests/test_deploy_headless.py -v`. All must pass with their existing assertions unchanged.
    - _Requirements: 7.8, 7.10_

- [x] 7. Update the pipeline sample defaults
  - Change `defaults/pipeline/sample.defaults.json` to the content in design.md: `parameter_overrides` is `{}`, `atlantis.role_arn` and `tags` stay as they are, tab indentation is kept
  - Confirm it parses: `source .ve/bin/activate && python -c "import json; json.load(open('defaults/pipeline/sample.defaults.json'))"`
  - _Requirements: 5.1_

- [x] 8. Checkpoint - Ensure all tests pass
  - Run `source .ve/bin/activate && python -m pytest tests cli/lib -q`. All pass.
  - Run `git diff --stat` and confirm code changes are limited to `cli/config.py`, `cli/deploy.py`, `defaults/pipeline/sample.defaults.json`, the new test files, `tests/test_validate_all_parameters.py`, `tests/test_headless_flow.py`, `tests/test_integration_round_trip.py`, `tests/test_name_length_flow.py`, `tests/test_config_role_arn.py`, and, only if task 6.5 needed it, `tests/test_deploy_cfn_formatting.py` and a shared helper module
  - Confirm nothing under `cli/lib/`, and nothing in `import.py`, `create_repo.py`, `delete.py`, `update.py`, or `report_pipelines_managed_arns_param.py`, changed
  - Confirm `validate_parameter()`, `validate_atlantis_deploy_params()`, `get_skeleton_name_mismatches()`, the name length warnings, `build_config_headless()`, `_run_sam_deploy()`, and argument parsing are unchanged in the diff
  - Run `./cli/config.py -h` and `./cli/deploy.py -h` and confirm both are unchanged
  - Ensure all tests pass, ask the user if questions arise
  - _Requirements: 4.9, 6.1 to 6.5, 8.6_

- [x] 9. Version markers
  - Compare each `VERSION` date with today's date per `.kiro/steering/ascs-cli-script-versioning.md`
  - If the date differs, set `cli/config.py` to `v0.4.0/<today>` and `cli/deploy.py` to `v0.3.1/<today>`. If a date already matches today, leave that marker unchanged
  - No `cli/lib/` file changes. If one did, stop and ask the maintainer, since the design expects none
  - Record the final values for task 11
  - _Requirements: 8.1_

- [x] 10. Documentation
  - [x] 10.1 Update `docs/SCRIPT-GUIDE.md`
    - `config.py` section, after the `-h` block: add the sentence from design.md that `config.py` reads `defaults/` but never writes it, and that the administrator maintains those files
    - "Headless mode and the skeleton file": change line 134 ("decide the samconfig and defaults file names") and line 141 ("no samconfig, no defaults file, and no git commit") as design.md describes
    - In the same section, before the mismatch paragraph, add the undeclared-parameter paragraph and the `text` example from design.md. State that `--skeleton` lists only the template's parameters, headless mode rejects any other key, values are not printed, nothing is written, and the skeleton file is kept
    - `deploy.py` section: add the paragraph from design.md on the warning for templates deployed through a change set (templates with S3 `AWS::Include` entries), the `config.py` command it gives, the single `Warning:` line on standard error with `--headless`, and that `sam deploy` already ignores such parameters
    - Follow `documentation-standards-markdown`: language-tagged code blocks, relative links. Keep implementation detail out of the guide. Confirm each statement matches the code
    - _Requirements: 8.3_
  - [x] 10.2 Confirm no other documentation changes
    - Search `README.md`, `AGENTS-FOR-END-USE.md`, and the `config.py` `EPILOG` for statements that `config.py` writes or saves defaults. Change one only if it has become inaccurate. Otherwise leave all three unchanged
    - _Requirements: 8.5_

- [x] 11. Update `CHANGELOG.md`
  - Under the existing `## v0.0.23 (unreleased)` header, add the entries from design.md. Do not edit existing changelog text.
  - Add the `defaults/pipeline/sample.defaults.json` entry at the end of the existing `### Changed` section
  - Add `### Removed` after `### Changed` and `### Fixed` after `### Removed`, so the order is Added, Changed, Removed, Fixed, Security
  - Replace `<cv>` and `<dv>` with the final versions from task 9, and write every `[Spec: ...](...)` and `addresses [#6](...)` link out in full: `[Spec: 0-0-23-review-skeleton-creation-and-headless-for-config](.kiro/specs/0-0-23-review-skeleton-creation-and-headless-for-config/)` and `[#6](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/6)`
  - Follow `.kiro/steering/changelog-convention.md` and the format of the neighboring entries
  - _Requirements: 8.2_

- [x] 12. Final checkpoint
  - Run `source .ve/bin/activate && python -m pytest tests cli/lib -q`. All tests pass.
  - Run the defaults-writer `grep` from task 4 again. It returns nothing.
  - Run `git status --short` and confirm only the files listed in task 8, `cli/` `VERSION` changes, `docs/SCRIPT-GUIDE.md`, `CHANGELOG.md`, and the spec files changed. `README.md`, `AGENTS-FOR-END-USE.md`, and the `EPILOG` are unchanged unless task 10.2 found an inaccuracy
  - Check that the `VERSION` markers, changelog versions, and guide wording agree
  - Run `./cli/config.py -h` and `./cli/deploy.py -h` and confirm each prints help without errors
  - Ensure all tests pass, ask the user if questions arise
  - _Requirements: 6.1, 7.1, 7.10, 8.1 to 8.6_

- [~] 13. Release verification and housekeeping (maintainer task)
  - **The agent does not create, update, or delete stacks, push commits, or close issues for these checks without the maintainer's go-ahead.**
  - **Skeleton (requirement 9.1):** in a sandbox account, run `./cli/config.py pipeline <prefix> <project_id> <stage_id> --skeleton` and select `template-pipeline.yml`. Confirm the skeleton's `parameter_overrides` keys match the template's parameters, in template order.
  - **Headless deploy (requirement 9.2):** run `./cli/config.py pipeline <prefix> <project_id> <stage_id> --headless --deploy` with that skeleton. Confirm it completes without a prompt, the change set is accepted, and the commit contains no change under `defaults/`.
  - **Old samconfig (requirement 9.3):** run `./cli/deploy.py` against a samconfig stage that still contains `DeployBucket`, `CodeCommitBranch`, or `ServiceRolePath`. Confirm the warning names them and the deployment succeeds.
  - Record the commands and outcomes. Delete scratch stacks and samconfigs afterward.
  - **Housekeeping:** after the release ships, close issue #6 with a reference to this spec. The out-of-scope items in requirements.md (including `UsePreviousValue` parity) stay open and are planned separately.
  - _Requirements: 9.1 to 9.4_
