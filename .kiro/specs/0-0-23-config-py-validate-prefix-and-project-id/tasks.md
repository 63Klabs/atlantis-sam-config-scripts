# Implementation Plan

## Overview

Reject `prefix`, `project_id`, and `stage_id` values that break the name rule before `config.py`, `deploy.py`, or `delete.py` build any path, run git, or create an AWS session ([issue #18](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/18)). The work adds two constants and three static methods on `Utils` in `cli/lib/atlantis.py`, one pure function `get_skeleton_name_mismatches` in `cli/config.py`, and call sites in the three `main()` functions, both `_validate_args` methods, `run_headless_mode`, `prompt_for_parameters`, and `prompt_for_stage_id`. Requirements are in [requirements.md](requirements.md) and the design in [design.md](design.md).

**Order of work:** the library helper first (with its tests), then the argument checks in the three scripts, then the headless comparison, then the interactive prompts, then documentation and release. The headless comparison is the only step that changes existing test outcomes, so it is isolated in task 6 together with the four test updates it requires.

**Test conventions:**
- New tests go in `tests/test_name_argument_validation.py` (helper, `_validate_args`, `get_skeleton_name_mismatches`) and `tests/test_name_argument_flow.py` (call sites). Import as the existing tests do: `sys.path.insert(0, <repo>/cli)`, then `from config import ...` and `from lib.atlantis import ...`.
- Patch `lib.atlantis.Log` when asserting the helper's logging. `config.py`, `deploy.py`, and `delete.py` import `Utils` from the same `lib.atlantis` module object.
- Follow `tests/test_validation.py` for Hypothesis tests (`@settings(max_examples=100)`), `tests/test_name_length_flow.py` for the headless patch stack (`_run_headless`, `_make_headless_args`), and `tests/test_skeleton_flow.py` for skeleton-mode flow tests.
- Tests need no AWS, git, or network access. Patch `Git`, `ConfigManager`, `DefaultsLoader`, `TemplateDeployer`, `StackDestroyer`, and file access as the existing tests do.
- Run tests with `source .ve/bin/activate && python -m pytest ...`. Baseline before any change: `python -m pytest tests cli/lib -q` reports 609 passed at `050dae4`.
- Running tests rewrites log files under `cli/logs/`. Ignore them when reviewing `git diff`.
- Names follow `naming-conventions-python`: constants `UPPER_SNAKE_CASE`, functions `snake_case`, booleans `is_`/`has_`, test functions `test_<what>_<expected>`.

## Tasks

- [x] 1. Confirm the starting state and amend requirement 8.11
  - Run `git status --short -- cli tests docs CHANGELOG.md`. The only expected change is the empty `## v0.0.23 (unreleased)` header in `CHANGELOG.md`. Uncommitted files under `.kiro/specs/` belong to this spec and its sibling specs.
  - Record the current `VERSION` of `cli/config.py` (`v0.2.0/2026-11-15`), `cli/deploy.py` (`v0.2.0/2026-08-06`), `cli/delete.py` (`v0.0.3/2025-08-26`), and `cli/lib/atlantis.py` (`v0.2.0/2026-08-06`), and today's date, for task 9.1
  - Run the baseline: `source .ve/bin/activate && python -m pytest tests cli/lib -q`. Record the pass count (609 at planning time).
  - Check whether `0-0-23-review-skeleton-creation-and-headless-for-config` or `0-0-23-ensure-scripts-are-running-on-the-main-branch` has already changed `run_headless_mode` or the three `main()` functions. If so, stop and ask the maintainer how to rebase (design.md, Coordination with sibling specs).
  - Amend requirement 8.11 in `requirements.md` as design.md (G7) describes: all existing tests continue to pass, except that these four tests get matching arguments and keep their assertions:
    - `tests/test_integration_round_trip.py::TestFullRoundTrip::test_modified_prefix_propagates_to_save_config`
    - `tests/test_integration_round_trip.py::TestModifiedValuePropagation::test_changed_prefix_reaches_build_config_headless`
    - `tests/test_name_length_flow.py::TestHeadlessWarns::test_long_prefix_warns_on_stderr_only_and_saves`
    - `tests/test_name_length_flow.py::TestHeadlessMissingStageId::test_missing_stage_id_completes_without_stage_id_line`
  - Confirm the amendment with the maintainer before task 6. No code is changed in this task.
  - _Requirements: 8.11, 9.1_

- [x] 2. Name rule and helper (`cli/lib/atlantis.py`)
  - [x] 2.1 Add the constants
    - Add `import re` to the standard-library imports
    - After the imports and before the `Tag Utilities` section, add `NAME_ARGUMENT_PATTERN = r'^[a-z0-9][a-z0-9-]*$'`, `NAME_ARGUMENT_RULE_TEXT` with the rule text from the requirements Terminology section, character for character, and the private `_NAME_ARGUMENT_REGEX = re.compile(NAME_ARGUMENT_PATTERN)`
    - Add the comment from design.md: why the rule exists (path safety for `samconfigs/`, `defaults/`, `local-init/`), and that templates still apply their own `AllowedPattern`, `MinLength`, and `MaxLength`
    - Do not read the pattern from `defaults/settings.json`, defaults files, arguments, or the environment
    - _Requirements: 1.1, 1.8, 9.5_
  - [x] 2.2 Add `Utils.is_valid_name_argument(value) -> bool`
    - Return `isinstance(value, str) and _NAME_ARGUMENT_REGEX.fullmatch(value) is not None`. Use `fullmatch`, not `match`, so `'acme\n'` is invalid.
    - No I/O, no logging, no exit. Google-style docstring with Args, Returns, and the doctest Example from design.md
    - _Requirements: 1.3, 1.7, 9.5_
  - [x] 2.3 Add `Utils.get_name_argument_errors(prefix, project_id, stage_id=None) -> List[str]`
    - Follow the steps in design.md: one message `f"{name} {NAME_ARGUMENT_RULE_TEXT}"` per invalid argument, in the order `prefix`, `project_id`, `stage_id`
    - `None` and `''` are reported for `prefix` and `project_id`. `stage_id` of `None` or `'default'` is skipped. `stage_id` of `''` is reported.
    - Messages never contain the value. No side effects, never raises for `str` or `None` input
    - Google-style docstring with Args, Returns, and the doctest Example from design.md
    - _Requirements: 1.2, 1.4, 1.5, 1.6, 1.7, 9.5_
  - [x] 2.4 Add `Utils.exit_on_name_argument_errors(prefix, project_id, stage_id=None) -> None`
    - Return when `get_name_argument_errors` returns `[]`. Otherwise call `Log.error(message)` once per message, then `sys.exit('\n'.join(f"Error: {message}" for message in errors))`
    - Docstring states that this is the only new method with side effects, and that `sys.exit` with a string prints to standard error and exits with status 1
    - _Requirements: 2.2, 3.2, 4.2, 9.5_
  - [x] 2.5 Unit tests (`tests/test_name_argument_validation.py`, new file)
    - Module docstring with a `Feature: name-argument-validation` line
    - `TestValidNames`: `acme`, `my-app`, `a`, `0abc`, `test`, `pipeline`, `storage`, `network` in each position return `[]`
    - `TestInvalidNames`: `bad/name`, `bad\\name`, `..`, `/tmp/x`, `c:`, `Acme`, `my_app`, `my.app`, `my app`, `-acme`, `acme\n` in each position give exactly one message for that argument
    - `TestEmptyAndOmitted`: `prefix` and `project_id` of `''` and `None` are reported; `stage_id` of `None` and `'default'` are not; `stage_id` of `''` is
    - `TestMessageOrder`: all three invalid gives three messages in the order `prefix`, `project_id`, `stage_id`; two invalid gives two in order
    - `TestRuleText`: pin `NAME_ARGUMENT_RULE_TEXT` to the literal string from the requirements; each message equals `f"{name} {NAME_ARGUMENT_RULE_TEXT}"`
    - `TestNoValueInMessage`: use `'ev\x1b[31mil\n'` in each position; no message contains the value, `\x1b`, or `\n`
    - `TestIsValidNameArgument`: `None`, `''`, `123`, `b'acme'`, and a `MagicMock` return `False` without raising
    - `TestExitOnErrors`: valid input returns `None` and does not call `Log.error`. Invalid input raises `SystemExit` whose `code` is a `str` with one line per message, each starting with `Error: `, and `lib.atlantis.Log.error` (patched) is called once per message
    - Run `source .ve/bin/activate && python -m pytest tests/test_name_argument_validation.py -v`. All must pass.
    - _Requirements: 8.2, 8.3_
  - [x] 2.6 Property tests (same file)
    - `TestNeverRaises`: `st.one_of(st.none(), st.text())` in all three positions; `get_name_argument_errors` returns a list and does not raise
    - `TestOracle`: for `st.text()` in the `prefix` position, a `prefix` message is present exactly when an oracle written with string membership says the value is invalid (`value != '' and value[0] in LOWER_DIGITS and all(c in LOWER_DIGITS + '-' for c in value)` means valid). Do not use the regex in the oracle. Bias the strategy toward the alphabet (for example `st.text(alphabet=LOWER_DIGITS + '-/._\\\nA ')` alongside plain `st.text()`) so valid values are generated often.
    - `TestPathContainment`: for values from `st.from_regex(NAME_ARGUMENT_PATTERN, fullmatch=True)`, `(base / 'samconfigs' / value / value).resolve()` and `(base / 'local-init' / f"{value}-{value}.json").resolve()` are `is_relative_to(base.resolve())`. Use a fixed `Path` base that need not exist, not the `tmp_path` fixture, to avoid Hypothesis's function-scoped fixture health check
    - Style follows `tests/test_validation.py`
    - _Requirements: 8.4_
  - Run `source .ve/bin/activate && python -m pytest tests/test_name_argument_validation.py -q` and then the full baseline command. Confirm the 609 existing tests still pass. No call site exists yet, so behavior is unchanged.

- [x] 3. `_validate_args` checks
  - [x] 3.1 `ConfigManager._validate_args` (`cli/config.py:187`)
    - After the existing `infra_type` and service-role `project_id` checks, which stay unchanged, add the three lines from design.md: call `Utils.get_name_argument_errors(self.prefix, self.project_id, self.stage_id)` and raise `click.UsageError('\n'.join(name_errors))` when it returns any message
    - _Requirements: 2.4_
  - [x] 3.2 `StackDestroyer._validate_args` (`cli/delete.py:73`)
    - Change the import to `from lib.atlantis import DefaultsLoader, Utils` (`cli/delete.py:26`)
    - Add the same three lines after the existing `infra_type` check
    - _Requirements: 4.3_
  - [x] 3.3 Tests (`tests/test_name_argument_validation.py`)
    - `TestConfigManagerValidateArgs`: build with `ConfigManager.__new__`, set `infra_type`, `prefix`, `project_id`, `stage_id`, call `_validate_args()`. An invalid `prefix` raises `click.UsageError` whose message is the `prefix` message. A bad `infra_type` and a service-role run with `project_id='bad/name'` still raise their existing messages (the service-role message, not the name message). `stage_id='default'` with valid names does not raise.
    - `TestStackDestroyerValidateArgs`: same approach with `StackDestroyer.__new__`. An invalid `stage_id` raises `click.UsageError` with the `stage_id` message; a bad `infra_type` keeps its existing message
    - Read each `_validate_args` and the class `__init__` first so the test sets every attribute the method reads
    - _Requirements: 8.8_

- [x] 4. `main()` argument checks
  - [x] 4.1 `config.py` `main()` (`cli/config.py:3317`)
    - Directly after `validate_mode_flags(args)`, add `Utils.exit_on_name_argument_errors(args.prefix, args.project_id, args.stage_id)`, before the skeleton/headless/interactive routing
    - Confirm by reading `main()` that the surrounding `except Exception` does not catch `SystemExit`
    - _Requirements: 2.1, 2.2, 2.3_
  - [x] 4.2 `deploy.py` `main()` (`cli/deploy.py:1562`)
    - Change the import to `from lib.atlantis import DefaultsLoader, SamconfigReader, Utils` (`cli/deploy.py:121`)
    - Directly after `args = parse_args()`, before `Log.info(f"{sys.argv}")`, add the same call
    - Do not add `_validate_args` to `TemplateDeployer`
    - _Requirements: 3.1, 3.2_
  - [x] 4.3 `delete.py` `main()` (`cli/delete.py:694`)
    - Directly after `args = parse_args()`, before `Log.info(f"{sys.argv}")` and the `!!! CAUTION !!!` box, add the same call
    - _Requirements: 4.1, 4.2_
  - [x] 4.4 Flow tests (`tests/test_name_argument_flow.py`, new file)
    - Module docstring with a `Feature: name-argument-validation` line
    - `TestConfigMainRejects`: parametrize over interactive (no flag), `--skeleton`, and `--headless`. Patch `sys.argv` to `['config.py', 'pipeline', 'bad/name', 'myapp', 'dev', <flag>]`, and patch `config.Git`, `config.ConfigManager`, `config.DefaultsLoader`, and `config.os.makedirs`. Call `config.main()`, expect `SystemExit` whose `code` starts with `Error: prefix `. Assert `Git.headless_git_pull`, `Git.prompt_git_pull`, `ConfigManager`, `DefaultsLoader`, and `os.makedirs` were not called
    - `TestConfigMainAccepts`: valid arguments with `--skeleton` reach `run_skeleton_mode` (patched) once, so the check does not block valid runs
    - `TestDeployMainRejects`: with and without `--headless`. Patch `sys.argv` (`['deploy.py', 'pipeline', 'acme', 'bad/name', 'dev']`), `deploy.Git`, and `deploy.TemplateDeployer`. Expect `SystemExit` with `Error: project_id `. Assert no git pull and no `TemplateDeployer` call
    - `TestDeleteMainRejects`: patch `sys.argv` (`['delete.py', 'pipeline', 'acme', 'myapp', '..']`), `delete.StackDestroyer`, and `delete.Colorize.box_error`. Expect `SystemExit` with `Error: stage_id `. Assert neither was called
    - Read each script's `parse_args` first to build a valid `sys.argv` (required options, positional order)
    - Run `source .ve/bin/activate && python -m pytest tests/test_name_argument_flow.py -v`. All must pass.
    - _Requirements: 8.5, 8.6, 8.7_

- [x] 5. Checkpoint - Ensure all tests pass
  - Run `source .ve/bin/activate && python -m pytest tests cli/lib -q`. Confirm the 609 existing tests plus the new ones pass. The four tests named in task 1 still pass here, because the headless comparison is not added yet.
  - Confirm with a dry run that needs no AWS or git: `source .ve/bin/activate && ./cli/config.py pipeline bad/name app test --skeleton; echo "exit=$?"` prints `Error: prefix must contain only lowercase letters, digits, and dashes, must not start with a dash, and must not be empty` and `exit=1`, and `git status --short` shows no new `local-init/` directory or file
  - Ensure all tests pass, ask the user if questions arise
  - _Requirements: 2.1 to 2.4, 3.1, 3.2, 4.1 to 4.3_

- [x] 6. Headless consistency between skeleton and arguments
  - [x] 6.1 Add `get_skeleton_name_mismatches` (`cli/config.py`)
    - Module-level function placed after `show_name_length_warnings`, next to the other headless helpers
    - Signature `get_skeleton_name_mismatches(parameter_values, parameters, prefix, project_id, stage_id) -> List[str]`
    - Follow the steps in design.md: non-`dict` `parameter_values` is `{}`, `parameters` of `None` is `{}`; skip undeclared parameters; skip missing or empty skeleton values; with an omitted stage (`None` or `'default'`) and a non-empty `StageId`, add the `StageId` line then `Pass stage_id as the fourth argument.`; otherwise add `f"Parameter '{param}' in the skeleton file does not match the {argument_name} argument."` on inequality
    - No I/O. Lines never contain either value. Google-style docstring with Args, Returns, and the doctest Example from design.md
    - _Requirements: 5.2, 5.3, 5.4, 5.5, 9.5_
  - [x] 6.2 Unit tests (`tests/test_name_argument_validation.py`)
    - `TestSkeletonMismatches`: the exact line for each of `Prefix`, `ProjectId`, `StageId`; all three mismatched gives three lines in that order; matching values give `[]`; empty and missing skeleton values give `[]`; undeclared parameters with differing values give `[]`; omitted stage (`None` and `'default'`) with `StageId: 'test'` gives the `StageId` line followed by the hint; omitted stage with empty `StageId` gives `[]`; non-`dict` `parameter_values` (`None`, a list) and `parameters=None` give `[]`; a non-`str` skeleton value (`123`) is reported; no line contains either value (use `'ev\x1b[31mil\n'`)
    - _Requirements: 8.9_
  - [x] 6.3 Call site in `run_headless_mode` (`cli/config.py`)
    - After `parameter_values` is extracted from the skeleton and before `show_name_length_warnings` (`:3141`), add the block from design.md: compute the lines from `args.prefix`, `args.project_id`, `args.stage_id`; on any line, `Log.error` each, then `sys.exit` with `Error: skeleton file does not match the arguments:` followed by the lines indented by two spaces
    - Keep the existing validation exit before this block. Use `args`, not `config_manager` attributes (G5)
    - Add the comment from design.md explaining why the arguments are the source of truth
    - _Requirements: 5.1, 5.6, 5.7_
  - [x] 6.4 Update the four existing tests named in task 1
    - `tests/test_integration_round_trip.py:123` and `:372`: pass `_make_headless_args(prefix='newprefix')`, and update each docstring to say the argument matches the skeleton. Do not change assertions.
    - `tests/test_name_length_flow.py:259` and `:305`: pass `args=_make_headless_args(prefix='acmecorp')` to `_run_headless`. Do not change assertions.
    - Read each test first to confirm how it builds `args`, then make only the argument change
    - _Requirements: 8.11 (as amended in task 1)_
  - [x] 6.5 Headless flow tests (`tests/test_name_argument_flow.py`)
    - Copy or import `_run_headless` and `_make_headless_args` from `tests/test_name_length_flow.py`, following how that file is structured
    - `TestHeadlessMismatch`: parametrize over `Prefix`, `ProjectId`, `StageId` with a skeleton value that differs from its argument. Expect `SystemExit` whose `code` starts with `Error: skeleton file does not match the arguments:` and contains the indented line. Assert `build_config_headless`, `save_config`, and `Git.headless_git_commit_and_push` were not called, and the skeleton file's `unlink` was not called
    - `TestHeadlessPasses`: empty `Prefix`, missing `Prefix`, an undeclared `StageId` with a differing skeleton value, and fully matching values. Each completes and calls `save_config` once
    - `TestHeadlessOmittedStage`: `args.stage_id=None`, `ConfigManager.stage_id` patched to `'default'`, skeleton under `deployments.default` with `StageId: 'test'`. Expect `SystemExit` with the `StageId` line and `Pass stage_id as the fourth argument.`
    - `TestHeadlessValidationFirst`: `validate_all_parameters` returns one failure and `config.get_skeleton_name_mismatches` is patched. Assert the existing validation exit and that the patch was not called
    - Run `source .ve/bin/activate && python -m pytest tests/test_name_argument_flow.py tests/test_name_length_flow.py tests/test_integration_round_trip.py tests/test_headless_flow.py -v`. All must pass.
    - _Requirements: 8.9_
  - Run the full baseline command. If any test other than the four in task 6.4 fails, stop and report it to the maintainer instead of changing it.

- [x] 7. Values typed in interactive mode (`cli/config.py`)
  - [x] 7.1 `prompt_for_parameters` (`:326-327`)
    - Add `NAME_ARGUMENT_RULE_TEXT` to the `from lib.atlantis import ...` line (`:35`)
    - Between `validation_result = self.validate_parameter(value, param_def)` and `if validation_result.get("valid", False):`, add the check from design.md: when the result is valid, `value` is non-empty, `param_name` is `Prefix`, `ProjectId`, or `StageId`, and `Utils.is_valid_name_argument(value)` is `False`, replace the result with `{"valid": False, "reason": f"{param_name} {NAME_ARGUMENT_RULE_TEXT}"}`
    - Do not change the valid branch or the existing error branch
    - _Requirements: 6.1, 6.2, 6.3, 7.3_
  - [x] 7.2 `prompt_for_stage_id` (`:2341-2346`)
    - Replace the new-stage loop with the version in design.md: empty name keeps `Stage name cannot be empty`; a non-empty name that breaks the rule prints `Colorize.error(f"stage_id {NAME_ARGUMENT_RULE_TEXT}")` and prompts again
    - Do not check a stage selected from the list
    - Add one line to the docstring `Notes` stating the rule
    - _Requirements: 6.4, 6.5_
  - [x] 7.3 Interactive tests (`tests/test_name_argument_flow.py`)
    - Read `prompt_for_parameters` in full first to see which attributes, defaults keys, and prompt calls it uses
    - `TestTypedValues`: parametrize over `Prefix`, `ProjectId`, `StageId`. Build with `ConfigManager.__new__`, set the attributes the method reads, and use a parameter definition with no `AllowedPattern` so `validate_parameter` accepts both values. Patch `Colorize.prompt` with a side effect that returns `'Bad_Name'`, then a valid value, and records the matching attribute (`self.prefix`, `self.project_id`, `self.stage_id`) at the second call. Patch `click.echo` and assert the `Invalid value for <param>` line, the `<param> must contain only ...` reason line, and the `Enter ? for help, ^ to exit` hint were printed. Assert the recorded attribute is the original value and the returned value is the valid one. For `StageId`, set `defaults['StageId']`.
    - `TestTypedEmpty`: the prompt returns `'-'` for `Prefix`, with `Utils.is_valid_name_argument` patched as a spy (`wraps=`). Assert the spy was not called
    - `TestNewStageName`: `local_config` with existing stages, `Utils.make_selection_from_list` patched to return `None`, prompt returns `'Bad/Stage'` then `'beta'`. Assert one `stage_id must contain ...` error and result `'beta'`. A second test returns an existing stage from the list and asserts `is_valid_name_argument` (spy) was not called
    - Run `source .ve/bin/activate && python -m pytest tests/test_name_argument_flow.py -v`. All must pass.
    - _Requirements: 8.10_

- [x] 8. Checkpoint - Ensure all tests pass
  - Run `source .ve/bin/activate && python -m pytest tests cli/lib -q`. Confirm all pass, and that the count is the 609 baseline plus the new tests.
  - Run `git diff --stat` and confirm code changes are limited to `cli/lib/atlantis.py`, `cli/config.py`, `cli/deploy.py`, `cli/delete.py`, the two new test files, and the four tests changed in task 6.4. Nothing in `cli/import.py`, `cli/create_repo.py`, `cli/update.py`, `cli/report_pipelines_managed_arns_param.py`, other `cli/lib/` files, `README.md`, or `AGENTS-FOR-END-USE.md` changed.
  - Confirm that `validate_parameter`, `validate_all_parameters`, `validate_atlantis_deploy_params`, and the 0-0-22 length warning functions are unchanged in the diff
  - Ensure all tests pass, ask the user if questions arise
  - _Requirements: 7.1 to 7.4, 8.11_

- [x] 9. Version, help text, and user documentation
  - [x] 9.1 Version markers
    - For each file, compare its `VERSION` date with today's date per `.kiro/steering/ascs-cli-script-versioning.md`. If it differs, set: `cli/config.py` to `v0.2.1/<today>`, `cli/deploy.py` to `v0.2.1/<today>`, `cli/delete.py` to `v0.0.4/<today>`, `cli/lib/atlantis.py` to `v0.3.0/<today>`. If a date already matches today, leave that marker unchanged.
    - Note the final values for task 10
    - _Requirements: 9.1_
  - [x] 9.2 `EPILOG` in `cli/config.py`
    - Under `Notes:`, after the `--skeleton-verbose wins` line, add the two lines from design.md (the name rule, and the headless match rule with the empty-`Prefix` exception)
    - Do not change the `deploy.py` or `delete.py` `EPILOG`
    - Check that `./cli/config.py -h` runs and shows both lines
    - _Requirements: 9.4_
  - [x] 9.3 Update `docs/SCRIPT-GUIDE.md`
    - `config.py` section (`:25`): state the name rule; that headless mode requires the skeleton's `Prefix`, `ProjectId`, and `StageId` to match the arguments, and that an empty `Prefix` is allowed; and that values typed at those prompts and at the new-stage prompt are checked the same way
    - `deploy.py` (`:49`) and `delete.py` (`:124`) sections: state the name rule and that invalid values stop the script before git or AWS access
    - Follow `documentation-standards-markdown` (code blocks with a language, relative links). Keep implementation detail out of user documentation.
    - Confirm each statement matches the code
    - _Requirements: 9.3_
  - [x] 9.4 Confirm no other documentation changes
    - Search `README.md` and `AGENTS-FOR-END-USE.md` for usage statements that the change makes inaccurate (for example example names with uppercase letters or underscores). Change them only if one is. Otherwise leave both files unchanged.
    - _Requirements: 9.6_

- [x] 10. Update CHANGELOG.md
  - Under the existing `## v0.0.23 (unreleased)` header, add a `### Security` section. Do not modify existing text.
  - Entries, each linking `[Spec: 0-0-23-config-py-validate-prefix-and-project-id](.kiro/specs/0-0-23-config-py-validate-prefix-and-project-id/)` and `addresses [#18](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/18)`, with versions equal to the final markers from task 9.1:
    - `**Script: config.py vX.Y.Z**` - rejects `prefix`, `project_id`, and `stage_id` values outside lowercase letters, digits, and dashes (no leading dash) before any file, git, or AWS access; headless mode fails when the skeleton's `Prefix`, `ProjectId`, or `StageId` differs from the arguments (an empty `Prefix` is allowed) and keeps the skeleton file; values typed at those prompts and at the new-stage prompt are checked the same way
    - `**Script: deploy.py vX.Y.Z**` and `**Script: delete.py vX.Y.Z**` - reject the same values before any git, AWS, or file access
    - `**Library: atlantis.py vX.Y.Z**` - added `NAME_ARGUMENT_PATTERN`, `NAME_ARGUMENT_RULE_TEXT`, `Utils.is_valid_name_argument()`, `Utils.get_name_argument_errors()`, and `Utils.exit_on_name_argument_errors()`
  - Add a sub-bullet stating that existing samconfig directories whose names contain other characters (for example uppercase letters or underscores) must be renamed before these scripts accept them
  - Follow `.kiro/steering/changelog-convention.md` and the format of the `v0.0.22` and `v0.0.21` entries
  - _Requirements: 9.2_

- [x] 11. Final checkpoint
  - Run `source .ve/bin/activate && python -m pytest tests cli/lib -q`. All tests pass.
  - Run `git status --short` and confirm only the expected files changed: `cli/lib/atlantis.py`, `cli/config.py`, `cli/deploy.py`, `cli/delete.py`, `tests/test_name_argument_validation.py`, `tests/test_name_argument_flow.py`, `tests/test_integration_round_trip.py`, `tests/test_name_length_flow.py`, `docs/SCRIPT-GUIDE.md`, `CHANGELOG.md`, and the spec files
  - Check that the four `VERSION` markers, the CHANGELOG entry versions, and the `EPILOG` and docs wording agree
  - Run `./cli/config.py -h`, `./cli/deploy.py -h`, and `./cli/delete.py -h` and confirm each prints help without errors
  - Ensure all tests pass, ask the user if questions arise
  - _Requirements: 7.1, 8.11, 9.1 to 9.6_

- [x] 12. Release verification and housekeeping (maintainer task)
  - **The agent does not deploy, delete stacks, push commits, or close issues without the maintainer's go-ahead.**
  - **config.py argument check (requirement 10.1):** in a scratch checkout, run `./cli/config.py pipeline bad/name app test --skeleton`. Confirm exit status 1, the `prefix` message on standard error, and no new file or directory (`git status --short`). Do not try values with `..` or a leading `/` against a real checkout.
  - **deploy.py and delete.py (requirement 10.2):** run each with an invalid `prefix` (for example `Acme`). Confirm exit status 1 before the git pull prompt (`deploy.py`) and before the caution banner (`delete.py`).
  - **Headless mismatch (requirement 10.3):** generate a skeleton with valid arguments, change `ProjectId` in it, and run `--headless`. Confirm the `Error: skeleton file does not match the arguments:` message, exit status 1, the skeleton file still present, and no samconfig or commit. Restore the value and confirm the headless run completes. Delete the scratch samconfig and defaults files afterward.
  - **Housekeeping:** after the release ships, close issue #18 with a reference to this spec. The spin-offs in the requirements Out of Scope section stay open and are planned separately.
  - Record the outcome of the verification runs
  - _Requirements: 10.1 to 10.4_
