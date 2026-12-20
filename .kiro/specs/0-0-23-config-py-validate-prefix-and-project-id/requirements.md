# Requirements: Validate Prefix, ProjectId, and StageId Arguments Before They Are Used in File Paths

## Introduction

`config.py`, `deploy.py`, and `delete.py` take `prefix`, `project_id`, and an optional `stage_id` as positional arguments and build paths under `samconfigs/`, `defaults/`, and `local-init/` from them. No check runs on the arguments themselves. A value that contains `/`, `\`, `..`, or a leading `/` produces a path outside those directories. In headless mode the paths, the stack name, and the defaults file names keep following the arguments even when the skeleton file holds different values, which produces an inconsistent samconfig. [Issue #18](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/18) asks for the arguments to be rejected before any path is built. The decisions behind these requirements are locked in [PLAN.md](PLAN.md).

The feature adds one pure helper in `cli/lib/atlantis.py` that checks the three names against a fixed allowlist. The three scripts call it before any git pull, AWS login, or file access. `config.py` also applies it to values typed at the `Prefix`, `ProjectId`, and `StageId` prompts and at the new-stage prompt, and headless mode fails when the skeleton's names differ from the arguments.

## Terminology

- **Name arguments** - the `prefix`, `project_id`, and `stage_id` positional arguments of `config.py`, `deploy.py`, and `delete.py`.
- **Name rule** - a value is valid when the whole value matches `^[a-z0-9][a-z0-9-]*$`: one or more characters, each a lowercase ASCII letter, a digit, or a dash, and the first character is not a dash. There is no length rule (PLAN.md Decision 1).
- **Rule text** - the sentence that describes the name rule in error messages: `must contain only lowercase letters, digits, and dashes, must not start with a dash, and must not be empty`.
- **Omitted stage** - `stage_id` is `None`, or is the string `'default'` that `ConfigManager` substitutes for `None`.
- **Declared parameter** - a parameter name present in the `parameters` dict that `get_template_parameters()` returns for the selected template (as in spec 0-0-22).
- **Active stage overrides** - the skeleton file's `deployments.<config_manager.stage_id>.deploy.parameters.parameter_overrides` dict, which headless mode already passes to `build_config_headless()`.

---

## Requirements

### 1. Name rule and helper

1.1 The system SHALL define the name rule as a module-level constant `NAME_ARGUMENT_PATTERN = r'^[a-z0-9][a-z0-9-]*$'` in `cli/lib/atlantis.py`. The rule SHALL NOT be read from the template and SHALL NOT be configurable through `defaults/settings.json`, defaults files, arguments, or environment variables (PLAN.md D2)

1.2 The system SHALL provide a static method `Utils.get_name_argument_errors(prefix, project_id, stage_id=None)` in `cli/lib/atlantis.py` that returns a `List[str]` with one message per name argument that breaks the name rule, in the order `prefix`, `project_id`, `stage_id`. It SHALL return an empty list when all checked arguments are valid

1.3 The method SHALL match the whole value, so that a value with a trailing newline (for example `"acme\n"`) is invalid. Python's `re.match` with `$` accepts a trailing newline, so the implementation SHALL use `re.fullmatch` or an equivalent whole-string match

1.4 WHEN `stage_id` is an omitted stage THEN the method SHALL NOT check it. An empty string `stage_id` SHALL be checked and SHALL be invalid

1.5 WHEN `prefix` or `project_id` is empty or `None` THEN the method SHALL return a message for that argument

1.6 Each message SHALL name the argument (`prefix`, `project_id`, or `stage_id`) and state the rule text, for example `prefix must contain only lowercase letters, digits, and dashes, must not start with a dash, and must not be empty`. A message SHALL NOT contain the value (PLAN.md D4)

1.7 The method SHALL perform no I/O, SHALL NOT log, SHALL NOT call `sys.exit`, and SHALL NOT raise for any `str` or `None` input

1.8 Every check in sections 2 to 6 SHALL use this method or the same constant and rule text, so that the rule is defined in one place

### 2. config.py argument check

2.1 WHEN `config.py` starts THEN `main()` SHALL call the method on `args.prefix`, `args.project_id`, and `args.stage_id` immediately after `validate_mode_flags(args)` and before routing to skeleton, headless, or interactive mode (PLAN.md D3)

2.2 IF the method returns any message THEN `config.py` SHALL write each message to the log with `Log.error` and SHALL exit with status 1 through `sys.exit`, printing each message on its own line prefixed with `Error: ` on standard error (PLAN.md D5)

2.3 WHEN the arguments are rejected THEN `config.py` SHALL NOT have run a git pull, created an AWS session, constructed `ConfigManager` or `DefaultsLoader`, created `local-init/` or any other directory, or read or written any file other than the log

2.4 `ConfigManager._validate_args` SHALL call the method after the existing `infra_type` check and SHALL raise `click.UsageError` with the messages joined by newlines when any message is returned. The existing `infra_type` and service-role `project_id` checks SHALL stay unchanged

### 3. deploy.py argument check

3.1 WHEN `deploy.py` starts THEN `main()` SHALL call the method on `args.prefix`, `args.project_id`, and `args.stage_id` immediately after `parse_args()`, before the git pull (headless or prompted) and before `TemplateDeployer` is constructed

3.2 IF the method returns any message THEN `deploy.py` SHALL log and exit as in 2.2, and SHALL NOT have run a git pull, created an AWS session, or read any samconfig

### 4. delete.py argument check

4.1 WHEN `delete.py` starts THEN `main()` SHALL call the method on `args.prefix`, `args.project_id`, and `args.stage_id` immediately after `parse_args()`, before the caution banner and before `StackDestroyer` is constructed

4.2 IF the method returns any message THEN `delete.py` SHALL log and exit as in 2.2, and SHALL NOT have printed the caution banner, created an AWS session, or read, rewritten, unlinked, or removed any file or directory

4.3 `StackDestroyer._validate_args` SHALL call the method after the existing `infra_type` check and SHALL raise `click.UsageError` with the messages joined by newlines when any message is returned

### 5. Headless consistency between skeleton and arguments

5.1 WHEN `config.py` runs with `--headless` and the existing parameter validation has succeeded THEN `run_headless_mode` SHALL compare the active stage overrides with the arguments, before the name length warnings and before `build_config_headless()` is called. WHEN validation fails THEN the comparison SHALL NOT run, because the run already exits with the validation errors

5.2 The comparison SHALL check `Prefix` against the `prefix` argument, `ProjectId` against `project_id`, and `StageId` against `stage_id`, and SHALL check each one only when the template declares it (PLAN.md Decision 3)

5.3 WHEN a declared parameter's skeleton value is missing or empty THEN the comparison SHALL pass for that parameter. This keeps an empty `Prefix`, which `template-storage-s3-artifacts` allows, working

5.4 WHEN a declared parameter's skeleton value is non-empty and not equal to its argument THEN the comparison SHALL record the line `Parameter '<Param>' in the skeleton file does not match the <argument> argument.`, for example `Parameter 'Prefix' in the skeleton file does not match the prefix argument.` The line SHALL NOT contain either value (PLAN.md D4)

5.5 WHEN `stage_id` is an omitted stage, the template declares `StageId`, and the skeleton `StageId` is non-empty THEN the comparison SHALL treat it as a mismatch and SHALL add the line `Pass stage_id as the fourth argument.` after the `StageId` line (PLAN.md D7)

5.6 IF the comparison recorded any line THEN `config.py` SHALL exit with status 1 through `sys.exit`, with `Error: skeleton file does not match the arguments:` followed by the recorded lines, each indented by two spaces, on standard error. It SHALL NOT have written the samconfig, any defaults file, or a git commit, and SHALL NOT delete the skeleton file

5.7 WHEN every compared value matches THEN headless mode SHALL continue exactly as before

### 6. Values typed in interactive mode

6.1 WHEN a user enters a non-empty value at the `Prefix`, `ProjectId`, or `StageId` prompt in `prompt_for_parameters` and `validate_parameter` accepts it THEN the system SHALL also check the value against the name rule before storing it and before updating `self.prefix`, `self.project_id`, or `self.stage_id` (PLAN.md Decision 4)

6.2 IF the typed value breaks the name rule THEN the system SHALL print the existing `Invalid value for <param>` error, then a reason line made of the parameter name and the rule text, then the existing `Enter ? for help, ^ to exit` hint, and SHALL prompt again. The value SHALL NOT be stored and the instance attributes SHALL NOT change

6.3 WHEN the typed value is empty (including through the `-` entry) THEN the name rule check SHALL NOT run, so existing handling of an empty value is unchanged

6.4 WHEN a user enters a new stage name at the "Enter a name for the new stage" prompt in `prompt_for_stage_id` and the name is non-empty but breaks the name rule THEN the system SHALL print an error that states the rule text for `stage_id` and SHALL prompt again. The existing "Stage name cannot be empty" handling SHALL stay unchanged

6.5 Selecting an existing stage from the list in `prompt_for_stage_id` SHALL NOT be checked. Those names come from the existing samconfig

### 7. Unchanged behavior

7.1 WHEN all name arguments, typed values, and skeleton values follow the name rule and match THEN the output, generated files, git commit messages, and exit codes of `config.py`, `deploy.py`, and `delete.py` SHALL be identical to the output before this change

7.2 The three scripts SHALL CONTINUE TO accept the same arguments and options. The system SHALL NOT add a flag or option

7.3 Template validation (`validate_parameter`, `validate_all_parameters`, `validate_atlantis_deploy_params`), the name length warnings from spec 0-0-22, and interactive copy mode (typing a different `Prefix` or `ProjectId` to copy a configuration) SHALL CONTINUE TO behave as before

7.4 `import.py`, `create_repo.py`, `update.py`, `report_pipelines_managed_arns_param.py`, and the other classes and functions in `cli/lib/` SHALL CONTINUE TO behave exactly as before

---

## Testing Requirements

8.1 Tests SHALL run on Linux under the existing pytest and Hypothesis setup (`cli/requirements-test.txt`) and SHALL NOT require AWS, git, or network access. Flow tests SHALL mock `Git`, `AWSSessionManager`, `ConfigManager`, `TemplateDeployer`, and `StackDestroyer` as the existing tests do

8.2 Unit tests for the method SHALL live in `tests/test_name_argument_validation.py` and SHALL cover: valid names (`acme`, `my-app`, `a`, `0abc`, `test`, and the service-role project ids `pipeline`, `storage`, `network`); values with `/`, `\`, `..`, a leading `/`, `:`, uppercase letters, underscores, dots, spaces, a leading dash, and a trailing newline; empty and `None` `prefix` and `project_id`; `stage_id` of `None`, `'default'`, and `''`; the order and count of messages when several arguments are invalid (requirements 1.2 to 1.5)

8.3 A test SHALL assert that no message contains the value, using a value with a newline and an ANSI escape sequence (requirement 1.6)

8.4 Property-based tests with Hypothesis SHALL assert that: the method never raises for any text or `None`; a value is reported exactly when it does not fully match the name rule; every accepted value, joined under a base directory with `pathlib`, resolves to a path inside that base directory. They SHALL follow the style of `tests/test_validation.py`

8.5 Flow tests SHALL assert that `config.py` `main()` exits with status 1 on an invalid name argument in interactive, `--skeleton`, and `--headless` modes, and that `Git.headless_git_pull`, `ConfigManager`, and `DefaultsLoader` were not called and `local-init/` was not created (requirements 2.1 to 2.3)

8.6 Flow tests SHALL assert that `deploy.py` `main()` exits with status 1 on an invalid name argument before `Git.headless_git_pull` or `Git.prompt_git_pull` and before `TemplateDeployer` is constructed (requirement 3.1)

8.7 Flow tests SHALL assert that `delete.py` `main()` exits with status 1 on an invalid name argument before the caution banner is printed and before `StackDestroyer` is constructed (requirement 4.1)

8.8 Unit tests SHALL assert that `ConfigManager._validate_args` and `StackDestroyer._validate_args` raise `click.UsageError` on an invalid name argument and keep their existing checks (requirements 2.4, 4.3)

8.9 Headless flow tests, following `tests/test_headless_flow.py`, SHALL cover: a mismatch for each of `Prefix`, `ProjectId`, and `StageId` exits 1 with the lines from 5.4 and does not call `build_config_headless`, `save_config`, or `Git.headless_git_commit_and_push`; an empty or missing skeleton `Prefix` passes; a parameter the template does not declare is not compared; an omitted stage with a non-empty skeleton `StageId` exits 1 with the hint from 5.5; matching values continue to the existing flow; the comparison does not run when validation fails (section 5)

8.10 Interactive flow tests SHALL assert that a typed `Prefix`, `ProjectId`, or `StageId` that passes `validate_parameter` but breaks the name rule is rejected and prompted again without changing the instance attributes, that an empty typed value is not checked, and that an invalid new stage name in `prompt_for_stage_id` is prompted again (section 6)

8.11 All existing tests SHALL continue to pass (609 tests in `tests/` and `cli/lib/` pass at `050dae4`), except that the four tests below SHALL be given arguments that match their skeleton values, because they assert behavior that requirement 5.4 removes (a headless run whose skeleton `Prefix` differs from the argument). Only the arguments passed to the test change. The assertions SHALL stay as they are:
- `tests/test_integration_round_trip.py::TestFullRoundTrip::test_modified_prefix_propagates_to_save_config`
- `tests/test_integration_round_trip.py::TestModifiedValuePropagation::test_changed_prefix_reaches_build_config_headless`
- `tests/test_name_length_flow.py::TestHeadlessWarns::test_long_prefix_warns_on_stderr_only_and_saves`
- `tests/test_name_length_flow.py::TestHeadlessMissingStageId::test_missing_stage_id_completes_without_stage_id_line`

---

## Version and Documentation Requirements

9.1 On the implementation date the `VERSION` markers SHALL be set per PLAN.md D6 and `.kiro/steering/ascs-cli-script-versioning.md`: `cli/config.py` `v0.2.0/2026-11-15` to `v0.2.1/<date>`; `cli/deploy.py` `v0.2.0/2026-08-06` to `v0.2.1/<date>`; `cli/delete.py` `v0.0.3/2025-08-26` to `v0.0.4/<date>`; `cli/lib/atlantis.py` `v0.2.0/2026-08-06` to `v0.3.0/<date>`. IF a file's embedded date already matches the implementation date THEN its marker SHALL stay unchanged

9.2 `CHANGELOG.md` SHALL gain a `### Security` entry under `## v0.0.23 (unreleased)` that links this spec, addresses [#18](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/18), and states: `config.py`, `deploy.py`, and `delete.py` reject `prefix`, `project_id`, and `stage_id` values outside lowercase letters, digits, and dashes (no leading dash) before any file, git, or AWS access; headless `config.py` fails when the skeleton's `Prefix`, `ProjectId`, or `StageId` differs from the arguments; values typed at those prompts in `config.py` are checked the same way; and existing samconfig directories whose names contain other characters must be renamed. It SHALL list `cli/lib/atlantis.py` and the new helper. Entry versions SHALL match the `VERSION` markers. Existing changelog text SHALL NOT be edited

9.3 `docs/SCRIPT-GUIDE.md` SHALL state the name rule in the `config.py`, `deploy.py`, and `delete.py` sections, and SHALL state in the `config.py` section that headless mode requires the skeleton's `Prefix`, `ProjectId`, and `StageId` to match the arguments

9.4 The `EPILOG` text in `cli/config.py` SHALL gain lines under `Notes:` that state the name rule and the headless match rule

9.5 New Python code SHALL carry Google-style docstrings with Args, Returns, and Example per `.kiro/steering/documentation-standards-python.md`, and SHALL follow `naming-conventions-python` and `naming-conventions-common`. The constant's comment SHALL say why the rule exists (path safety) and that templates still apply their own `AllowedPattern` and lengths

9.6 `README.md` and `AGENTS-FOR-END-USE.md` SHALL NOT change unless a usage statement in them becomes inaccurate. All changes SHALL stay inside `cli/`, `docs/`, `tests/`, and `CHANGELOG.md`, so `update.py` delivers the user-facing files

---

## Verification Requirements

10.1 Before release, the maintainer SHALL run `config.py pipeline bad/name app test --skeleton` in a scratch checkout and confirm that it exits 1 with the `prefix` message and creates no file or directory. Values with `..` or a leading `/` SHALL NOT be tried against a real checkout

10.2 Before release, the maintainer SHALL run `deploy.py` and `delete.py` with an invalid `prefix` and confirm that each exits 1 before the git pull prompt (deploy) or the caution banner (delete)

10.3 Before release, the maintainer SHALL generate a skeleton with valid arguments, change `ProjectId` in it, run `--headless`, and confirm the mismatch error and that no samconfig or commit was produced. The maintainer SHALL then restore the value and confirm the headless run completes

10.4 The implementing agent SHALL NOT deploy, delete stacks, or push commits for these checks without the maintainer's go-ahead

---

## Additions beyond PLAN.md

These were decided while writing the requirements. They can be vetoed before design starts.

| # | Addition | Why |
|---|----------|-----|
| R1 | Whole-string matching, so a trailing newline is rejected (1.3) | `re.match` with `$` accepts `"acme\n"`, which would pass the plan's pattern and put a newline in a file name. |
| R2 | The rule text adds "and must not be empty" (Terminology, 1.6) | An empty `prefix` or `project_id` fails the rule (PLAN.md section 6 step 1), and the plan's wording did not cover that case. |
| R3 | An empty-string `stage_id` is checked and rejected, while `None` and `'default'` are skipped (1.4) | Only `None` is replaced with `'default'`. An empty argument would otherwise put an empty segment in the skeleton file name. |
| R4 | On a headless mismatch the skeleton file is kept (5.6) | The user needs the file to fix the value or rerun with the right arguments. |
| R5 | Selecting an existing stage in `prompt_for_stage_id` is not checked (6.5) | PLAN.md Decision 4 covers names entered at the new-stage prompt. Existing names come from a samconfig that this run did not write. |

> **Note**: A skeleton generated without `stage_id` fills `StageId` with the template's `Default` (`generate_skeleton`, `cli/config.py`). When that default is non-empty, the following `--headless` run without `stage_id` fails under 5.5. This is the intended result of PLAN.md D7, and the error tells the user to pass `stage_id`.

---

## Out of Scope

- Checking `import.py`'s `stack_name` argument (PLAN.md Decision 5a, spin-off)
- Replacing `os.system(deploy_command)` in `config.py` `main()` and checking `--profile` (Decision 5b, spin-off)
- Fixing `build_config`'s `sys.argv[2]`/`[3]` comparison (Decision 5c, spin-off)
- Fixing the stack name when an interactive run clears `Prefix` (Decision 5d, spin-off)
- Resolving each built path and checking it stays under its base directory (PLAN.md section 6, alternatives)
- Rejecting Windows reserved device names such as `con` or `nul` (PLAN.md section 7, note only)
- Changing the existing headless validation messages, which include parameter values
- Changes to the Atlantis templates or their `AllowedPattern` values
